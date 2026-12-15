from datetime import UTC, datetime
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from truediv import unique_reader
from truediv.footprint import UNIQUE_MIN, Footprint, Piece
from truediv.payloads import Payloads
from truediv.runs import Stack, gained
from truediv.money_reader import MoneyPrices
from truediv.pixel_cache import PixelLRU
from truediv.unique_reader import UniqueReader


class _Prices:
    def value(self, piece):
        return {"Headhunter": 9.9, "Clear Skies": 0.4}.get(piece.name)


class _Art:
    def __init__(self, money_margin=0.5):
        self.value = money_margin

    def money_margin(self, grid, f):
        return self.value

    def fused(self, grid, f):
        return None  # without the ensemble

    def occluded(self, grid, f):
        return 0.0  # no text over it


class _FirmDivider:
    """Firm boundaries throughout the grid: no neighboring outline hypothesis arises."""

    def predict(self, grid):
        edges = {("v", r, c): 10.0 for r in range(5) for c in range(11)}
        edges.update({("h", r, c): 10.0 for r in range(4) for c in range(12)})
        return np.ones((5, 12), bool), edges


def _reader(monkeypatch, pieces, calls=None, money=None, money_margin=0.5):
    reader = object.__new__(UniqueReader)  # without loading the ONNX model
    reader._money_jobs = []
    reader.embedder = None
    reader.divider = _FirmDivider()
    reader.art = _Art(money_margin)
    reader.prices = _Prices()
    reader.money = money
    reader.currency_value = lambda key: {"divine": 1.0}.get(key, 0.0)
    reader._money_arts = {}
    reader.money_prices = MoneyPrices({})
    reader._money_cache = PixelLRU(64)

    def fake_segment(grid, art, divider, skip):
        if calls is not None:
            calls.append(skip)
        return pieces

    monkeypatch.setattr(unique_reader, "segment", fake_segment)
    return reader


def test_only_confirmed_uniques_become_inventory_entries(monkeypatch):
    sure, doubt = UNIQUE_MIN + 0.1, UNIQUE_MIN - 0.05
    pieces = [
        Piece(Footprint(0, 0, 2, 1), ("Headhunter",), sure),  # confirmed
        Piece(Footprint(2, 0, 1, 1), ("Clear Skies",), sure),  # confirmed
        Piece(Footprint(3, 0, 1, 1), ("Clear Skies",), sure),  # another identical item: add it
        Piece(Footprint(4, 0, 2, 2), ("Powertread",), doubt),  # ambiguous: exclude it
        Piece(Footprint(6, 0, 2, 2), ("Sem Cotação",), sure),  # unpriced: enters with value 0
    ]
    calls = []
    found = _reader(monkeypatch, pieces, calls).read(np.zeros((262, 630, 3), np.uint8), frozenset({(4, 11)}))
    assert found == {"unique:Headhunter": Stack(1, 9.9), "unique:Clear Skies": Stack(2, 0.4),
                     "unique:Sem Cotação": Stack(1, 0.0)}
    assert calls == [frozenset({(4, 11)})]  # currency cells reach the segmenter marked "skip"


@pytest.mark.parametrize("artwork", ["base", "ambiguous-base", "shared-art", "distinct-unique"])
def test_catalog_weapon_requires_a_clear_lead_over_base_art(tmp_path, monkeypatch, artwork):
    from test_unique_match import _grid_with
    from truediv.base_catalog import BaseCatalog
    from truediv.contracts import SnapshotResult
    from truediv.footprint import identify
    from truediv.image_file import read_image
    from truediv.read_quality import assess
    from truediv.unique_catalog import UniqueCatalog

    cache = Path(__file__).resolve().parents[1] / "seed" / "data" / "cache"
    uniques = UniqueCatalog("https://example.com", cache)
    bases = BaseCatalog(cache)
    base = next(item for item in bases.items.values() if item.name == "Scimitar")
    distinct = artwork == "distinct-unique"
    name = "Brain Rattler" if distinct else "The Dancing Dervish"
    names = {name} if distinct else {name, "Bluetongue", "Redbeak"}
    candidates = {item.name: item for item in uniques.items.values() if item.name in names}
    unique = candidates[name]
    shape = (unique.width, unique.height)
    f = Footprint(4, 1, *shape)
    icons = [uniques.icon_path(item).relative_to(cache).as_posix() for item in candidates.values()]
    head = SimpleNamespace(icons=icons, sizes=np.array([shape] * len(icons)),
                           kinds=["unique"] * len(icons), names=[[name] for name in candidates],
                           similarities=lambda crops: np.ones((len(crops), len(icons))))
    for filename in (unique_reader.HEAD_FILE, "mobilenetv2-features.onnx"):
        (tmp_path / filename).touch()
    monkeypatch.setattr(unique_reader.UniqueHead, "load", lambda _path: head)
    monkeypatch.setattr(unique_reader, "Embedder", lambda *args, **kwargs:
                        SimpleNamespace(embed=lambda crops: np.ones((len(crops), 1))))
    monkeypatch.setattr(UniqueReader, "_watch_catalog", lambda self: None)
    monkeypatch.setattr(UniqueReader, "_neighbor_hypotheses", lambda *args: None)
    reader = UniqueReader(tmp_path, uniques, cache)
    reader.prices = SimpleNamespace(value=lambda piece: 0.5)
    # The catalog's Dervish and Scimitar both use the Scimitar base artwork, at different source sizes.
    icon = uniques.icon_path(unique) if artwork in {"shared-art", "distinct-unique"} else bases.icon_path(base)
    grid = _grid_with(read_image(icon, -1), f, reader.art.matcher.cal)
    # Only the occupied rectangle has a tinted background in the inventory.
    x0, x1 = round(f.col * 630 / 12), round((f.col + f.width) * 630 / 12)
    y0, y1 = round(f.row * 262 / 5), round((f.row + f.height) * 262 / 5)
    occupied = grid[y0:y1, x0:x1].copy()
    grid[:] = 30
    grid[y0:y1, x0:x1] = occupied
    piece, = identify(grid, [f], reader.art)
    assert piece.name == name and piece.score >= UNIQUE_MIN
    if artwork == "ambiguous-base":
        piece = replace(piece, score=UNIQUE_MIN - 0.01)
    monkeypatch.setattr(unique_reader, "segment", lambda *args: [piece])
    try:
        found = reader.read(grid)
        expected = {f"unique:{name}": Stack(1, 0.5)} if distinct else {}
        assert found == expected
        assert assess(grid, SnapshotResult(), reader.last_other_pieces, values=reader.last_value_pieces).complete
    finally:
        reader.warmed.join()
        reader.prototypes.join()
        reader._pool.shutdown()


def test_a_unique_already_in_the_hideout_is_not_loot():
    base = {"divine": Stack(3, 1.0), "unique:Headhunter": Stack(1, 9.9)}
    back = {"divine": Stack(3, 1.0), "unique:Headhunter": Stack(1, 9.9), "unique:Clear Skies": Stack(1, 0.4)}
    assert gained(base, back) == {"unique:Clear Skies": Stack(1, 0.4)}


def test_missing_model_files_raise_so_the_engine_turns_the_feature_off(tmp_path):
    with pytest.raises(FileNotFoundError):
        UniqueReader(tmp_path, catalog=None)


def test_payload_rows_use_the_unique_name_category_and_icon():
    class _Catalog:
        def get(self, key):
            return None

    payloads = Payloads(_Catalog())
    payloads.describe = lambda key: ("Headhunter", "Únicos", "file:///hh.png") if key == "unique:Headhunter" else None
    row, = payloads.items({"unique:Headhunter": Stack(1, 9.9)})
    assert (row["name"], row["category"], row["icon"], row["total"]) == ("Headhunter", "Únicos", "file:///hh.png", 9.9)


class _Money:
    waystone_idx = {}

    def __init__(self, hits):
        self.hits, self.asked = hits, []

    def read(self, region):
        self.asked.append(region.shape)
        return self.hits.pop(0)

    def read_many(self, regions):
        return [self.read(r) for r in regions]

    def is_money_hit(self, hit):
        return hit is not None and hit.score > 0.6 and hit.score > hit.other


def test_cells_that_are_not_unique_go_to_the_money_reader(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    tablet = Art("Overgrown Tablet", True, "Tablet", tmp_path / "t.png")
    divine = Art("Divine Orb", True, "Currency", tmp_path / "d.png", "divine")
    ring = Art("Gold Ring", False, "Ring", tmp_path / "r.png")
    pieces = [
        Piece(Footprint(0, 0, 1, 1), ("Clear Skies",), UNIQUE_MIN + 0.1),  # unique: veto reads it, but the monetary match loses
        Piece(Footprint(1, 0, 1, 1), (), -1.0),  # tablet
        Piece(Footprint(2, 0, 1, 1), (), -1.0),  # app currency missed by the currency reader
        Piece(Footprint(3, 0, 1, 1), (), -1.0),  # ring: non-monetary artwork wins
        Piece(Footprint(4, 0, 2, 2), (), -1.0),  # larger than 1x1: never monetary
    ]
    money = _Money([MoneyHit(tablet, 0.3, 0.2), MoneyHit(tablet, 0.9, 0.3), MoneyHit(divine, 0.85, 0.4),
                    MoneyHit(tablet, 0.7, 0.8)])
    reader = _reader(monkeypatch, pieces, money=money)
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"unique:Clear Skies": Stack(1, 0.4), "tablet:Overgrown Tablet": Stack(1, 0.0),
                     "divine": Stack(1, 1.0)}
    assert len(money.asked) == 4  # the 2x2 is never read
    assert reader.describe("tablet:Overgrown Tablet")[:2] == ("Overgrown Tablet", "Tablets")
    assert reader.describe("divine") is None  # name comes from the currency catalog
    assert ring  # (non-monetary artwork only appears as "other" in the reader)


def test_identity_veto_keeps_a_suggestion_without_an_inventory_entry(monkeypatch, tmp_path):
    from truediv.contracts import SnapshotResult
    from truediv.money_reader import Art, MoneyHit, MoneyReader
    from truediv.unknown_cells import unknown_cells

    suggestion = Art("Kulemak's Invitation", True, "Fragments", tmp_path / "invitation.png", "exchange:invitation")
    hit = MoneyHit(suggestion, 0.9, 0.3, identity_pending=True)
    money = MoneyReader([])
    grid = np.full((262, 630, 3), 30, np.uint8)
    f = Footprint(0, 0, 1, 1)
    merged = Piece(Footprint(0, 0, 2, 1), ("Headhunter",), 0.99)
    reader = _reader(monkeypatch, [], money=money)
    decided = reader._decide(grid, [merged], {f: hit})
    assert not money.is_money_hit(hit)
    assert reader._inventory(decided) == {}
    assert not reader.last_recognized_cells and not reader.last_value_items
    (item,) = reader.last_pending_items
    assert (item.item_id, item.pending_item_id, item.quantity, item.value_divine_total) == (None, None, None, None)
    (cell,) = unknown_cells(grid, SnapshotResult(items=[item]))
    assert cell.pending_item_id is None and cell.name == suggestion.name


@pytest.mark.parametrize("fallback", ["twins", "liquids"])
def test_catalog_fallback_cannot_restore_a_guarded_identity(fallback, tmp_path):
    from types import SimpleNamespace

    from truediv.contracts import DetectedItem
    from truediv.money_reader import Art, MoneyHit
    from truediv.unique_money import MoneyCells

    suggestion = Art("Omen of Dextral Coronation", True, "Ritual", tmp_path / "omen.png")
    item = DetectedItem(0, 0, "annulment", "Omen of Sinistral Annulment", 7, 0.9, 1.0, 7.0, 700.0)
    reader = MoneyCells()
    reader._money_cache = PixelLRU(16)
    setattr(reader, fallback, SimpleNamespace(confirm_many=lambda *_: {(0, 0): MoneyHit(suggestion, 0.97, 0.75)}))
    hit = reader._replaced_reads(np.zeros((262, 630, 3), np.uint8), [item])[0, 0]
    assert hit.identity_pending and hit.art == suggestion


def test_equipment_looking_cells_still_reach_the_money_reader(monkeypatch, tmp_path):
    """Lineage gems: the head does not know the artwork and the margin is negative, but they are valuable."""
    from truediv.money_reader import Art, MoneyHit
    lineage = Art("Oisín's Oath", True, "Gems", tmp_path / "l.png", "exchange:oisins-oath")
    money = _Money([MoneyHit(lineage, 0.9, 0.3)])
    reader = _reader(monkeypatch, [Piece(Footprint(1, 0, 1, 1), (), -1.0)], money=money, money_margin=-0.4)
    assert list(reader.read(np.zeros((262, 630, 3), np.uint8))) == ["exchange:oisins-oath"] and len(money.asked) == 1


def test_money_veto_turns_a_1x1_candidate_into_money(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    rune = Art("Greater Robust Rune", True, "Runes", tmp_path / "r.png", "greater-robust-rune")
    pieces = [Piece(Footprint(0, 0, 1, 1), ("Some Ring",), UNIQUE_MIN + 0.08),  # monetary match beats unique: vetoed
              Piece(Footprint(1, 0, 1, 1), ("Clear Skies",), UNIQUE_MIN + 0.2)]  # unique beats monetary match: keep it
    money = _Money([MoneyHit(rune, UNIQUE_MIN + 0.2, 0.3), MoneyHit(rune, UNIQUE_MIN + 0.1, 0.3)])
    found = _reader(monkeypatch, pieces, money=money, money_margin=-1.0).read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"greater-robust-rune": Stack(1, 0.0), "unique:Clear Skies": Stack(1, 0.4)}


def test_money_outside_the_currency_catalog_gets_the_feed_price(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit, MoneyPrices
    siphoner = Art("Vaal Siphoner", True, "IncubatorStackable", tmp_path / "v.png")
    tablet = Art("Abyss Tablet", True, "Tablet", tmp_path / "t.png", "tablet:abyss-tablet-rare")
    pieces = [Piece(Footprint(0, 0, 1, 1), (), -1.0), Piece(Footprint(1, 0, 1, 1), (), -1.0)]
    reader = _reader(monkeypatch, pieces, money=_Money([MoneyHit(siphoner, 0.9, 0.2), MoneyHit(tablet, 0.9, 0.2)]))
    reader.currency_value = lambda key: None  # neither is in the app's currency catalog
    when = datetime.now(UTC).isoformat()
    reader.money_prices = MoneyPrices({"quotes": {
        "a": {"item_id": "exchange:vaal-siphoner", "value_divine": 0.0011, "fetched_at": when},
        "b": {"item_id": "tablet:abyss-tablet-rare", "value_divine": 0.75, "variant": "Rare", "fetched_at": when},
        "c": {"item_id": "tablet:abyss-tablet-normal", "value_divine": 0.41, "variant": "Normal", "fetched_at": when},
    }}, {"tablet:abyss-tablet-rare": "Abyss Tablet", "tablet:abyss-tablet-normal": "Abyss Tablet"})
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"money:Vaal Siphoner": Stack(1, 0.0011), "tablet:abyss-tablet-rare": Stack(1, 0.41)}
    assert reader.describe("tablet:abyss-tablet-rare")[:2] == ("Abyss Tablet", "Tablets")


def test_scan_reads_coins_only_on_1x1_pieces_and_skips_them_afterwards(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1), Footprint(2, 0, 2, 2)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    tested = []
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: tested.extend(found) or [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            self.calls = getattr(self, "calls", []) + [(list(found), embedder)]
            return [[] for _ in found]

        def money_margin(self, grid, f):
            return -1.0

        def scores(self, grid, footprints, also=()):  # neighboring hypotheses: no artwork confirms them
            return [-1.0] * len(footprints)

        def margin(self, f):
            return -1.0

    reader = object.__new__(UniqueReader)
    reader._money_jobs = []
    reader.divider, reader.art, reader.money = _Divider(), _ScanArt(), None
    reader._parallel_embedder = "paralela"
    reader._pool = ThreadPoolExecutor(max_workers=1)
    asked = []

    def read_coins(cells):
        asked.append(sorted(cells))
        return SnapshotResult([DetectedItem(0, 0, "divine", "Divine Orb", 3, 1.0, 1.0, 3.0, 0.0)], 0, 0, 3.0, 0.0, 1.0)

    result, extras = reader.scan(np.zeros((262, 630, 3), np.uint8), read_coins)
    assert asked == [[(0, 0), (0, 1)]]  # (row, column) of both 1x1 pieces
    # CNN on the parallel thread sees the large item; the main thread only sees the 1x1 not accepted as currency
    assert reader.art.calls == [([Footprint(2, 0, 2, 2)], "paralela"), ([Footprint(1, 0, 1, 1)], None)]
    assert tested == [Footprint(1, 0, 1, 1), Footprint(2, 0, 2, 2)]  # recognized currency is not tested
    assert result.total_divine == 3.0 and extras == {}


def test_gem_veto_needs_a_strong_gem_that_beats_the_unique(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    rune = Art("Some Rune", True, "Runes", tmp_path / "r.png", "rune")
    sure = UNIQUE_MIN + 0.12
    pieces = [Piece(Footprint(c, 0, 1, 1), (f"Ring {c}",), sure) for c in range(3)]
    hits = [MoneyHit(rune, 0.3, 0.3, gem=sure + 0.05),  # strong gem above the unique: vetoed
            MoneyHit(rune, 0.3, 0.3, gem=sure - 0.01),  # gem below the unique: keep unique
            MoneyHit(rune, 0.3, 0.3, gem=0.79)]  # gem below 0.80: keep unique
    if sure - 0.01 < 0.80:
        hits[1] = MoneyHit(rune, 0.3, 0.3, gem=0.79)
    found = _reader(monkeypatch, pieces, money=_Money(hits), money_margin=-1.0).read(np.zeros((262, 630, 3), np.uint8))
    assert sorted(found) == ["unique:Ring 1", "unique:Ring 2"]


def test_scan_works_on_the_reference_grid_and_coins_get_grid_positions(monkeypatch):
    """1440p: outline/CNN on the 630x262 grid. The currency reader receives (row, column) and reads the original capture
    (the engine passes it the grid at screen resolution)."""
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import SnapshotResult

    seen = {}
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: [Footprint(3, 1, 1, 1)])
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    monkeypatch.setattr(unique_reader, "identify", lambda grid, found, art, on_piece=None: seen.setdefault("identify", grid.shape) and [])

    class _Divider:
        def predict(self, grid):
            seen["predict"] = grid.shape
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            seen["cnn"] = grid.shape
            return []

        def scores(self, grid, footprints, also=()):
            return [-1.0] * len(footprints)

        def margin(self, f):
            return -1.0

    reader = object.__new__(UniqueReader)
    reader._money_jobs = []
    reader.divider, reader.art, reader.money, reader._parallel_embedder = _Divider(), _ScanArt(), None, None
    reader._pool = ThreadPoolExecutor(max_workers=1)
    grid_1440p = np.random.default_rng(0).integers(0, 255, (349, 840, 3), dtype=np.uint8)
    asked = []
    reader.scan(grid_1440p, lambda cells: asked.append(cells) or SnapshotResult([], 0, 0, 0.0, 0.0, 0.0))
    assert seen == {"predict": (262, 630, 3), "cnn": (262, 630, 3), "identify": (262, 630, 3)}
    assert asked == [[(1, 3)]]  # position on the 12x5 grid, the same at any resolution


def test_second_evidence_drops_a_unique_with_low_fused_score(monkeypatch):
    from truediv import unique_reader as ur
    weak = ur.STRONG_UNIQUE - 0.02  # NCC above the unique threshold, but without a lead
    pieces = [Piece(Footprint(0, 0, 2, 2), ("Keep",), weak), Piece(Footprint(2, 0, 2, 2), ("Drop",), weak)]
    reader = _reader(monkeypatch, pieces)
    reader.art.fused = lambda grid, f: 0.2 if f.col == 0 else ur.FUSED_MIN - 0.1
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert weak >= UNIQUE_MIN and list(found) == ["unique:Keep"]


def test_strong_art_survives_a_mildly_contrary_second_evidence(monkeypatch):
    """High NCC (Morior Invictus 0.75, Everlasting Gaze 0.91 in real screenshots) with second evidence just below the
    threshold: keep the unique. Only strongly contradictory second evidence rejects strong artwork."""
    from truediv import unique_reader as ur
    strong = ur.STRONG_UNIQUE + 0.02
    pieces = [Piece(Footprint(0, 0, 2, 3), ("Morior Invictus",), strong), Piece(Footprint(2, 0, 1, 4), ("The Ordained",), strong)]
    reader = _reader(monkeypatch, pieces)
    reader.art.fused = lambda grid, f: ur.FUSED_MIN - 0.1 if f.col == 0 else ur.FUSED_FLOOR - 0.1
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert list(found) == ["unique:Morior Invictus"]


def test_money_only_items_get_the_stack_read_at_the_original_resolution(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    splinter = Art("Some Splinter", True, "Breach", tmp_path / "s.png")
    pieces = [Piece(Footprint(4, 2, 1, 1), (), -1.0), Piece(Footprint(5, 2, 1, 1), (), -1.0)]
    reader = _reader(monkeypatch, pieces, money=_Money([MoneyHit(splinter, 0.9, 0.2), MoneyHit(splinter, 0.9, 0.2)]))
    asked = []
    found = reader.read(np.zeros((262, 630, 3), np.uint8), read_quantity=lambda r, c: asked.append((r, c)) or 2)
    assert asked == [(2, 4), (2, 5)]  # (row, column) of each cell
    assert found == {"money:Some Splinter": Stack(4, 0.0)}  # 2 + 2


@pytest.mark.parametrize("offer_fallback", [False, True])
def test_gem_beating_a_coin_read_moves_the_cell_out_of_the_coins(monkeypatch, tmp_path, offer_fallback):
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.money_reader import Art, MoneyHit

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    tested = []
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: tested.extend(found) or [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            return [[] for _ in found]

    class _GemMoney(_Money):
        def gem_beats_many(self, regions, names):  # batched, as in MoneyReader
            return [name == "Some Rune" for name in names]  # the "rune" at (0,0) is a support gem

    reader = object.__new__(UniqueReader)
    reader._money_jobs = []
    reader.divider, reader.art, reader._parallel_embedder = _Divider(), _ScanArt(), None
    reader.money = _GemMoney([])
    replacement = MoneyHit(Art("Some Other Rune", True, "Runes", tmp_path / "rune.png"), 0.95, 0.60)
    reader.money.read_many = lambda regions: [replacement if offer_fallback else None] * len(regions)
    reader._money_cache = PixelLRU(64)
    reader._money_arts, reader.money_prices = {}, MoneyPrices({})
    reader._pool = ThreadPoolExecutor(max_workers=2)
    coins = [DetectedItem(0, 0, "some-rune", "Some Rune", 1, 1.0, 0.5, 0.5, 50.0),
             DetectedItem(0, 1, "divine", "Divine Orb", 2, 1.0, 1.0, 2.0, 200.0)]
    result, extras = reader.scan(np.zeros((262, 630, 3), np.uint8),
                            lambda cells: SnapshotResult(coins, 0, 0, 2.5, 250.0, 1.0))
    assert [(i.row, i.col, i.item_id) for i in result.items] == [(0, 0, None), (0, 1, "divine")]
    assert result.total_divine == 2.0 and result.unrecognized_cells == 1
    assert extras == {}
    assert tested == [Footprint(0, 0, 1, 1)]  # vetoed cell goes through 1x1 checks


def test_outside_twin_confirmed_by_the_money_reader_replaces_the_coin_read(monkeypatch, tmp_path):
    """Omen of Corruption (out of catalog) read by the catalog as Omen of Dextral Annulment. The cell leaves the currency
    results and uses MoneyReader's read (money_twins), with the stack read in that cell."""
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.money_reader import Art, MoneyHit

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            return [[] for _ in found]

    corruption = Art("Omen of Corruption", True, "Ritual", tmp_path / "c.png", "exchange:omen-of-corruption")

    class _Twins:
        def confirm_many(self, grid, items, cache=None):
            return {(i.row, i.col): MoneyHit(corruption, 0.90, 0.64) for i in items if i.name == "Omen of Dextral Annulment"}

    class _NoGem(_Money):
        def gem_beats_many(self, regions, names):
            return [False] * len(names)

    reader = object.__new__(UniqueReader)
    reader._money_jobs = []
    reader.divider, reader.art, reader._parallel_embedder = _Divider(), _ScanArt(), None
    reader.money, reader.twins = _NoGem([]), _Twins()
    reader.money.read_many = lambda regions: [None] * len(regions)
    reader._money_cache = PixelLRU(64)
    reader._money_arts, reader.money_prices = {}, unique_reader.MoneyPrices({})
    reader.currency_value = lambda key: None
    reader._pool = ThreadPoolExecutor(max_workers=2)
    coins = [DetectedItem(0, 0, "omen-of-dextral-annulment", "Omen of Dextral Annulment", 10, 1.0, 0.5, 5.0, 500.0),
             DetectedItem(0, 1, "divine", "Divine Orb", 2, 1.0, 1.0, 2.0, 200.0)]
    result, extras = reader.scan(np.zeros((262, 630, 3), np.uint8),
                                 lambda cells: SnapshotResult(coins, 0, 0, 7.0, 700.0, 1.0),
                                 read_quantity=lambda r, c: 10)
    assert [(i.row, i.col, i.item_id) for i in result.items] == [(0, 0, None), (0, 1, "divine")]
    assert result.total_divine == 2.0  # the catalog twin's value was removed
    assert list(extras) == ["exchange:omen-of-corruption"] and extras["exchange:omen-of-corruption"].quantity == 10
    assert reader.last_recognized_cells == frozenset({(0, 0)})


def test_read_records_all_cells_covered_by_uniques_and_money_hits(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit

    waystone = Art("Waystone (Tier 14)", True, "Waystone", tmp_path / "w.png")
    pieces = [
        Piece(Footprint(0, 0, 2, 2), ("Headhunter",), UNIQUE_MIN + 0.1),  # 4 cells
        Piece(Footprint(2, 0, 1, 1), (), -1.0),  # extra monetary item (waystone)
        Piece(Footprint(3, 0, 1, 1), (), -1.0),  # genuinely unknown
    ]
    money = _Money([MoneyHit(waystone, 0.9, 0.2), MoneyHit(waystone, 0.3, 0.7)])
    reader = _reader(monkeypatch, pieces, money=money)
    reader.read(np.zeros((262, 630, 3), np.uint8))
    assert reader.last_recognized_cells == frozenset({(0, 0), (0, 1), (1, 0), (1, 1), (0, 2)})


def test_warm_up_prepares_the_template_of_every_unique_art():
    class _Matcher:
        def __init__(self):
            self.prepared = []

        def _template(self, k):
            self.prepared.append(k)

    class _WarmArt:
        head = type("H", (), {"kinds": np.array(["unique", "base", "unique", "monetary"])})()
        matcher = _Matcher()

    reader = object.__new__(UniqueReader)
    reader.art = _WarmArt()
    reader._warm_templates()
    assert reader.art.matcher.prepared == [0, 2]  # unique artwork only, each one once


def test_tooltip_leftover_cell_is_not_read_as_an_item():
    """In the measurement sample, artwork separated Grip of Winter from the tooltip strip, and the leftover cell (black
    panel with gold price icon) was read as Idol of Maxarius. With text coverage and no occupied-cell background, it is no item."""
    from types import SimpleNamespace

    import numpy as np

    from truediv.unique_reader import UniqueReader

    grid = np.zeros((262, 630, 3), np.uint8)  # tooltip panel: black
    grid[52:105, 0:52] = (60, 20, 8)  # cell (1,0) with the occupied cell's navy-blue background
    covered = SimpleNamespace(art=SimpleNamespace(occluded=lambda g, f: 0.2))
    clear = SimpleNamespace(art=SimpleNamespace(occluded=lambda g, f: 0.0))
    assert UniqueReader._overlay_leftover(covered, grid, (0, 3)) is True  # text over it and no background: leftover
    assert UniqueReader._overlay_leftover(covered, grid, (1, 0)) is False  # occupied-cell background is visible
    assert UniqueReader._overlay_leftover(clear, grid, (0, 3)) is False  # no text over it: works as before


def test_unique_without_a_trustworthy_name_enters_unnamed_and_without_value(monkeypatch):
    """User decision (2026-11-27): a unique the reader cannot name appears as "único não identificado" with no value,
    including the outline and suggestions (contracts.UnidentifiedUnique). The player determines the name."""
    from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, UNIDENTIFIED_UNIQUE_NAME, UnidentifiedUnique

    sure = UNIQUE_MIN + 0.1
    pieces = [
        Piece(Footprint(0, 0, 2, 1), ("Headhunter",), sure),
        Piece(Footprint(8, 4, 1, 1), ("Clear Skies",), 0.76, rival=0.74, suggestions=("Clear Skies", "Headhunter")),
    ]
    reader = _reader(monkeypatch, pieces, [])
    found = reader.read(np.zeros((262, 630, 3), np.uint8), frozenset())
    assert found == {"unique:Headhunter": Stack(1, 9.9), UNIDENTIFIED_UNIQUE_KEY: Stack(1, 0.0)}
    assert reader.last_unidentified == (UnidentifiedUnique(4, 8, 1, 1, ("Clear Skies", "Headhunter"), 0.76),)
    assert reader.last_unidentified[0].value_divine is None and reader.last_unidentified[0].kind == UNIDENTIFIED_UNIQUE_KEY
    assert (Footprint(8, 4, 1, 1), UNIDENTIFIED_UNIQUE_KEY, 1) in reader.last_value_items  # outline on the return screen
    assert reader.describe(UNIDENTIFIED_UNIQUE_KEY) == (UNIDENTIFIED_UNIQUE_NAME, "Uniques", None)
