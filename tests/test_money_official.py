import json

import cv2
import numpy as np
import pytest

from truediv import money_catalog, money_variants
from truediv.money_catalog import OfficialMoneyCatalog, parse_static
from truediv.money_reader import Art, money_arts
from truediv.money_variants import TwinTieBreaker, VariantResolver, base_name, numeral_of

STATIC = {"result": [
    {"id": "Currency", "entries": [
        {"id": "regal", "text": "Regal Orb", "image": "/gen/image/AAA/1111/Regal.png"},
        {"id": "greater-regal-orb", "text": "Greater Regal Orb", "image": "/gen/image/AAA/1111/Regal.png"},
        {"id": "sep", "text": "Sem ícone"},
        {"id": "x", "text": "[DNT] Interno", "image": "/gen/image/BBB/2222/X.png"}]},
    {"id": "Waystones", "entries": [
        {"id": "waystone-15", "text": "Waystone (Tier 15)", "image": "/gen/image/CCC/3333/Map15.png"}]},
]}


def _png(path, seed, size=47):
    rng = np.random.default_rng(seed)
    img = np.dstack([rng.integers(0, 255, (size, size, 3), dtype=np.uint8), np.full((size, size), 255, np.uint8)])
    cv2.imwrite(str(path), img)
    return path


def test_static_parsing_skips_separators_and_internal_names():
    rows = parse_static(STATIC)
    assert [(g, i, n) for g, i, n, _ in rows] == [
        ("Currency", "regal", "Regal Orb"), ("Currency", "greater-regal-orb", "Greater Regal Orb"),
        ("Waystones", "waystone-15", "Waystone (Tier 15)")]


def test_sync_downloads_once_and_arts_use_poe_ninja_ids(tmp_path, monkeypatch):
    calls = []
    png = (tmp_path / "icon.png")
    _png(png, 1)
    monkeypatch.setattr(money_catalog, "get_json", lambda url, n, etag=None: (STATIC, '"e1"'))

    def fake_bytes(url, n, accept="*/*"):
        calls.append(url)
        return png.read_bytes(), None

    monkeypatch.setattr(money_catalog, "get_bytes", fake_bytes)
    catalog = OfficialMoneyCatalog(tmp_path)
    assert catalog.sync() == 2  # 2 distinct icons (Regal and Greater Regal share a file)
    arts = OfficialMoneyCatalog(tmp_path).arts()  # reread from disk cache without networking
    assert {(a.name, a.kind, a.item_id) for a in arts} == {
        ("Regal Orb", "Currency", "exchange:regal"), ("Greater Regal Orb", "Currency", "exchange:greater-regal-orb"),
        ("Waystone (Tier 15)", "Waystone", "exchange:waystone-15")}
    assert catalog.sync() == 0 and len(calls) == 2  # does not download cached icons again
    assert json.loads(catalog.path.read_text(encoding="utf-8"))["etag"] == '"e1"'


def test_official_icon_wins_and_shadows_same_name_gem(tmp_path):
    import shutil

    class Item:
        def __init__(self, name, item_id, path):
            self.name, self.id, self.category, self.icon_path = name, item_id, "Currency", path

    official_icon, gem_icon, new_art = (_png(tmp_path / f"{n}.png", i) for i, n in enumerate(("o", "g", "n")))
    app_icon = shutil.copy(official_icon, tmp_path / "a.png")  # the same artwork from a different source
    official = [Art("Regal Orb", True, "Currency", official_icon, "exchange:regal"),
                Art("Einhar's Beastrite", True, "LineageSupportGems", official_icon, "exchange:einhars-beastrite"),
                Art("Zarokh's Reliquary Key: Blackflame", True, "Fragments", official_icon, "exchange:zk"),
                Art("Waystone (Tier 15)", True, "Waystone", gem_icon, "exchange:waystone-15")]
    extra = [Art("Einhar's Beastrite", False, "Gem", gem_icon), Art("Zarokh's Reliquary Key", True, "VaultKey", gem_icon),
             Art("[DNT] Interno", True, "Currency", gem_icon), Art("Waystone (Tier 15)", True, "Waystone", new_art)]
    arts = money_arts([Item("Regal Orb", "regal", app_icon)], extra=extra, official=official)
    regal = [a for a in arts if a.name == "Regal Orb"]
    assert len(regal) == 1 and regal[0].path == official_icon and regal[0].item_id == "regal"
    assert not any(a.name == "Einhar's Beastrite" and not a.money for a in arts)  # Lineage never becomes a veto gem
    assert not any(a.name == "Zarokh's Reliquary Key" for a in arts) and not any(a.name.startswith("[DNT") for a in arts)
    # waystone with new artwork: second artwork of the SAME item (competes with the old one)
    assert {a.path for a in arts if a.name == "Waystone (Tier 15)"} == {gem_icon, new_art}


def test_numeral_and_base_name():
    assert numeral_of("Uncut Skill Gem (Level 18)") == 18 and numeral_of("Perfect Regal Orb") == 3
    assert numeral_of("Greater Regal Orb") == 2 and numeral_of("Regal Orb") is None
    assert base_name("Perfect Regal Orb") == base_name("Regal Orb") == "Regal Orb"
    assert base_name("Uncut Skill Gem (Level 7)") == "Uncut Skill Gem"


def test_variant_resolver_only_joins_same_art(tmp_path, monkeypatch):
    shared, other = _png(tmp_path / "s.png", 1), _png(tmp_path / "r.png", 2)
    resolver = VariantResolver([("Regal Orb", shared), ("Greater Regal Orb", shared), ("Perfect Regal Orb", shared),
                                ("Rune of Nobility", other), ("Greater Rune of Nobility", shared.parent / "missing.png")])
    cell = np.zeros((52, 52, 3), np.uint8)
    monkeypatch.setattr(money_variants, "read_level", lambda c: 3)
    assert resolver.resolve("Regal Orb", cell) == "Perfect Regal Orb"
    assert resolver.resolve("Rune of Nobility", cell) == "Rune of Nobility"  # distinct artwork: the numeral does not decide
    monkeypatch.setattr(money_variants, "read_level", lambda c: None)
    # without a legible numeral, never move up: keep the lowest member (NCC picked arbitrarily among identical artwork)
    assert resolver.resolve("Perfect Regal Orb", cell) == "Regal Orb"
    assert resolver.resolve("Regal Orb", cell) == "Regal Orb"


def test_unreadable_uncut_level_falls_to_the_lowest_level(tmp_path, monkeypatch):
    art = _png(tmp_path / "u.png", 3)
    resolver = VariantResolver([(f"Uncut Spirit Gem (Level {n})", art) for n in (4, 14, 20)])
    cell = np.zeros((52, 52, 3), np.uint8)
    monkeypatch.setattr(money_variants, "read_level", lambda c: None)
    assert resolver.resolve("Uncut Spirit Gem (Level 20)", cell) == "Uncut Spirit Gem (Level 4)"
    monkeypatch.setattr(money_variants, "read_level", lambda c: 14)
    assert resolver.resolve("Uncut Spirit Gem (Level 20)", cell) == "Uncut Spirit Gem (Level 14)"


def test_unreadable_uncut_level_takes_the_cheapest_level_when_prices_are_known(tmp_path, monkeypatch):
    # Uncut Skill level 1 was quoted at 0.78 div and the cheapest at 0.0016: without a numeral, lowest level overestimated
    art, shared = _png(tmp_path / "u.png", 3), _png(tmp_path / "s.png", 1)
    resolver = VariantResolver([(f"Uncut Skill Gem (Level {n})", art) for n in (1, 7, 14)]
                               + [("Regal Orb", shared), ("Perfect Regal Orb", shared)])
    resolver.price = {"Uncut Skill Gem (Level 1)": 0.78, "Uncut Skill Gem (Level 7)": 0.0016,
                      "Uncut Skill Gem (Level 14)": 0.05, "Regal Orb": 0.0006, "Perfect Regal Orb": 0.078}.get
    cell = np.zeros((52, 52, 3), np.uint8)
    monkeypatch.setattr(money_variants, "read_level", lambda c: None)
    assert resolver.resolve("Uncut Skill Gem (Level 14)", cell) == "Uncut Skill Gem (Level 7)"
    assert resolver.resolve("Perfect Regal Orb", cell) == "Regal Orb"  # Greater/Perfect: no numeral means the base
    monkeypatch.setattr(money_variants, "read_level", lambda c: 20)  # level the family does not have
    assert resolver.resolve("Uncut Skill Gem (Level 14)", cell) == "Uncut Skill Gem (Level 7)"
    monkeypatch.setattr(money_variants, "read_level", lambda c: 14)
    assert resolver.resolve("Uncut Skill Gem (Level 1)", cell) == "Uncut Skill Gem (Level 14)"
    resolver.price = lambda name: 0.0  # unpriced (measurements): tie, take the lowest level
    monkeypatch.setattr(money_variants, "read_level", lambda c: None)
    assert resolver.resolve("Uncut Skill Gem (Level 14)", cell) == "Uncut Skill Gem (Level 1)"


def test_twins_with_identical_art_keep_the_original(tmp_path):
    shared = _png(tmp_path / "s.png", 7)
    a, b = Art("Djinn Barya", True, "Sanctum", shared), Art("Test of Strength Barya", True, "Sanctum", shared)
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(shared)), (51, 51)), 2, 2, 2, 2, cv2.BORDER_REPLICATE)
    assert TwinTieBreaker([a, b]).resolve(a, region, 51) is a


def test_twins_compare_by_name_with_the_best_art_of_each(tmp_path):
    # each key has 2 artworks (official and alternate); the cell is alternate "B"
    yy, xx = np.mgrid[0:47, 0:47]
    base = np.dstack([xx * 5, yy * 5, (xx + yy) * 2]).clip(0, 255).astype(np.uint8)  # structured artwork

    def icon(path, emblem):
        img = base.copy()
        img[41:, 41:] = emblem  # only the small corner emblem changes between keys
        cv2.imwrite(str(path), np.dstack([img, np.full((47, 47), 255, np.uint8)]))
        return path

    a1, a2 = icon(tmp_path / "a1.png", 60), icon(tmp_path / "a2.png", 75)
    b1, b2 = icon(tmp_path / "b1.png", 185), icon(tmp_path / "b2.png", 200)
    arts = [Art("Key A", True, "Fragments", a1), Art("Key B", True, "Fragments", b1),
            Art("Key A", True, "Fragments", a2), Art("Key B", True, "Fragments", b2)]
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(b2)), (51, 51)), 2, 2, 2, 2, cv2.BORDER_REPLICATE)
    tb = TwinTieBreaker(arts)
    assert tb.resolve(arts[0], region, 51).name == "Key B"
    assert tb.resolve(arts[1], region, 51).name == "Key B"


def test_gem_veto_rejects_a_catalog_read_only_when_a_gem_matches_clearly_better(tmp_path):
    from truediv.money_reader import MoneyReader

    rune, gem = _png(tmp_path / "rune.png", 11), _png(tmp_path / "gem.png", 12)
    reader = MoneyReader([Art("Warding Rune", True, "Runes", rune), Art("Spell Cascade", False, "Gem", gem)], refine=False)

    def region(path):
        return cv2.copyMakeBorder(cv2.resize(cv2.imread(str(path)), (reader.size, reader.size)), 2, 2, 2, 2,
                                  cv2.BORDER_REPLICATE)

    assert reader.gem_beats(region(gem), "Warding Rune")  # the cell is the gem: reject the "rune" read
    assert not reader.gem_beats(region(rune), "Warding Rune")  # the cell is the rune: keep it
    assert not reader.gem_beats(region(gem), "Nome fora do catálogo")


def test_waystone_art_without_numeral_leaves_the_tier_pending(tmp_path, monkeypatch):
    from truediv import money_reader
    from truediv.money_reader import MoneyReader

    icon = _png(tmp_path / "w.png", 21)
    reader = MoneyReader([Art(f"Waystone (Tier {tier})", True, "Waystone", icon) for tier in (2, 3)])
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(icon)), (reader.size, reader.size)),
                                2, 2, 2, 2, cv2.BORDER_REPLICATE)
    monkeypatch.setattr(money_reader, "read_level", lambda cell, **_: None)
    hit = reader.read(region)
    assert reader.is_money_hit(hit)
    assert hit.art.name == "Waystone, nível a confirmar"
    assert hit.art.item_id is None
    monkeypatch.setattr(money_reader, "read_level", lambda cell, **_: 2)
    assert reader.read(region).art.name == "Waystone (Tier 2)"


def test_waystone_second_chance_needs_tier_numeral_and_beating_non_money(tmp_path, monkeypatch):
    from truediv import money_reader
    from truediv.money_reader import MoneyHit, MoneyReader

    art = _png(tmp_path / "w.png", 21)
    reader = MoneyReader([Art("Waystone (Tier 11)", True, "Waystone", art)], refine=False)
    reader.waystone_idx = {11: [0]}
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(art)), (reader.size, reader.size)), 2, 2, 2, 2,
                                cv2.BORDER_REPLICATE)
    miss = MoneyHit(reader.arts[0], 0.30, 0.20, -1.0)
    monkeypatch.setattr(money_reader, "read_level", lambda cell, **_: 11)
    got = reader._waystone_second_chance(miss, region, region[2:-2, 2:-2])
    assert got.art.name == "Waystone (Tier 11)" and reader.is_money_hit(got)
    monkeypatch.setattr(reader, "_fine_best", lambda *_: (0.52, 0))
    got = reader._waystone_second_chance(miss, region, region[2:-2, 2:-2])
    assert got.score == 0.52 and reader.is_money_hit(got)
    near_tie = MoneyHit(reader.arts[0], 0.50, 0.49, -1.0)
    assert reader._waystone_second_chance(near_tie, region, region[2:-2, 2:-2]) is near_tie
    monkeypatch.setattr(money_reader, "read_level", lambda cell, **_: 3)  # tier without artwork
    assert reader._waystone_second_chance(miss, region, region[2:-2, 2:-2]) is miss
    monkeypatch.setattr(money_reader, "read_level", lambda cell, **_: 11)
    gem = MoneyHit(reader.arts[0], 0.30, 0.999, -1.0)  # non-monetary artwork matches better: exclude it
    assert reader._waystone_second_chance(gem, region, region[2:-2, 2:-2]) is gem


def test_flat_cell_never_reads_as_money(tmp_path):
    from truediv.money_reader import MoneyReader

    reader = MoneyReader([Art("Cobalt Watchstone", True, "Currency", _png(tmp_path / "w.png", 31))], refine=False)
    flat = np.full((reader.size + 4, reader.size + 4, 3), (40, 14, 8), np.uint8)  # flat empty cell
    assert reader.read(flat) is None  # occupied cell without artwork: skip comparison (cell_cover.py)
    hit = reader._read_regions([flat])[0]
    assert hit.score <= 1.0 and not reader.is_money_hit(hit)  # previously: NCC ~48 from dividing by ~0


def test_poe1_legacy_bases_are_skipped():
    from types import SimpleNamespace

    from truediv.money_reader import _poe1_legacy

    def base(cls, art):
        return SimpleNamespace(item_class=cls, icon_url=f"https://repoe-fork.github.io/poe2/Art/2DItems/{art}.png")

    assert _poe1_legacy(base("AtlasUpgradeItem", "Currency/Strongholds/WatchstoneBlue"))
    assert _poe1_legacy(base("StackableCurrency", "Currency/VialDanceOffered"))
    assert _poe1_legacy(base("StackableCurrency", "Currency/Delve/AbberantFossil"))
    assert not _poe1_legacy(base("StackableCurrency", "Currency/Expedition/BarterRefreshCurrency"))  # Exotic Coinage
    assert not _poe1_legacy(base("MapFragment", "Maps/TangamazuKey"))  # Raven's Reflection


def test_gem_beats_many_matches_one_by_one(tmp_path):
    from truediv.money_reader import MoneyReader

    rune, gem, coin = (_png(tmp_path / f"{n}.png", i) for i, n in ((41, "r"), (42, "g"), (43, "c")))
    reader = MoneyReader([Art("Warding Rune", True, "Runes", rune), Art("Coin", True, "Currency", coin),
                          Art("Spell Cascade", False, "Gem", gem)], refine=False)

    def region(path):
        return cv2.copyMakeBorder(cv2.resize(cv2.imread(str(path)), (reader.size, reader.size)), 2, 2, 2, 2,
                                  cv2.BORDER_REPLICATE)

    regions = [region(gem), region(rune), region(gem), region(coin)]
    names = ["Warding Rune", "Warding Rune", "Fora do catálogo", "Coin"]
    batch = reader.gem_beats_many(regions, names)
    assert batch == [reader.gem_beats(r, n) for r, n in zip(regions, names)] == [True, False, False, False]


def test_twin_plan_is_built_once_per_name_and_size(tmp_path, monkeypatch):
    yy, xx = np.mgrid[0:47, 0:47]
    base = np.dstack([xx * 5, yy * 5, (xx + yy) * 2]).clip(0, 255).astype(np.uint8)
    paths = []
    for i, emblem in enumerate((60, 190)):
        img = base.copy()
        img[41:, 41:] = emblem
        paths.append(tmp_path / f"k{i}.png")
        cv2.imwrite(str(paths[-1]), np.dstack([img, np.full((47, 47), 255, np.uint8)]))
    arts = [Art("Key A", True, "Fragments", paths[0]), Art("Key B", True, "Fragments", paths[1])]
    tb = TwinTieBreaker(arts)
    built = []
    build = tb._build_plan
    monkeypatch.setattr(tb, "_build_plan", lambda name, size: built.append((name, size)) or build(name, size))
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(paths[1])), (51, 51)), 2, 2, 2, 2, cv2.BORDER_REPLICATE)
    assert [tb.resolve(arts[0], region, 51).name for _ in range(3)] == ["Key B"] * 3
    assert tb.resolve(arts[1], region, 51).name == "Key B"
    assert built == [("Key A", 51), ("Key B", 51)]  # rivals and emblem mask: once per name and size


def test_missing_icons_and_catalog_outages_back_off_independently(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from truediv import engine_loop
    from truediv.base_catalog import BaseCatalog
    from truediv.engine_reading import ReadingMixin

    icon = _png(tmp_path / "money.png", 41).read_bytes()
    delays, logs, queue_sizes = [], [], []
    stop = SimpleNamespace(is_set=lambda: len(delays) >= 10, wait=delays.append)
    monkeypatch.setattr(engine_loop.threading, "Event", lambda: stop)
    monkeypatch.setattr(engine_loop.threading, "Thread", lambda target, **_opts: SimpleNamespace(start=target))

    def fetch(*_args, **_options):
        if len(delays) in {5, 6, 7, 9}:
            raise OSError("catalog unavailable")
        return STATIC, '"new"'

    def download(url, *_args, **_options):
        if url.endswith("Map15.png") and len(delays) < 8:
            raise OSError("icon unavailable")
        return icon, None

    monkeypatch.setattr(money_catalog, "get_json", fetch)
    monkeypatch.setattr(money_catalog, "get_bytes", download)
    monkeypatch.setattr(BaseCatalog, "fetch_assassin_coin_icons", lambda self: (0, 0))
    engine = ReadingMixin()
    engine._init_money_art()
    engine.unique_reader = SimpleNamespace(catalog=SimpleNamespace(items={}))
    engine.extra_arts = engine.gems = None
    engine.catalog = SimpleNamespace(items=list)
    sync = engine._sync_money_art(OfficialMoneyCatalog(tmp_path), tmp_path)

    def wait(seconds):
        delays.append(seconds)
        queue_sizes.append(engine._money_updates.qsize())

    stop.wait = wait
    engine_loop.daily_thread(sync, "trade2", logs.append, retry_delays=(300, 900, 3600))

    assert delays == [300, 900, 3600, 86400, 86400, 300, 900, 3600, 86400, 300]
    assert sum("Ícones monetários pendentes" in line for line in logs) == 5
    assert sum("indisponível" in line for line in logs) == 4
    assert queue_sizes == [1] * 8 + [2, 2]


@pytest.fixture
def ready_swap(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from types import SimpleNamespace

    from test_engine_resilience import _engine
    from truediv.base_catalog import BaseCatalog
    from truediv.money_reader import MoneyReader
    from truediv.pixel_cache import PixelLRU
    from truediv.unique_reader import UniqueReader

    icon = _png(tmp_path / "league-orb.png", 73)
    payload = {"result": [{"id": "Currency", "entries": [
        {"id": "league-orb", "text": "League Orb", "image": "/gen/image/league/Orb.png"},
    ]}]}
    monkeypatch.setattr(money_catalog, "get_json", lambda *_args, **_opts: (payload, '"new"'))
    monkeypatch.setattr(money_catalog, "get_bytes", lambda *_args, **_opts: (icon.read_bytes(), None))
    monkeypatch.setattr(BaseCatalog, "fetch_assassin_coin_icons", lambda self: (0, 0))
    engine = _engine(tmp_path)
    engine.extra_arts = engine.gems = None
    reader = engine.unique_reader = UniqueReader.__new__(UniqueReader)
    reader.catalog = SimpleNamespace(items={})
    reader._money_cache = PixelLRU(10)
    reader._label_index = {}
    reader.money = MoneyReader([])
    worker = Future()
    reader._money_jobs = [worker]
    region = cv2.copyMakeBorder(cv2.resize(cv2.imread(str(icon)), (reader.money.size, reader.money.size)),
                                2, 2, 2, 2, cv2.BORDER_REPLICATE)

    sync = engine._sync_money_art(OfficialMoneyCatalog(tmp_path), tmp_path)
    assert sync() == 1
    yield engine, reader, worker, region
    engine.store.close()


def test_synced_league_currency_matches_without_restart_after_the_pending_return(ready_swap, monkeypatch):
    from test_runs import HIDEOUT, at, go, inv
    from truediv.contracts import SnapshotResult
    from truediv.log_watcher import AreaGenerated, AreaLoaded
    from truediv.read_quality import Assessment, Quality

    engine, reader, worker, region = ready_swap
    tracker, events = engine.tracker, []
    monkeypatch.setattr(engine, "_log_attempt", events.append)
    go(tracker, *HIDEOUT, 0, 2)
    engine._snapshot(SnapshotResult(), "passiva", {}, 0, inventory=inv(chaos=1))
    go(tracker, "MapPit", 7, 5, 7)
    engine._money_arts_tick()
    assert reader.money.read(region) is None
    tracker.feed(AreaGenerated(at(15), *HIDEOUT))
    engine._money_arts_tick()
    assert reader.money.read(region) is None
    tracker.feed(AreaLoaded(at(17), *HIDEOUT))
    assert tracker.pending and tracker.waiting
    engine._money_arts_tick()
    assert reader.money.read(region) is None  # Still reading the outgoing map with the old baseline.
    engine._snapshot(SnapshotResult(), "volta", {}, 0, inventory=inv(chaos=2))
    assert tracker.current is not None and not tracker.pending and not tracker.waiting
    reveal = next(message for message in engine.emitted if message["type"] == "loot_revelation")
    engine._money_arts_tick()
    assert reader.money.read(region) is None  # A failed scan can leave an old worker in flight.
    worker.set_result(None)
    engine._passive.equal_tries = 2
    engine._money_arts_tick()

    assert reader is engine.unique_reader
    hit = reader.money.read(region)
    assert reader.money.is_money_hit(hit) and hit.art.item_id == "exchange:league-orb"
    assert "exchange:league-orb" in reader._arts_by_key()
    assert engine._passive.equal_tries == 0
    assert events[-1]["event"] == "dirty" and events[-1]["reason"] == "item_art_reload"
    assert engine._visible_capture(at(18))["reason"] == "item_art_reload"
    assert [message for message in engine.emitted if message["type"] == "loot_revelation"] == [reveal]
    engine._snapshot(SnapshotResult(), "passiva", {}, 0, inventory={}, quality=Assessment(Quality.PARTIAL))
    assert engine._visible_capture(at(19))["reason"] == "item_art_reload"
    engine._snapshot(SnapshotResult(), "passiva", {}, 0, inventory=inv(chaos=2))
    assert engine._visible_capture(at(20))["phase"] == "base"


@pytest.mark.parametrize("seed", [7, 8], ids=["reentry", "next-map"])
def test_entry_without_fresh_read_after_art_swap_credits_no_loot(ready_swap, seed):
    from test_runs import HIDEOUT, at, go, inv
    from truediv.contracts import SnapshotResult

    engine, reader, worker, region = ready_swap
    tracker = engine.tracker
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(chaos=1), at(3))
    go(tracker, "MapPit", 7, 5, 7)
    go(tracker, *HIDEOUT, 15, 17)
    tracker.snapshot(inv(chaos=1), at(18))
    worker.set_result(None)
    engine._money_arts_tick()
    assert reader.money.is_money_hit(reader.money.read(region))

    go(tracker, "MapPit", seed, 20, 22)
    assert tracker.entry_base_at is None
    assert engine._visible_capture(at(23))["reason"] == "item_art_reload"
    go(tracker, *HIDEOUT, 30, 32)
    assert engine._visible_capture(at(33))["reason"] == "item_art_reload"
    engine._snapshot(SnapshotResult(), "volta", {}, 0, inventory=inv(chaos=10))
    assert tracker.current.loot == {} and tracker.current.missing_segments == 1
    assert tracker.last_inventory_fresh and engine._visible_capture(at(35))["phase"] == "base"


@pytest.mark.parametrize("swap_applies", [True, False], ids=["swapped", "worker-still-active"])
def test_direct_game_reentry_uses_the_saved_base_only_when_art_is_unchanged(ready_swap, swap_applies):
    from test_runs import HIDEOUT, at, go, inv
    from truediv.log_watcher import GameExited

    engine, reader, worker, region = ready_swap
    tracker = engine.tracker
    go(tracker, *HIDEOUT, 0, 2)
    tracker.snapshot(inv(chaos=1), at(3), ref="old-art-reading")
    go(tracker, "MapPit", 7, 5, 7)
    tracker.feed(GameExited(at(8)))
    if swap_applies:
        worker.set_result(None)
    engine._money_arts_tick()
    assert (reader.money.read(region) is not None) is swap_applies

    go(tracker, "MapPit", 7, 40, 42)
    go(tracker, *HIDEOUT, 50, 52)
    loot = tracker.snapshot(inv(chaos=3), at(53))
    assert loot == (None if swap_applies else inv(chaos=2))
    assert tracker.entry_base_ref == (None if swap_applies else "old-art-reading")
    if swap_applies:
        assert tracker.runs[0].missing_segments >= 1
