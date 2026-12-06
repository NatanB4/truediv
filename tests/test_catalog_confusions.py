"""Clean inventory renders from the offline trade-art cache."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from truediv.base_catalog import BaseCatalog
from truediv.catalog import LocalCatalog
from truediv.contracts import DetectedItem, GridRect, SnapshotResult
from truediv.footprint import Footprint, Piece
from truediv.image_file import read_image
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import PAD, SCALE, MoneyReader, _rgba, money_arts
from truediv.money_twins import OutsideTwins
from truediv.pixel_cache import PixelLRU
from truediv.stacking import stacks
from truediv.unique_reader import UniqueReader
from truediv.vision import InventoryReader

BACKGROUND = (29, 1, 1)
SIZE = 52
# Exact counts and non-confirmation from 28e7c8d, using these same renders and art.
MAIN_STACK_ERRORS = {
    ("Exalted Orb", False, 9): {9: 4, 19: 1, 99: 14},
    ("Exalted Orb", False, 10): {9: 4, 19: 1, 99: 48},
    ("Exalted Orb", False, 11): {9: 4, 40: 1, 99: 19},
    ("Exalted Orb", True, 9): {9: 4, 10: 1, 19: 1, 20: 1, 40: 1, 99: 1},
    ("Exalted Orb", True, 10): {9: 4, 19: 1, 40: 1, 99: 14},
    ("Exalted Orb", True, 11): {9: 1, 10: None, 20: 1, 40: 417},
    ("Chaos Orb", True, 9): {20: 1},
    ("Chaos Orb", True, 10): {10: 1, 99: 1},
    ("Divine Orb", True, 10): {20: 2, 40: 4},
    ("Divine Orb", True, 11): {10: 1, 20: 2, 40: 4, 99: 9},
}


@pytest.fixture(scope="module")
def cache():
    configured = os.environ.get("TRUEDIV_TEST_CACHE")
    path = Path(configured) if configured else Path(__file__).resolve().parents[1] / "data/cache"
    if not OfficialMoneyCatalog(path).arts():
        pytest.skip("Provide an offline official-art cache via TRUEDIV_TEST_CACHE")
    return path


@pytest.fixture(scope="module")
def arts(cache):
    catalog = LocalCatalog(cache)
    return {art.name: art for art in reversed(money_arts(catalog.items(), BaseCatalog(cache))) if art.money}


def render(art):
    icon = _rgba(art.path)
    width = round(47 * SCALE)
    scaled = cv2.resize(icon, (width, width), interpolation=cv2.INTER_AREA)
    transparent = (scaled[:, :, 3:] / 255).astype(np.float32)
    cell = np.full((SIZE, SIZE, 3), BACKGROUND, dtype=np.uint8)
    inset = (SIZE - width) // 2
    cell[inset:inset + width, inset:inset + width] = (
        scaled[:, :, :3] * transparent + cell[inset:inset + width, inset:inset + width] * (1 - transparent)
    ).round().astype(np.uint8)
    return cell


def region(cell):
    return cv2.copyMakeBorder(cell, PAD, PAD, PAD, PAD, cv2.BORDER_REPLICATE)


def highlight(cell):
    return cv2.addWeighted(cell, 1.08, np.full_like(cell, (90, 74, 65)), 0.23, 0)


def write_stack(cell, number, intensity=255, top=5, cap_height=None):
    x = 3
    digits = Path(__file__).resolve().parents[1] / "data/digits"
    for digit in number:
        glyph = read_image(digits / f"{digit}.png", cv2.IMREAD_GRAYSCALE)
        if cap_height is not None:
            width = round(glyph.shape[1] * cap_height / glyph.shape[0])
            glyph = cv2.resize(glyph, (width, cap_height), interpolation=cv2.INTER_AREA)
        glyph = glyph > 0
        height, width = glyph.shape
        cell[top:top + height, x:x + width][glyph] = intensity
        x += width + 2


def write_level(cell, roman, intensity=255, right=49):
    widths = {"I": 3, "V": 8, "X": 8}
    x = right - sum(widths[glyph] + 2 for glyph in roman)
    for glyph in roman:
        w = widths[glyph]
        ink = (intensity,) * 3
        if glyph == "I":
            cell[39:50, x:x + w] = ink
        else:
            cv2.line(cell, (x, 39), (x + (w - 1 if glyph == "X" else w // 2), 49), ink, 2)
            cv2.line(cell, (x + w - 1, 39), (x if glyph == "X" else x + w // 2, 49), ink, 2)
        x += w + 2


@pytest.mark.parametrize("highlighted", [False, True])
def test_gnawed_rib_only_suggests_a_pending_identity(arts, highlighted):
    gnawed, preserved = (arts[name] for name in ("Gnawed Rib", "Preserved Rib"))
    reader = MoneyReader([gnawed, preserved])
    twins = OutsideTwins(reader, {preserved.name})
    cell = render(gnawed)
    write_stack(cell, "7")
    veto = twins.confirm(region(highlight(cell) if highlighted else cell), preserved.name)
    assert veto is not None and veto.identity_pending and veto.art.name == gnawed.name
    assert not reader.is_money_hit(veto)
    cell = render(preserved)
    write_stack(cell, "7")
    assert twins.confirm(region(highlight(cell) if highlighted else cell), preserved.name) is None


def test_dimmed_highlighted_omen_fallback_is_pending(cache, arts):
    original = "Omen of Sinistral Annulment"
    rival = "Omen of Dextral Coronation"
    money = MoneyReader([arts[name] for name in (original, rival, "Omen of Dextral Alchemy")])
    twins = OutsideTwins(money, {original})
    cell = (render(arts[rival]) * 0.43 + 8).astype(np.uint8)
    write_stack(cell, "7", intensity=190)
    cell = highlight(cell)
    top, _, quantity = InventoryReader(LocalCatalog(cache))._read_occupied_cell(cell, False)
    assert top.name == original and quantity == 7
    veto = twins.confirm(region(cell), top.name)
    assert veto is not None and veto.art.name == rival and not money.is_money_hit(veto)


@pytest.mark.parametrize("unique_width", [0, 1, 2])
def test_color_cut_cannot_confirm_a_different_item_on_reread(arts, monkeypatch, unique_width):
    original = arts["Omen of Sinistral Annulment"]
    rival = arts["Omen of Dextral Coronation"]
    cell = render(rival)
    write_stack(cell, "7")
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[:52, :52] = cell
    singles = [Footprint(col, 0, 1, 1) for col in range(max(1, unique_width))]
    monkeypatch.setattr("truediv.unique_reader.solve", lambda *_: singles)
    monkeypatch.setattr("truediv.unique_reader.merge_candidates", lambda *_: [])
    suggestion = "A Unique Item" if unique_width else rival.name
    piece = Piece(Footprint(0, 0, unique_width, 1), (suggestion,), 0.95) if unique_width else Piece(singles[0], (), -1.0)
    monkeypatch.setattr("truediv.unique_reader.identify", lambda *_: [piece])
    monkeypatch.setattr(UniqueReader, "_neighbor_hypotheses", lambda *_: None)
    monkeypatch.setattr("truediv.unique_reader.REREAD_PREFETCH", False)
    reader = object.__new__(UniqueReader)
    reader._parallel_embedder = None
    reader.divider = SimpleNamespace(predict=lambda _: (None, SimpleNamespace(cut=(("v", 0, 0),))))
    reader.art = SimpleNamespace(shortlists=lambda *_: None, fused=lambda *_: None)
    reader.money = MoneyReader([] if unique_width else [original, rival])
    reader._money_cache = PixelLRU(16)
    reader._money_arts = {}
    reader.money_prices = SimpleNamespace(value=lambda _: 0.0)
    reader.prices = SimpleNamespace(value=lambda _: 0.0)
    reader.currency_value = lambda _: 0.0
    rejected = [DetectedItem(0, f.col, "weak-omen", original.name, 7, 0.84, 1.0, 7.0, 700.0) for f in singles]
    with ThreadPoolExecutor(max_workers=2) as pool:
        reader._pool = pool
        result, inventory = reader.scan(frame, lambda _: SnapshotResult(
            items=rejected, total_divine=7.0 * len(rejected), total_exalted=700.0 * len(rejected),
        ))
    assert inventory == {}
    assert all(item.item_id is None for item in result.items)
    assert [item.suggested_name for item in result.items if item.suggested_name] == [suggestion]
    assert result.total_divine == result.total_exalted == 0


def test_uncorroborated_outside_rune_is_only_a_suggestion(arts):
    own = arts["Glacial Rune"]
    rival = arts["Lesser Inspiration Rune"]
    money = MoneyReader([own, rival])
    twins = OutsideTwins(money, {own.name})
    cell = render(rival)
    hit = twins.confirm(region(cell), own.name)
    assert hit is not None and hit.art.name == rival.name
    assert hit.identity_pending and not money.is_money_hit(hit)


@pytest.mark.parametrize("highlighted", [False, True])
@pytest.mark.parametrize(("name", "number", "top"), [("Exalted Orb", "20", 7), ("Chaos Orb", "16", 5)])
def test_clean_currency_counter_is_not_an_implicit_one(cache, arts, name, number, top, highlighted):
    cell = render(arts[name])
    # The shipped exemplars come from different screenshots and need a common height.
    write_stack(cell, number, intensity=200, top=top, cap_height=9)
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[:52, :52] = highlight(cell) if highlighted else cell
    reader = InventoryReader(LocalCatalog(cache))
    (item,) = reader.read_positions(frame, GridRect(0, 0, 630, 262), [(0, 0)]).items
    assert item.name == name and item.quantity == int(number)


@pytest.fixture(scope="module")
def currency_reader(cache):
    return InventoryReader(LocalCatalog(cache))


@pytest.mark.parametrize(("name", "top"), [("Exalted Orb", 7), ("Chaos Orb", 5), ("Divine Orb", 3)])
@pytest.mark.parametrize("highlighted", [False, True])
@pytest.mark.parametrize("height", [9, 10, 11])
@pytest.mark.parametrize("expected", [1, 9, 10, 19, 20, 40, 99])
def test_stack_render_never_overcounts_or_regresses_main(currency_reader, arts, name, top, highlighted, height, expected):
    cell = render(arts[name])
    write_stack(cell, str(expected), intensity=200, top=top, cap_height=height)
    item, _, count = currency_reader._read_occupied_cell(highlight(cell) if highlighted else cell, False)
    assert item is not None and item.name == name
    assert count is None or 1 <= count <= expected
    main = MAIN_STACK_ERRORS.get((name, highlighted, height), {}).get(expected, expected)
    if main == expected:
        assert count == expected
    elif main is None:
        assert count in (None, expected)
    elif main < expected and count is not None:
        assert count >= main


@pytest.mark.parametrize("highlighted", [False, True])
def test_exalted_with_ambiguous_tall_digits_is_pending(currency_reader, arts, highlighted):
    cell = render(arts["Exalted Orb"])
    write_stack(cell, "20", intensity=200, top=5, cap_height=11)
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[:52, :52] = highlight(cell) if highlighted else cell
    (item,) = currency_reader.read_positions(frame, GridRect(0, 0, 630, 262), [(0, 0)]).items
    assert item.name == "Exalted Orb" and item.quantity is None and item.pending_item_id == "exalted"


def test_bright_tall_exalted_counter_needs_corroboration(currency_reader, arts):
    cell = render(arts["Exalted Orb"])
    write_stack(cell, "20", intensity=255, top=5, cap_height=11)
    item, _, count = currency_reader._read_occupied_cell(cell, False)
    assert item is not None and item.name == "Exalted Orb" and count in (None, 20)


def test_highlighted_chaos_does_not_confirm_a_partial_stack(currency_reader, arts):
    cell = render(arts["Chaos Orb"])
    write_stack(cell, "16", intensity=200, top=5, cap_height=10)
    item, _, count = currency_reader._read_occupied_cell(highlight(cell), False)
    assert item is not None and item.name == "Chaos Orb" and count in (None, 16)


def test_highlighted_crowded_exalted_count_stays_pending(currency_reader, arts):
    cell = render(arts["Exalted Orb"])
    write_stack(cell, "99", intensity=200, top=7, cap_height=10)
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[:52, :52] = highlight(cell)
    (item,) = currency_reader.read_positions(frame, GridRect(0, 0, 630, 262), [(0, 0)]).items
    assert item.name == "Exalted Orb" and item.quantity is None and item.pending_item_id == "exalted"


@pytest.mark.parametrize(("name", "top"), [("Exalted Orb", 7), ("Chaos Orb", 5), ("Divine Orb", 3)])
@pytest.mark.parametrize("highlighted", [False, True])
@pytest.mark.parametrize("height", [9, 10, 11])
@pytest.mark.parametrize("expected", [40, 99])
def test_dimmed_stack_render_never_overcounts(currency_reader, arts, name, top, highlighted, height, expected):
    cell = render(arts[name])
    write_stack(cell, str(expected), intensity=200, top=top, cap_height=height)
    if highlighted:
        cell = highlight(cell)
    cell = (cell * .36 + np.array([20, 3, 3])).astype(np.uint8)
    count = currency_reader.read_quantity(cell)
    item, _, catalog_count = currency_reader._read_occupied_cell(cell, False)
    assert count is None or 1 <= count <= expected
    if item is not None:
        assert item.name == name
        assert catalog_count is None or 1 <= catalog_count <= expected


def test_uncut_spirit_gem_requires_level_evidence(arts):
    low, high = (arts[f"Uncut Spirit Gem (Level {level})"] for level in (4, 17))
    assert low.path == high.path
    assert not stacks(high)
    reader = MoneyReader([low, high])
    blank_level = reader.read(region(render(high)))
    assert blank_level.level_pending
    for art, numeral, intensity in ((low, "IV", 255), (high, "XVII", 155)):
        cell = render(art)
        if intensity < 255:
            cell = (cell * 0.55).astype(np.uint8)
        write_level(cell, numeral, intensity)
        hit = reader.read(region(cell))
        assert reader.is_money_hit(hit) and not hit.level_pending and hit.art.name == art.name


def test_uncut_levels_distinguish_v_from_x_and_accept_a_faded_v(arts):
    levels = [
        ("Uncut Spirit Gem (Level 14)", "XIV", 255, 49),
        ("Uncut Spirit Gem (Level 19)", "XIX", 255, 49),
        ("Uncut Support Gem (Level 5)", "V", 155, 44),
    ]
    reader = MoneyReader([arts[name] for name, *_ in levels])
    for name, numeral, intensity, right in levels:
        cell = render(arts[name])
        if intensity < 255:
            cell = (cell * 0.55).astype(np.uint8)
        write_level(cell, numeral, intensity, right)
        hit = reader.read(region(cell))
        assert reader.is_money_hit(hit) and not hit.level_pending and hit.art.name == name


@pytest.mark.parametrize("offset", [-8, -7, 0, 8])
@pytest.mark.parametrize("highlighted", [False, True])
def test_shifted_spirit_level_is_read_from_the_strokes(arts, offset, highlighted):
    expected, rival = (arts[f"Uncut Spirit Gem (Level {n})"] for n in (14, 19))
    reader = MoneyReader([expected, rival])
    cell = render(expected)
    write_level(cell, "XIV", right=44 + offset)
    hit = reader.read(region(highlight(cell) if highlighted else cell))
    assert reader.is_money_hit(hit) and not hit.level_pending and hit.art.name == expected.name


@pytest.fixture(scope="module")
def support_reader(cache, arts):
    from truediv.engine_reading import ReadingMixin
    from truediv.price_client import DEFAULT_URL
    from truediv.unique_catalog import UniqueCatalog
    from truediv.unique_reader import UniqueReader

    model_root = cache.parent / "models"
    if not (model_root / "mobilenetv2-features.onnx").is_file():
        pytest.skip("The offline reader model is absent")
    support = [a for name, a in arts.items() if name.startswith("Uncut Support Gem (Level ")]
    engine = ReadingMixin()
    engine.reader = InventoryReader(LocalCatalog(cache))
    engine.unique_reader = UniqueReader(model_root, UniqueCatalog(DEFAULT_URL, cache), cache, MoneyReader(support))
    engine.unique_reader.ready_new_arts()
    try:
        yield engine
    finally:
        engine._close_reader()


@pytest.mark.parametrize("offset", [-8, 8])
@pytest.mark.parametrize(("level", "numeral"), [(1, "I"), (2, "II"), (3, "III"), (4, "IV"), (5, "V")])
def test_engine_keeps_shifted_highlighted_support_levels_correct_or_pending(arts, support_reader, level, numeral, offset):
    item = arts[f"Uncut Support Gem (Level {level})"]
    cell = render(item)
    write_level(cell, numeral, right=44 + offset)
    frame = np.zeros((262, 630, 3), np.uint8)
    frame[52:105, 105:158] = cv2.resize(highlight(cell), (53, 53), interpolation=cv2.INTER_NEAREST)
    result, extra, _ = support_reader._read_grid(frame)
    (detected,) = [i for i in result.items if (i.row, i.col) == (1, 2)]
    assert detected.item_id in (None, item.item_id)
    assert set(extra) <= {item.item_id}
    if not extra:
        assert detected.name == "Uncut Support Gem" and detected.item_id is None


@pytest.mark.parametrize("highlighted", [False, True])
@pytest.mark.parametrize(("first", "second"), [
    ("Kulemak's Invitation", "Splinter of Esh"),
    ("Inspiration Rune", "Lesser Inspiration Rune"),
    ("Body Rune", "Lesser Body Rune"),
    ("Omen of Dextral Coronation", "Omen of Sinistral Annulment"),
    ("Omen of Corruption", "Omen of Dextral Annulment"),
    ("Omen of Dextral Exaltation", "Omen of Dextral Erasure"),
])
def test_confusing_art_can_still_be_confirmed_with_overlaid_counts(arts, first, second, highlighted):
    reader = MoneyReader([arts[first], arts[second]])
    for name in (first, second):
        cell = render(arts[name])
        write_stack(cell, "7")
        hit = reader.read(region(highlight(cell) if highlighted else cell))
        assert reader.is_money_hit(hit) and hit.art.name == name


def test_dim_waystone_numeral_is_corroborated_by_its_art(arts):
    names = [f"Waystone (Tier {tier})" for tier in (12, 13)]
    reader = MoneyReader([arts[name] for name in names])
    for name, numeral in zip(names, ("XII", "XIII"), strict=True):
        cell = (render(arts[name]) * 0.62).astype(np.uint8)
        write_level(cell, numeral, 155)
        hit = reader.read(region(cell))
        assert reader.is_money_hit(hit) and not hit.level_pending and hit.art.name == name


@pytest.mark.parametrize(("name", "number", "gain", "intensity", "top"), [
    ("Orb of Annulment", "1", 0.68, 150, 7),
    ("Glassblower's Bauble", "1", 0.68, 115, 5),
    ("Fenumus' Rune of Agony", "2", 1.0, 150, 3),
    ("Exalted Orb", "20", 0.68, 150, 5),
])
def test_counter_strokes_are_read_separately_from_the_art(cache, arts, name, number, gain, intensity, top):
    reader = InventoryReader(LocalCatalog(cache))
    cell = (render(arts[name]) * gain).astype(np.uint8)
    write_stack(cell, number, intensity, top)
    item, _, count = reader._read_occupied_cell(cell, multicell=False)
    assert item is not None and item.name == name and count == int(number)
    item, _, count = reader._read_occupied_cell(render(arts[name]), multicell=False)
    assert item is not None and item.name == name and count in (1, None)
