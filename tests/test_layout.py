import json
from pathlib import Path
import sys
import types

import numpy as np
from PIL import Image, PngImagePlugin
import pytest

from test_vision import FakeCatalog, _make_fake_icons, _render_inventory
from truediv import vision
from truediv.contracts import GridRect
from truediv.layout import grid_rect_for, grid_rect_for_image, inventory_is_open, stack_counts_validated
from truediv.windows_capture import WindowsInventory


@pytest.mark.parametrize(("size", "expected"), [
    ((1920, 1080), GridRect(1272, 591, 630, 262)),
    ((2560, 1440), GridRect(1696, 788, 840, 349)),
    ((3840, 2160), GridRect(2544, 1182, 1260, 524)),
    ((3440, 1440), GridRect(2576, 788, 840, 349)),
    ((5120, 1440), GridRect(4256, 788, 840, 349)),
    ((2560, 1600), GridRect(1600, 876, 933, 388)),
    ((1280, 720), GridRect(848, 394, 420, 175)),
])
def test_grid_rect_scales_by_height_from_the_right(size: tuple[int, int], expected: GridRect) -> None:
    assert grid_rect_for(*size) == expected


@pytest.mark.parametrize(("width", "height", "validated"), [
    (630, 262, True), (840, 349, True), (1260, 524, True),
    (629, 262, False), (631, 262, False), (630, 261, False), (630, 263, False),
    (839, 349, False), (840, 350, False), (1259, 524, False), (1260, 525, False),
])
def test_only_exact_grid_sizes_have_validated_stack_counts(width, height, validated):
    frame = np.zeros((height, width, 3), np.uint8)
    assert stack_counts_validated(frame) is validated


@pytest.mark.parametrize(("client", "crop", "validated"), [
    ((1920, 1080), (630, 262), True), ((2560, 1440), (840, 349), True), ((3840, 2160), (1260, 524), True),
    ((1920, 1079), (629, 262), False), ((1920, 1081), (631, 262), False),
])
def test_live_inventory_crop_uses_exact_grid_dimensions(client, crop, validated):
    desktop = WindowsInventory.__new__(WindowsInventory)
    desktop._client = lambda _: (*client, 100, 90)
    desktop.screen = types.SimpleNamespace(grab=lambda bounds: np.zeros((bounds["height"], bounds["width"], 4), np.uint8))
    rect = grid_rect_for(*client)
    frame = desktop.grab_grid(1)
    assert (rect.width, rect.height) == crop == (frame.shape[1], frame.shape[0])
    assert stack_counts_validated(frame) is validated


@pytest.mark.parametrize("size", [(100, 1080), (1920, 0), (1920, 8)])
def test_grid_rect_rejects_images_that_cannot_fit_inventory(size: tuple[int, int]) -> None:
    with pytest.raises(ValueError):
        grid_rect_for(*size)


@pytest.mark.parametrize("thumbnail", [False, True])
def test_grid_detection_requires_both_axes(thumbnail: bool) -> None:
    width, height = (157, 66) if thumbnail else (840, 349)
    grid = np.full((height, width, 3), 14, dtype=np.uint8)
    for col in range(1, 12):
        grid[:, round(col * width / 12)] = 60
    assert not inventory_is_open(grid, thumbnail=thumbnail)
    for row in range(1, 5):
        grid[round(row * height / 5), :] = 60
    assert inventory_is_open(grid, thumbnail=thumbnail)


def test_grid_detection_tolerates_multi_cell_items_hiding_half_of_dividers() -> None:
    width, height = 840, 349
    grid = np.full((height, width, 3), 14, dtype=np.uint8)
    for col in range(1, 12):
        grid[:, round(col * width / 12)] = 60
    for row in range(1, 5):
        grid[round(row * height / 5), :] = 60
    # Four 2x3 items cover ~58% of 4 vertical dividers (~42% remains visible below).
    for start_col in (0, 2, 4, 6):
        x0 = round(start_col * width / 12) + 2
        x1 = round((start_col + 2) * width / 12) - 2
        y1 = round(2.9 * height / 5)
        grid[2:y1, x0:x1] = 28
    assert inventory_is_open(grid)
    noise = np.random.default_rng(7).integers(0, 255, (height, width, 3), dtype=np.uint8)
    assert not inventory_is_open(noise)


@pytest.mark.parametrize(("size", "column_shifts", "row_dividers", "expected_shift"), [
    pytest.param((1920, 1080), (6,) * 11, True, 6, id="right"),
    pytest.param((1920, 1080), (-6,) * 11, True, -6, id="left"),
    pytest.param((1920, 1080), (0,) * 11, True, 0, id="nominal"),
    pytest.param((1920, 1080), (2,) * 11, True, 0, id="within-tolerance"),
    pytest.param((1920, 1080), (6,) * 11, False, 0, id="missing-rows"),
    pytest.param((1920, 1080), (6,) * 7, True, 0, id="too-few-columns"),
    pytest.param((1920, 1080), (6,) * 8 + (-6,) * 3, True, 0, id="conflicting-columns"),
    pytest.param((2560, 1440), (8,) * 11, True, 8, id="1440p"),
])
def test_inventory_crop_realigns_a_consistent_horizontal_offset(
    tmp_path: Path, size: tuple[int, int], column_shifts: tuple[int, ...], row_dividers: bool, expected_shift: int,
) -> None:
    width, height = size
    rect = grid_rect_for(width, height)
    top = rect.top
    image = np.full((height, width, 3), 14, dtype=np.uint8)
    for column, shift in enumerate(column_shifts, start=1):
        x = rect.left + round(column * rect.width / rect.cols) + shift
        image[top : top + rect.height, x] = 70
    if row_dividers:
        for row in range(1, rect.rows):
            image[top + round(row * rect.height / rect.rows), :] = 70
    shot = tmp_path / "inventory.png"
    Image.fromarray(image[:, :, ::-1]).save(shot)

    def grab(region):
        x, y = region["left"] - 100, region["top"] - 90
        return image[y : y + region["height"], x : x + region["width"]]

    desktop = WindowsInventory.__new__(WindowsInventory)
    desktop._client = lambda _: (width, height, 100, 90)
    desktop.screen = types.SimpleNamespace(grab=grab)
    expected = GridRect(rect.left + expected_shift, top, rect.width, rect.height)
    assert grid_rect_for_image(shot, align=True) == expected
    assert np.array_equal(
        desktop.grab_grid(1),
        image[top : top + rect.height, expected.left : expected.left + rect.width],
    )


def test_grid_rect_for_image_reads_dimensions_without_decoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shot = tmp_path / "inventory.png"
    Image.new("RGB", (1920, 1080)).save(shot)

    def fail_on_decode(_):
        pytest.fail("O cálculo pelas dimensões decodificou os pixels")

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", fail_on_decode)
    assert grid_rect_for_image(shot) == GridRect(1272, 591, 630, 262)


def test_scaled_inventory_across_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    catalog = FakeCatalog(items)
    fake_module = types.ModuleType("truediv.catalog")
    fake_module.LocalCatalog = lambda cache: catalog
    monkeypatch.setitem(sys.modules, "truediv.catalog", fake_module)
    shots = tmp_path / "shots"
    shots.mkdir()
    shot = shots / "inventory.png"
    size = (3840, 2160)
    rect = GridRect(2544, 1182, 1260, 524)
    image = _render_inventory(rect, {(3, 9): (icons["divine"], None)}, img_wh=size)
    # Preserve divider contrast after reducing 4K to the reference scale.
    for col in range(1, 12):
        x = rect.left + round(col * rect.width / 12)
        image[rect.top : rect.top + rect.height, x] = 60
    for row in range(1, 5):
        y = rect.top + round(row * rect.height / 5)
        image[y, rect.left : rect.left + rect.width] = 60
    Image.fromarray(image[:, :, ::-1]).save(shot)

    overlay = tmp_path / "overlay.png"
    assert vision.main([str(shot), "--debug-grid", str(overlay)]) == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert snapshot["empty_cells"] == 59
    assert [(item["row"], item["col"], item["item_id"]) for item in snapshot["items"]] == [(3, 9, "divine")]
    with Image.open(overlay) as marked:
        assert marked.getpixel((rect.left, rect.top)) == (255, 255, 0)
