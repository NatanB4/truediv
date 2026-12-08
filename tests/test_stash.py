from pathlib import Path

import cv2
import numpy as np
import pytest

from truediv.contracts import GridRect
from truediv.stash_layout import StashLayoutError, locate_stash
from truediv.stash_reader import StashReader, StashUniqueReader
from truediv.catalog import LocalCatalog
from truediv.vision import InventoryReader, VisionConfig
from synthetic_grids import CACHE, grid


def blank_tab(cells, span=630):
    frame = np.full((span, span, 3), 22, np.uint8)
    for index in range(1, cells):
        line = round(index * span / cells)
        frame[line, :] = frame[:, line] = 48
    return frame


@pytest.mark.parametrize(("tab", "cells"), [("normal", 12), ("quad", 24)])
@pytest.mark.parametrize(("width", "height"), [(1920, 1080), (3440, 1440)])
def test_localizes_both_grid_axes(tab, cells, width, height):
    scale = height / 1080
    x, y, span = (round(value * scale) for value in (16, 124, 630))
    frame = np.zeros((height, width, 3), np.uint8)
    frame[y:y + span, x:x + span] = blank_tab(cells, span)
    rect = locate_stash(frame, tab=tab)
    assert (rect.rows, rect.cols) == (cells, cells)
    assert abs(rect.left - x) <= 2 * scale
    assert abs(rect.top - y) <= 2 * scale
    assert abs(rect.width - span) <= 4 * scale
    assert abs(rect.height - span) <= 4 * scale


def test_rejects_incomplete_blank_and_wrong_tab():
    tab = blank_tab(12)
    for frame in (tab[:552], np.zeros_like(tab), blank_tab(24)):
        with pytest.raises(StashLayoutError):
            locate_stash(frame)


@pytest.mark.parametrize(("tab", "size"), [("normal", 12), ("quad", 24)])
def test_reads_tail_cells(tab, size):
    coins = InventoryReader(LocalCatalog(CACHE))
    art, _ = grid(83, {(0, 0): ("divine", 10), (0, 1): ("vaal", 7)})
    frame = blank_tab(size, size * 52)
    frame[-52:, -104:-52] = art[:52, :52]
    frame[-52:, -52:] = art[:52, 53:105]
    frame[-52, -104:] = 48
    frame[-52:, -104] = frame[-52:, -52] = 48
    height, width = frame.shape[:2]
    snapshot = StashReader(coins, tab=tab).read(frame, rect=GridRect(0, 0, width, height, size, size))
    assert snapshot.occupied_cells == 2
    assert snapshot.empty_cells == size ** 2 - 2
    assert {(item.row, item.col): (item.item_id, item.quantity) for item in snapshot.items} == {
        (size - 1, size - 2): ("divine", 10), (size - 1, size - 1): ("vaal", 7),
    }
    assert snapshot.to_dict()["source"] == "stash"
    with pytest.raises(StashLayoutError):
        StashReader(coins, tab=tab).read(frame, rect=GridRect(0, 0, width, height, 5, 12))


def test_unreadable_stack_stays_pending(tmp_path):
    coins = InventoryReader(LocalCatalog(CACHE), VisionConfig(digits_dir=tmp_path))
    art, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = art[:52, :52]
    item, = StashReader(coins).read(frame).items
    assert (item.row, item.col, item.pending_item_id) == (0, 0, "divine")
    assert item.item_id is item.quantity is item.value_divine_total is None


@pytest.mark.parametrize("matching_read", [False, True])
def test_conflicting_counter_ink_keeps_stash_quantity_pending(monkeypatch, matching_read):
    from truediv import stash_reader
    from truediv.stack_counter import CounterReading

    stacked, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = stacked[:52, :52]
    coins = InventoryReader(LocalCatalog(CACHE))

    def contrast(cell, count, read):
        assert np.array_equal(cell, frame[:52, :52])
        assert count == 10
        return CounterReading(10, True, 0.99) if matching_read else None, np.zeros_like(cell)

    def crops(*_):
        pytest.fail("The fallback must not override conflicting ink")

    monkeypatch.setattr(stash_reader, "contrast_counter", contrast)
    monkeypatch.setattr(stash_reader, "counter_crops", crops)
    rect = GridRect(0, 0, 630, 630, 12, 12)
    item, = StashReader(coins).read(frame, rect=rect).items

    assert item.pending_item_id == "divine"
    assert item.item_id is item.quantity is item.value_divine_total is None


@pytest.mark.parametrize(("tab", "size"), [("normal", 12), ("quad", 24)])
def test_matches_multicell_unique_below_inventory_rows(tab, size):
    from truediv.image_file import read_image
    from truediv.segmenter import Footprint
    from truediv.unique_catalog import UniqueCatalog

    seed = Path(__file__).resolve().parents[1] / "seed" / "data"
    catalog = UniqueCatalog("https://example.com", seed / "cache")
    goldrim = next(item for item in catalog.items.values() if item.name == "Goldrim")
    icon = read_image(catalog.icon_path(goldrim), cv2.IMREAD_UNCHANGED)
    span = round(size * 52.5)
    start, end = round((size - 3) * 52.5), round((size - 1) * 52.5)
    frame = blank_tab(size, span)
    box = frame[start:end, start:end]
    box[:] = (50, 22, 17)
    art = cv2.resize(icon, (end - start, end - start), interpolation=cv2.INTER_AREA)
    alpha = art[:, :, 3:] / 255
    box[:] = art[:, :, :3] * alpha + box * (1 - alpha)
    uniques = StashUniqueReader(seed / "models", catalog, shape=(size, size))
    try:
        uniques.warmed.join()
        rect = GridRect(0, 0, span, span, size, size)
        result = StashReader(InventoryReader(LocalCatalog(CACHE)), uniques, tab=tab).read(frame, rect=rect)
    finally:
        uniques.close()
    assert result.footprints == [Footprint(size - 3, size - 3, 2, 2)]
    item, = result.items
    assert (item.item_id, item.quantity) == ("unique:Goldrim", 1)


def test_quad_locates_native_grid_below_header():
    frame = np.full((1440, 2560, 3), 9, np.uint8)
    frame[165:169, :862] = 66
    frame[214:1056, 21:863] = 69
    frame[215:1055, 22:862] = blank_tab(24, 840)
    success, jpeg = cv2.imencode(".jpg", frame)
    assert success
    found = locate_stash(cv2.imdecode(jpeg, cv2.IMREAD_COLOR), tab="quad")
    assert abs(found.left - 22) <= 2
    assert abs(found.top - 215) <= 2
    assert abs(found.width - 840) <= 3
    assert abs(found.height - 840) <= 3


@pytest.mark.parametrize(("second_name", "second_count"), [("Exalted Orb", 10), ("Divine Orb", 7)])
def test_unconfirmed_stash_identity_or_quantity_stays_pending(second_name, second_count, monkeypatch):
    from types import SimpleNamespace

    from truediv.cell_tint import TintDivider
    from truediv.money_reader import Art, MoneyHit

    art, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = art[:52, :52]
    coins = InventoryReader(LocalCatalog(CACHE))
    monkeypatch.setattr(coins, "read_quantity", lambda cell, **kwargs: second_count)
    hit = MoneyHit(Art(second_name, True, "Currency", Path("coin.png")), 0.95, 0.2)
    evidence = SimpleNamespace(
        grid_shape=(12, 12), divider=TintDivider.load(), twins=None, liquids=None,
        money=SimpleNamespace(is_money_hit=lambda hit: True, variants=None, twins=None, arts=[]),
        _money_many=lambda *_: [hit],
        art=SimpleNamespace(shortlists=lambda *_: []), _decide=lambda *_: [],
    )
    item, = StashReader(coins, evidence).read(frame).items
    assert item.item_id is item.quantity is item.value_divine_total is None
    if second_name == "Divine Orb":
        assert item.pending_item_id == "divine"
    else:
        assert item.pending_item_id is None


def test_open_stash_outlines_leave_neighboring_pieces_for_review():
    from truediv.segmenter import Footprint
    from truediv.stash_reader import _open_outlines

    left, right = Footprint(1, 2, 2, 2), Footprint(3, 2, 1, 2)
    pieces = [left, right]
    assert _open_outlines(pieces, {("v", 2, 2): 2.0}) == {left, right}
    assert _open_outlines(pieces, {("v", 2, 2): -2.0}) == set()


@pytest.mark.parametrize("source", ["catalog", "extended"])
@pytest.mark.parametrize(("native_name", "native_count", "shared_art"), [
    ("Divine Orb", 1, False), ("Exalted Orb", 20, False), ("Divine Orb", 20, True),
])
def test_small_quad_keeps_unverified_identity_or_count_pending(source, native_name, native_count, shared_art, monkeypatch):
    from types import SimpleNamespace

    from truediv.cell_tint import TintDivider
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.footprint import Footprint, Piece
    from truediv.money_reader import Art, MoneyHit

    original, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(24, 840)
    frame[:35, :35] = cv2.resize(original[:52, :52], (35, 35), interpolation=cv2.INTER_AREA)
    coins = InventoryReader(LocalCatalog(CACHE))
    detected = DetectedItem(0, 0, "divine", "Divine Orb", native_count, 0.95, 1.0, native_count, 0.0)
    monkeypatch.setattr(coins, "read", lambda *_: SnapshotResult(items=[detected] if source == "catalog" else []))
    native = SimpleNamespace(name=native_name, id="divine")
    monkeypatch.setattr(coins, "_match_ranked", lambda *args, **kwargs: (native, 0.98, []))
    monkeypatch.setattr(coins, "read_quantity", lambda *args, **kwargs: native_count)
    monkeypatch.setattr(coins, "_read_stack", lambda *args, **kwargs: (native_count, False, 0.0))
    divine = Art("Divine Orb", True, "Currency", Path("divine.png"), "divine")
    hit = MoneyHit(divine, 0.95, 0.2)
    evidence = SimpleNamespace(
        grid_shape=(24, 24), divider=TintDivider.load(), twins=None, liquids=None,
        money=SimpleNamespace(is_money_hit=lambda hit: True, twins=None, arts=[],
                              variants=SimpleNamespace(family={"Divine Orb"} if shared_art else set())),
        currency_value=lambda key: 1.0,
        _money_many=lambda _grid, footprints: [hit] * len(footprints),
        art=SimpleNamespace(shortlists=lambda *_: [], best=lambda *_: []),
        _decide=lambda *_: [(Piece(Footprint(0, 0, 1, 1), (), -1), False, hit)],
    )
    rect = GridRect(0, 0, 840, 840, 24, 24)
    result = StashReader(coins, evidence, tab="quad").read(frame, rect=rect)
    item = next(item for item in result.items if (item.row, item.col) == (0, 0))
    assert item.item_id is item.quantity is item.value_divine_total is None
    if native_name == "Divine Orb" and not shared_art:
        assert (item.pending_item_id, item.name) == ("divine", "Divine Orb")
    else:
        assert item.pending_item_id is item.name is None
        assert item.suggested_name == "Divine Orb"


def test_default_stash_does_not_confirm_faint_counter_as_one():
    single, _ = grid(83, {(0, 0): ("divine", 1)})
    stacked, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = cv2.addWeighted(single[:52, :52], 0.7, stacked[:52, :52], 0.3, 0)
    coins = InventoryReader(LocalCatalog(CACHE))
    result = StashReader(coins).read(frame, rect=GridRect(0, 0, 630, 630, 12, 12))
    item, = result.items
    assert (item.name, item.pending_item_id) == ("Divine Orb", "divine")
    assert item.item_id is item.quantity is item.value_divine_total is None


@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize(("names", "category", "mark", "intensity", "expected"), [
    (("Thaumaturgic Flux (Level 12)", "Thaumaturgic Flux (Level 15)"), "Currency", "XV", 28, None),
    (("Thaumaturgic Flux (Level 12)", "Thaumaturgic Flux (Level 15)"), "Currency", "XV", 255, "second"),
    (("Waystone (Tier 12)", "Waystone (Tier 15)"), "Waystone", "XV", 28, None),
    (("Regal Orb", "Greater Regal Orb"), "Currency", "II", 28, None),
    (("Regal Orb", "Greater Regal Orb"), "Currency", "II", 255, "second"),
    (("Djinn Barya", "Test of Strength Barya"), "Currency", "", 0, None),
    (("Twilight Reliquary Key", "Arbiter's Reliquary Key"), "VaultKey", "", 0, None),
])
def test_stash_requires_evidence_for_identity_fields(names, category, mark, intensity, expected, extended, tmp_path):
    from types import SimpleNamespace

    from test_catalog_confusions import write_level
    from test_vision import FakeCatalog

    from truediv.cell_tint import TintDivider
    from truediv.contracts import CatalogItem
    from truediv.footprint import Footprint, Piece
    from truediv.image_file import read_image
    from truediv.money_reader import Art, MoneyHit, MoneyReader

    original = LocalCatalog(CACHE).get("divine")
    second_icon = original.icon_path
    if category == "VaultKey":
        # The two pieces differ only in a tiny corner emblem. The rendered cell has indistinguishable art.
        alternate = read_image(original.icon_path, cv2.IMREAD_UNCHANGED)
        alternate[-3:-1, -3:-1] = (220, 25, 50, 255)
        second_icon = tmp_path / "other.png"
        second_icon.write_bytes(cv2.imencode(".png", alternate)[1].tobytes())
    first = CatalogItem("first", names[0], category, original.icon_path, 1.0, 100.0)
    second = CatalogItem("second", names[1], category, second_icon, 2.0, 200.0)
    uniques = None
    coins = InventoryReader(FakeCatalog([] if extended else [first, second]))
    if extended:
        arts = [Art(item.name, True, item.category, item.icon_path, item.id) for item in (first, second)]
        money = MoneyReader(arts)
        hit = MoneyHit(arts[1 if expected else 0], 0.95, 0.2)
        piece = Piece(Footprint(0, 0, 1, 1), (), -1)
        uniques = SimpleNamespace(grid_shape=(12, 12), divider=TintDivider.load(), money=money,
                                  _money_many=lambda *_: [], art=SimpleNamespace(shortlists=lambda *_: [],
                                                                               best=lambda *_: []),
                                  _decide=lambda *_: [(piece, False, hit)], currency_value=lambda *_: 1.0)
    stacked, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = stacked[:52, :52]
    write_level(frame[:52, :52], mark, intensity)
    rect = GridRect(0, 0, 630, 630, 12, 12)

    item, = StashReader(coins, uniques).read(frame, rect=rect).items

    assert item.item_id == expected
    if expected is None:
        assert item.pending_item_id is item.name is item.quantity is item.value_divine_total is None
        assert item.suggested_name in names


def test_stash_keeps_a_close_unique_variant_pending():
    from types import SimpleNamespace

    from test_vision import FakeCatalog

    from truediv.cell_tint import TintDivider
    from truediv.footprint import Footprint, Piece

    stacked, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = stacked[:52, :52]
    rect = GridRect(0, 0, 630, 630, 12, 12)
    coins = InventoryReader(FakeCatalog([]))
    piece = Piece(Footprint(0, 0, 1, 1), ("Wraeclast Besieged",), 0.86, 0.83)
    uniques = SimpleNamespace(grid_shape=(12, 12), divider=TintDivider.load(), money=None,
                              art=SimpleNamespace(shortlists=lambda *_: [], best=lambda *_: []),
                              _decide=lambda *_: [(piece, True, None)], prices=SimpleNamespace(value=lambda *_: 1.0))

    item, = StashReader(coins, uniques).read(frame, rect=rect).items

    assert item.item_id is item.quantity is item.value_divine_total is None
    assert item.suggested_name == piece.name


@pytest.mark.parametrize("catalog_read", [True, False])
def test_dimmed_stash_counter_rereads_pixels_after_wrong_cached_count(catalog_read, monkeypatch):
    from types import SimpleNamespace

    from test_dimmed import _dim

    from truediv.cell_tint import TintDivider
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.dimmed import is_dimmed
    from truediv.footprint import Footprint, Piece
    from truediv.money_reader import Art, MoneyHit
    from truediv.pixel_cache import pixel_key

    stacked, _ = grid(83, {(0, 0): ("divine", 10)})
    frame = blank_tab(12)
    frame[:52, :52] = _dim(stacked[:52, :52])
    cell = frame[:52, :52]
    assert is_dimmed(cell)
    coins = InventoryReader(LocalCatalog(CACHE))
    coins._cell_cache.put(pixel_key(cell, "pilha", False), 2)
    assert coins.read_quantity(cell, exalted=False) == 2
    wrong = DetectedItem(0, 0, "divine", "Divine Orb", 2, 0.95, 1.0, 2.0, None)
    monkeypatch.setattr(coins, "read", lambda *_: SnapshotResult(items=[wrong] if catalog_read else []))
    verified = []
    original = coins._read_stack

    def observe_ocr(view, *args, **kwargs):
        read = original(view, *args, **kwargs)
        if kwargs.get("counter_check") == "verified" and not np.array_equal(view, cell):
            verified.append(read)
        return read

    monkeypatch.setattr(coins, "_read_stack", observe_ocr)
    hit = MoneyHit(Art("Divine Orb", True, "Currency", Path("divine.png"), "divine"), 0.95, 0.2)
    evidence = SimpleNamespace(
        grid_shape=(12, 12), divider=TintDivider.load(), twins=None, liquids=None,
        money=SimpleNamespace(is_money_hit=lambda hit: True, variants=None, twins=None, arts=[]),
        currency_value=lambda key: 1.0,
        _money_many=lambda _grid, footprints: [hit] * len(footprints),
        art=SimpleNamespace(shortlists=lambda *_: [], best=lambda *_: []),
        _decide=lambda *_: [(Piece(Footprint(0, 0, 1, 1), (), -1), False, hit)],
    )
    result = StashReader(coins, evidence).read(frame, rect=GridRect(0, 0, 630, 630, 12, 12))
    item, = result.items
    assert (item.name, item.pending_item_id) == ("Divine Orb", "divine")
    assert item.item_id is item.quantity is item.value_divine_total is None
    assert any(count == 10 and confirmed for count, confirmed, _ in verified)
    assert coins.read_quantity(cell, exalted=False) == 2
