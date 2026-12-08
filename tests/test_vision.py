"""Synthetic truediv.vision tests (passive 12x5 reader, mask, digits, and CLI)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import sys
import types

import cv2
import numpy as np
from PIL import Image
import pytest

from truediv import vision
from truediv.contracts import CatalogItem, GridRect, PriceSnapshot
from truediv.stack_glyphs import Glyph
from truediv.vision import (
    InventoryReader,
    VisionConfig,
    _recover_stems,
    debug_grid,
)


class FakeCatalog:
    """In-memory catalog to test without relying on truediv.catalog."""

    def __init__(self, items: list[CatalogItem]) -> None:
        self._items = list(items)
        self._by_id = {item.id: item for item in self._items}
        self._snapshot = PriceSnapshot(
            league="Standard",
            fetched_at="2026-01-01T00:00:00Z",
            exalted_per_divine=100.0,
            source="fake",
        )

    def items(self) -> list[CatalogItem]:
        return list(self._items)

    def get(self, item_id: str) -> CatalogItem | None:
        return self._by_id.get(item_id)

    def snapshot(self) -> PriceSnapshot:
        return self._snapshot


def _save_rgba(path: Path, bgra: np.ndarray) -> Path:
    rgba = bgra[:, :, [2, 1, 0, 3]]
    Image.fromarray(rgba, mode="RGBA").save(path)
    return path


def _make_fake_icons(out_dir: Path) -> tuple[list[CatalogItem], dict[str, np.ndarray], np.ndarray]:
    """Create 5 distinct RGBA icons and 1 unknown (uncataloged) icon."""
    out_dir.mkdir(parents=True, exist_ok=True)
    size = 64

    def blank() -> np.ndarray:
        return np.zeros((size, size, 4), dtype=np.uint8)

    # 1. Divine: gold circle with a dark inner ring
    divine = blank()
    cv2.circle(divine, (32, 32), 21, (50, 200, 245, 255), -1)
    cv2.circle(divine, (32, 32), 11, (20, 90, 140, 255), 3)

    # 2. Exalted: cyan diamond
    exalted = blank()
    pts_dia = np.array([[32, 8], [54, 32], [32, 56], [10, 32]], dtype=np.int32)
    cv2.fillPoly(exalted, [pts_dia], (240, 200, 50, 255))
    cv2.circle(exalted, (32, 32), 7, (255, 255, 200, 255), -1)

    # 3. Chaos: purple/magenta triangle
    chaos = blank()
    pts_tri = np.array([[32, 10], [54, 52], [10, 52]], dtype=np.int32)
    cv2.fillPoly(chaos, [pts_tri], (190, 60, 210, 255))
    cv2.line(chaos, (22, 42), (42, 42), (70, 20, 90, 255), 4)

    # 4. Alchemy: emerald square with a diagonal stripe
    alchemy = blank()
    cv2.rectangle(alchemy, (12, 12), (52, 52), (55, 165, 65, 255), -1)
    cv2.line(alchemy, (14, 50), (50, 14), (160, 230, 150, 255), 5)

    # 5. Vaal: vivid red cross
    vaal = blank()
    cv2.rectangle(vaal, (24, 10), (40, 54), (45, 55, 240, 255), -1)
    cv2.rectangle(vaal, (10, 24), (54, 40), (45, 55, 240, 255), -1)

    # Unknown: white/gray vertical stripes
    unknown = blank()
    for x in range(10, 54, 8):
        cv2.rectangle(unknown, (x, 12), (x + 4, 52), (220, 220, 220, 255), -1)

    specs = [
        ("divine", "Divine Orb", "Currency", divine, 1.0, 100.0),
        ("exalted", "Exalted Orb", "Currency", exalted, 0.01, 1.0),
        ("chaos", "Chaos Orb", "Currency", chaos, 0.02, 2.0),
        ("alchemy", "Orb of Alchemy", "Currency", alchemy, 0.005, 0.5),
        ("vaal", "Vaal Orb", "Currency", vaal, 0.015, 1.5),
    ]
    items: list[CatalogItem] = []
    rgba_by_id: dict[str, np.ndarray] = {}
    for item_id, name, cat, bgra, val_div, val_exa in specs:
        icon_path = _save_rgba(out_dir / f"{item_id}.png", bgra)
        items.append(
            CatalogItem(
                id=item_id,
                name=name,
                category=cat,
                icon_path=icon_path,
                value_divine=val_div,
                value_exalted=val_exa,
            )
        )
        rgba_by_id[item_id] = bgra

    return items, rgba_by_id, unknown


def _draw_stack_text(cell_bgr: np.ndarray, text: str) -> None:
    """Draw a white stack count with shadow in the top-left corner of the cell."""
    x = 2
    for ch in text:
        (cw, _), _ = cv2.getTextSize(ch, cv2.FONT_HERSHEY_SIMPLEX, 0.36, 1)
        cv2.putText(cell_bgr, ch, (x + 1, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (0, 0, 0), 1, cv2.LINE_8)
        cv2.putText(cell_bgr, ch, (x, 12), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 255, 255), 1, cv2.LINE_8)
        x += cw + 1


def _shipped_glyph(digit: str) -> np.ndarray:
    digits_dir = Path(__file__).resolve().parents[1] / "data" / "digits"
    with Image.open(digits_dir / f"{digit}.png") as asset:
        return np.array(asset.convert("L"))


def _draw_shipped_stack(cell_bgr: np.ndarray, text: str) -> None:
    x, bottom = 5, 16
    for digit in text:
        glyph = _shipped_glyph(digit) > 0
        height, width = glyph.shape
        cell_bgr[bottom - height : bottom, x : x + width] = np.where(glyph, 255, 0)[:, :, None]
        x += width + 2


def _render_inventory(
    rect: GridRect,
    placements: dict[tuple[int, int], tuple[np.ndarray, str | None]],
    img_wh: tuple[int, int] = (760, 380),
    background: tuple[int, int, int] = (14, 14, 18),
) -> np.ndarray:
    """Build a synthetic BGR screenshot with a 12x5 grid, empty cells, items, and stacks."""
    img_w, img_h = img_wh
    canvas = np.full((img_h, img_w, 3), background, dtype=np.uint8)

    x_edges = [rect.left + round(i * rect.width / rect.cols) for i in range(rect.cols + 1)]
    y_edges = [rect.top + round(i * rect.height / rect.rows) for i in range(rect.rows + 1)]
    x_edges[-1] = rect.left + rect.width
    y_edges[-1] = rect.top + rect.height

    for x in x_edges:
        cv2.line(canvas, (x, rect.top), (x, rect.top + rect.height), (26, 26, 32), 1)
    for y in y_edges:
        cv2.line(canvas, (rect.left, y), (rect.left + rect.width, y), (26, 26, 32), 1)

    for (row, col), (icon_bgra, stack_text) in placements.items():
        y0, y1 = y_edges[row], y_edges[row + 1]
        x0, x1 = x_edges[col], x_edges[col + 1]
        cw, ch = x1 - x0, y1 - y0
        resized = cv2.resize(icon_bgra, (cw, ch), interpolation=cv2.INTER_AREA)

        alpha = resized[:, :, 3:4].astype(np.float32) / 255.0
        fg = resized[:, :, :3].astype(np.float32)
        bg = canvas[y0:y1, x0:x1].astype(np.float32)
        blended = np.clip(fg * alpha + bg * (1.0 - alpha), 0, 255).astype(np.uint8)
        canvas[y0:y1, x0:x1] = blended

        if stack_text:
            _draw_stack_text(canvas[y0:y1, x0:x1], stack_text)

    return canvas


def test_no_top_level_catalog_import() -> None:
    vision_path = Path(__file__).resolve().parents[1] / "truediv" / "vision.py"
    tree = ast.parse(vision_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            assert all(alias.name != "truediv.catalog" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "truediv.catalog"


def test_synthetic_inventory_recognition_and_values(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    catalog = FakeCatalog(items)
    reader = InventoryReader(catalog, VisionConfig())

    # Width and height not divisible by 12 and 5, to verify boundary rounding
    rect = GridRect(left=47, top=39, width=631, height=263, cols=12, rows=5)
    placements = {
        (0, 0): (icons["divine"], None),
        (0, 11): (icons["exalted"], None),
        (2, 5): (icons["chaos"], None),
        (3, 8): (icons["alchemy"], None),
        (4, 11): (icons["vaal"], None),
    }
    expected_ids = {
        (0, 0): "divine",
        (0, 11): "exalted",
        (2, 5): "chaos",
        (3, 8): "alchemy",
        (4, 11): "vaal",
    }

    img = _render_inventory(rect, placements)
    result = reader.read(img, rect)

    assert result.empty_cells == 55
    assert result.unrecognized_cells == 0
    assert len(result.items) == 5
    assert result.elapsed_ms > 0.0

    by_pos = {(it.row, it.col): it for it in result.items}
    for pos, exp_id in expected_ids.items():
        det = by_pos[pos]
        assert det.item_id == exp_id
        assert det.quantity == 1
        assert det.confidence >= 0.85

    assert result.total_divine == pytest.approx(1.0 + 0.01 + 0.02 + 0.005 + 0.015)
    assert result.total_exalted == pytest.approx(100.0 + 1.0 + 2.0 + 0.5 + 1.5)


def test_corner_covered_by_number_is_recognized(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items), VisionConfig())
    rect = GridRect(left=20, top=20, width=600, height=250)

    img = _render_inventory(
        rect,
        {
            (1, 2): (icons["alchemy"], "99"),
            (1, 3): (icons["chaos"], "47"),
        },
        img_wh=(660, 300),
    )
    # Add strong white noise inside the stack area to force use of the mask
    cv2.rectangle(img, (20 + 2 * 50 + 2, 20 + 50 + 2), (20 + 2 * 50 + 22, 20 + 50 + 17), (255, 255, 255), -1)

    result = reader.read(img, rect)
    by_pos = {(it.row, it.col): it for it in result.items}
    assert by_pos[(1, 2)].item_id == "alchemy"
    assert by_pos[(1, 2)].confidence >= 0.85
    assert by_pos[(1, 3)].item_id == "chaos"
    assert by_pos[(1, 3)].confidence >= 0.85
    assert by_pos[(1, 3)].quantity is None
    assert by_pos[(1, 3)].value_divine_total is None


@pytest.mark.parametrize("detail", ["glyph", "color"])
def test_reranks_tied_icons_using_center_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, detail: str,
) -> None:
    frame = np.zeros((48, 48, 4), dtype=np.uint8)
    cv2.circle(frame, (24, 24), 20, (90, 85, 80, 255), -1)
    cv2.circle(frame, (24, 24), 17, (180, 140, 110, 255), 2)
    first, second = frame.copy(), frame.copy()
    if detail == "glyph":
        cv2.line(first, (18, 24), (30, 24), (240, 220, 200, 255), 2)
        cv2.line(second, (24, 18), (24, 30), (240, 220, 200, 255), 2)
    else:
        cv2.circle(first, (24, 24), 5, (245, 50, 30, 255), -1)
        cv2.circle(second, (24, 24), 5, (30, 50, 245, 255), -1)
    items = [
        CatalogItem(key, key, "Rune", _save_rgba(tmp_path / f"{key}.png", icon), 0.0, 0.0)
        for key, icon in [("first", first), ("second", second)]
    ]
    reader = InventoryReader(FakeCatalog(items))

    def tied_scores(candidates, _patch, _energy, shifts, _templates):
        # A screening tie forces the first artwork to lead by catalog order.
        return np.full((len(candidates), len(shifts)), 0.96, dtype=np.float32)

    monkeypatch.setattr(reader, "_score_templates", tied_scores)
    rect = GridRect(0, 0, 96, 48, cols=2, rows=1)
    screenshot = _render_inventory(
        rect, {(0, 0): (first, None), (0, 1): (second, None)},
        img_wh=(96, 48), background=reader.config.bg_bgr,
    )

    assert [item.item_id for item in reader.read(screenshot, rect).items] == ["first", "second"]


def test_unknown_icon_marked_as_none(tmp_path: Path) -> None:
    items, icons, unknown = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items), VisionConfig())
    rect = GridRect(left=20, top=20, width=600, height=250)

    img = _render_inventory(
        rect,
        {
            (0, 0): (icons["divine"], None),
            (2, 6): (unknown, None),
        },
        img_wh=(660, 300),
    )
    result = reader.read(img, rect)

    assert result.empty_cells == 58
    assert result.unrecognized_cells == 1
    by_pos = {(it.row, it.col): it for it in result.items}
    assert by_pos[(0, 0)].item_id == "divine"
    assert by_pos[(2, 6)].item_id is None
    assert by_pos[(2, 6)].name is None
    assert by_pos[(2, 6)].value_divine_total == 0.0
    assert by_pos[(2, 6)].value_exalted_total == 0.0


def test_dark_tinted_backgrounds_are_occupied() -> None:
    reader = InventoryReader(FakeCatalog([]))
    rect = GridRect(0, 0, 200, 50, cols=4, rows=1)
    image = np.zeros((50, 200, 3), dtype=np.uint8)
    image[:, :50] = (29, 3, 3)
    image[:, 50:100] = (3, 4, 44)
    image[:, 100:150] = (5, 34, 4)

    result = reader.read(image, rect)

    assert result.empty_cells == 1
    assert {(item.col, item.item_id, item.quantity) for item in result.items} == {
        (0, None, 1), (1, None, 1), (2, None, 1),
    }


def test_weak_icon_match_requires_a_stack(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items))
    rect = GridRect(left=20, top=20, width=624, height=260)
    altered = icons["chaos"].copy()
    cv2.rectangle(altered, (32, 29), (52, 54), (140, 120, 40, 255), -1)
    image = _render_inventory(rect, {(0, 0): (altered, None), (0, 1): (altered, None)})
    _draw_shipped_stack(image[rect.top : rect.top + 52, rect.left + 52 : rect.left + 104], "2")

    result = reader.read(image, rect)

    assert [(item.col, item.item_id, item.quantity) for item in result.items] == [(0, None, 1), (1, "chaos", 2)]
    for item in result.items:
        assert reader.config.min_confidence <= item.confidence < reader.config.unstacked_min_confidence


def test_strong_matches_survive_glow_across_grid_line(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items))
    rect = GridRect(20, 20, 104, 52, cols=2, rows=1)
    image = _render_inventory(
        rect, {(0, 0): (icons["divine"], None), (0, 1): (icons["chaos"], None)},
        background=reader.config.bg_bgr,
    )
    divider = rect.left + 52
    cv2.rectangle(image, (divider - 4, rect.top + 9), (divider + 4, rect.top + 17), (0, 112, 250), -1)

    result = reader.read(image, rect)

    assert [(item.col, item.item_id) for item in result.items] == [(0, "divine"), (1, "chaos")]


def test_reads_shipped_digits_as_a_stack(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items))
    rect = GridRect(left=20, top=20, width=624, height=260)
    image = _render_inventory(rect, {(0, 0): (icons["chaos"], None)})
    # In capture 1, the 6 comes from the gold counter, and 7 and 9 come from the gem level.
    _draw_shipped_stack(image[rect.top : rect.top + 52, rect.left : rect.left + 52], "679")

    result = reader.read(image, rect)
    assert len(result.items) == 1
    assert result.items[0].item_id == "chaos"
    assert result.items[0].quantity == 679
    assert result.items[0].value_divine_total == pytest.approx(0.02 * 679)


def test_reads_zero_with_disconnected_arcs() -> None:
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((43, 43, 3), np.uint8)
    three = _shipped_glyph("3")
    zero = np.where(_shipped_glyph("0") > 0, 255, 0).astype(np.uint8)
    zero[:, zero.shape[1] // 2] = 0
    cell[5:15, 5:10] = three[:, :, None]
    cell[6:15, 12:19] = zero[:, :, None]

    assert reader._read_stack(cell, retry=True) == (30, True)


def test_prefers_complete_glyph_to_longer_clipped_reading() -> None:
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    four = _shipped_glyph("4")
    reflection = cv2.resize(_shipped_glyph("1"), (3, 8), interpolation=cv2.INTER_AREA)
    reflection = np.where(reflection > 110, 165, 0)
    cell[6:17, 5:12] = four[:, :, None]
    # The glint passes the low threshold when the short crop also cuts off the foot of the 4.
    cell[6:14, 14:17] = reflection[:, :, None]

    assert reader._read_stack(cell, retry=True) == (4, True)


@pytest.mark.parametrize("quantity, scale", [("20", 1), ("37", 2), ("40", 2)])
def test_reads_dimmed_two_digit_stacks(tmp_path: Path, quantity: str, scale: int) -> None:
    items, icons, unknown = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items))
    rect = GridRect(0, 0, 104, 52, cols=2, rows=1)
    image = _render_inventory(
        rect, {(0, 0): (icons["chaos"], None), (0, 1): (unknown, None)},
        img_wh=(104, 52), background=reader.config.bg_bgr,
    )
    _draw_shipped_stack(image[:, :52], quantity)
    # The inventory filter dims artwork and text over the cell background.
    background = np.array(reader.config.bg_bgr)
    image = np.clip(background + (image.astype(float) - background) * 0.30, 0, 255).astype(np.uint8)
    image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    result = reader.read(image, GridRect(0, 0, 104 * scale, 52 * scale, cols=2, rows=1))

    by_col = {item.col: item for item in result.items}
    assert (by_col[0].item_id, by_col[0].quantity) == ("chaos", int(quantity))
    assert 1 not in by_col or by_col[1].item_id is None


@pytest.mark.timing  # varies with machine load: CI runs with -m "not timing"
def test_performance_under_200ms_with_many_templates(tmp_path: Path) -> None:
    base_items, icons, _ = _make_fake_icons(tmp_path / "icons")
    all_items = list(base_items)

    # Create 295 additional templates by varying colors and shapes (300 total in the catalog)
    extra_dir = tmp_path / "extra_icons"
    extra_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(295):
        tile = np.zeros((48, 48, 4), dtype=np.uint8)
        b = (40 + idx * 17) % 255
        g = (90 + idx * 31) % 255
        r = (140 + idx * 43) % 255
        cv2.circle(tile, (24, 24), 10 + (idx % 9), (b, g, r, 255), -1)
        cv2.rectangle(tile, (16, 16), (32, 32), (r, b, g, 255), 2)
        p = _save_rgba(extra_dir / f"extra_{idx}.png", tile)
        all_items.append(CatalogItem(f"extra_{idx}", f"Extra {idx}", "Misc", p, 0.001, 0.1))

    reader = InventoryReader(FakeCatalog(all_items), VisionConfig())
    rect = GridRect(left=20, top=20, width=600, height=250)

    # Fill all 60 cells to measure the worst case
    placements = {
        (r, c): (icons[base_items[(r * 12 + c) % 5].id], None)
        for r in range(5)
        for c in range(12)
    }
    img = _render_inventory(rect, placements, img_wh=(640, 290))
    result = reader.read(img, rect)

    assert len(result.items) == 60
    assert result.empty_cells == 0
    assert result.unrecognized_cells == 0
    assert result.elapsed_ms < 200.0


def test_debug_grid_and_path_inputs(tmp_path: Path) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    reader = InventoryReader(FakeCatalog(items), VisionConfig())
    rect = GridRect(left=15, top=15, width=600, height=250)
    img = _render_inventory(rect, {(0, 0): (icons["divine"], None)}, img_wh=(640, 290))

    screenshot_path = tmp_path / "shot.png"
    Image.fromarray(np.ascontiguousarray(img[:, :, ::-1]), mode="RGB").save(screenshot_path)

    res_from_path = reader.read(screenshot_path, rect)
    assert len(res_from_path.items) == 1
    assert res_from_path.items[0].item_id == "divine"

    grid_out = debug_grid(screenshot_path, rect, tmp_path / "debug" / "grid.png")
    assert grid_out.is_file()
    with Image.open(grid_out) as saved_img:
        assert saved_img.size == (640, 290)

    with pytest.raises(ValueError):
        reader.read(img, GridRect(left=100, top=100, width=600, height=250))
    with pytest.raises(FileNotFoundError):
        reader.read(tmp_path / "missing.png", rect)


def test_cli_late_import_and_json_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    fake_catalog = FakeCatalog(items)
    fake_mod = types.ModuleType("truediv.catalog")
    fake_mod.LocalCatalog = lambda cache_dir: fake_catalog  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "truediv.catalog", fake_mod)

    rect = GridRect(left=20, top=20, width=600, height=250)
    img = _render_inventory(rect, {(0, 0): (icons["divine"], None)}, img_wh=(640, 290))
    shot_path = tmp_path / "cli_shot.png"
    Image.fromarray(np.ascontiguousarray(img[:, :, ::-1]), mode="RGB").save(shot_path)

    exit_code = vision.main(
        [str(shot_path), "--rect", "20,20,600,250", "--cache", str(tmp_path)]
    )
    assert exit_code == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["empty_cells"] == 59
    assert payload["unrecognized_cells"] == 0
    assert payload["items"][0]["item_id"] == "divine"
    assert payload["total_divine"] == pytest.approx(1.0)


def test_number_in_bottom_corner_is_never_a_quantity() -> None:
    # Wombgift level, tablet uses, waystone tier, and gem level go in the BOTTOM corner;
    # only the top-left corner is the stack (without a stack, quantity 1).
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    _draw_shipped_stack(cell[32:], "81")
    assert reader._read_stack(cell, retry=True)[0] == 1
    _draw_shipped_stack(cell, "3")
    assert reader._read_stack(cell, retry=True)[0] == 3


def _glyph(x: int, width: int, height: int = 10) -> Glyph:
    pixels = np.full((height, width), 255, np.uint8)
    return Glyph(x, 5, pixels, pixels > 0)


def test_template_and_neighbor_agreeing_accept_a_soft_digit() -> None:
    reader = InventoryReader(FakeCatalog([]))
    glyph = _glyph(5, 6)
    key = (glyph.pixels.shape, glyph.pixels.tobytes())
    # Scores below individual floors (0.65 correlation and 0.85 kNN), but template and kNN agree.
    assert reader._match_digits([glyph], 0.65, 0.0, {key: (6, 0.60, 6, 0.78)})[0] == 6
    assert reader._match_digits([glyph], 0.65, 0.0, {key: (6, 0.60, 8, 0.78)}) == (1, 0.0)


def test_one_that_widens_at_a_lower_cut_was_the_stem_of_another_digit() -> None:
    best = [_glyph(5, 3), _glyph(11, 3)]  # "11" at the high threshold
    lower = [_glyph(5, 3), _glyph(9, 7)]  # second glyph thickens at the low threshold: "14"
    assert _recover_stems(11, 0.96, best, [(11, 0.96, best), (14, 0.93, lower)]) == 14
    # A "1" that stays thin really is "1", and a much worse read does not win.
    thin = [_glyph(5, 3), _glyph(11, 4)]
    assert _recover_stems(11, 0.96, best, [(11, 0.96, best), (14, 0.93, thin)]) == 11
    assert _recover_stems(11, 0.96, best, [(11, 0.96, best), (14, 0.80, lower)]) == 11


def test_read_quantity_for_cells_recognized_by_another_reader() -> None:
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    assert reader.read_quantity(cell) == 1
    _draw_shipped_stack(cell, "20")
    assert reader.read_quantity(cell) == 20
    _draw_shipped_stack(cell[32:], "81")  # the bottom corner does not change the quantity
    assert reader.read_quantity(cell) == 20


def test_read_quantity_leaves_a_weak_digit_pending(monkeypatch) -> None:
    """An unreadable counter and an absent counter give different results."""
    reader = InventoryReader(FakeCatalog([]))
    cell = np.zeros((52, 52, 3), np.uint8)
    _draw_shipped_stack(cell, "4")
    assert reader.read_quantity(cell) == 4
    weak = reader.config.quantity_min_score - 0.03
    monkeypatch.setattr(reader, "_match_digits", lambda glyphs, floor, penalty, cache, narrow=False: (4, weak))
    other = cell.copy()
    other[51, 51] = 1  # different pixels: does not come from the stack cache
    assert reader.read_quantity(other) is None
    monkeypatch.setattr(reader, "_match_digits", lambda *a, **kw: pytest.fail("A quantidade pendente sai do cache."))
    assert reader.read_quantity(other) is None



def test_cli_runs_as_module(tmp_path):
    """`python -m truediv.vision` called main() before defining functions at the end of the module (NameError)."""
    import subprocess
    import sys

    image = np.zeros((40, 40, 3), dtype=np.uint8)
    path = tmp_path / "blank.png"
    cv2.imwrite(str(path), image)
    cache = Path(__file__).resolve().parents[1] / "data" / "cache"
    result = subprocess.run([sys.executable, "-m", "truediv.vision", str(path), "--cache", str(cache)],
                            capture_output=True, text=True, timeout=120)
    assert "NameError" not in result.stderr
