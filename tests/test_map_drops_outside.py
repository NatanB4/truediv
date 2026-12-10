"""Drops tab (30/11 workstream 2): a partial map does not become "no closed maps". The engine reports how many maps
were left out and why, and unpriced items do not show as value 0."""

from datetime import timedelta
import json
import random

import pytest
from test_league import ALDUR, RITES, T0, LeagueEngine, serve
from truediv.map_drops import aggregate, left_out, map_drops
from truediv.quotes import Lot, Stack
from truediv.runs import Run
from truediv.store import ANY_LEAGUE, RunStore


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def save(store, seed, *, area="MapPit", league=ALDUR, missing=0, closed=True, session=1, days=0, loot=1):
    start = T0 + timedelta(days=days, minutes=seed)
    store.save(Run(seed, area, seed, start, start + timedelta(minutes=5) if closed else None, map_seconds=300,
                   loot={"chaos": Stack(loot, 1.0)}, missing_segments=missing, league=league,
                   league_confirmed=league is not None), session)
    return start.isoformat()


COUNTS = ("counted", "partial", "open", "unfinished", "other_league", "no_league", "unreadable")


def counts(found):
    assert found["unreadable"] == 0
    return tuple(found[key] for key in COUNTS[:6])


def test_three_partial_maps_are_counted_instead_of_vanishing(tmp_path):
    """Diagnostic case: 3 closed maps, all partial. The table is empty, and the engine now says why."""
    store = RunStore(tmp_path / "t.db")
    for seed in (1, 2, 3):
        save(store, seed, missing=1, area="MapPit" if seed < 3 else "MapIceCave")
    assert map_drops(store, lambda inventory: [], None, None, ALDUR) == []
    found = left_out(store, None, None, ALDUR)
    assert counts(found) == (0, 3, 0, 0, 0, 0)
    assert found["areas"] == [{"area": "MapPit", "area_name": "Pit", "partial": 2, "unfinished": 0},
                              {"area": "MapIceCave", "area_name": "Ice Cave", "partial": 1, "unfinished": 0}]


def test_each_reason_is_separate_and_the_scope_is_the_same_of_the_table(tmp_path):
    store = RunStore(tmp_path / "t.db")
    save(store, 1)
    save(store, 2, missing=2)
    current = save(store, 3, closed=False)
    save(store, 4, closed=False)  # left open: the engine closed without ending it
    save(store, 5, league=RITES)
    save(store, 6, league=None, missing=1)
    save(store, 7, session=2)
    save(store, 8, days=-40)
    start = (T0 - timedelta(days=1)).isoformat()
    assert counts(left_out(store, start, 1, ALDUR, (current, 3))) == (1, 1, 1, 1, 1, 1)
    assert counts(left_out(store, None, 1, ALDUR, (current, 3))) == (2, 1, 1, 1, 1, 1)
    assert counts(left_out(store, start, None, ALDUR)) == (2, 1, 0, 2, 1, 1)  # no map in progress
    assert counts(left_out(store, start, 1, RITES, (current, 3))) == (1, 0, 0, 0, 4, 1)
    assert counts(left_out(store, start, 1, None, (current, 3))) == (0, 1, 0, 0, 5, 0)  # "no league recorded"
    assert counts(left_out(store, start, 1, ANY_LEAGUE, (current, 3))) == (2, 2, 1, 1, 0, 0)
    assert counts(left_out(store, (T0 + timedelta(days=9)).isoformat(), None, ALDUR)) == (0,) * 6


def test_counted_is_always_the_number_of_maps_of_the_table(tmp_path):
    """Oracle: count the same maps one by one in Python, with the total matching every map in scope."""
    store, rnd, rows = RunStore(tmp_path / "t.db"), random.Random(7), []
    for seed in range(1, 161):
        entry = {"league": rnd.choice([ALDUR, ALDUR, RITES, None]), "missing": rnd.choice([0, 0, 1, 3]),
                 "closed": rnd.random() < 0.8, "session": rnd.choice([1, 2]), "area": rnd.choice(["MapPit", "MapIceCave"])}
        rows.append((save(store, seed, **entry), seed, entry))
    open_rows = [(at, seed) for at, seed, entry in rows if not entry["closed"]]
    for league in (ALDUR, RITES, None):
        for session in (None, 1, 2):
            current = rnd.choice(open_rows)
            scope = [(at, seed, e) for at, seed, e in rows if session in (None, e["session"])]
            found = left_out(store, None, session, league, current)
            table = map_drops(store, lambda inventory: [], None, session, league)
            assert found["counted"] == sum(m["runs"] for m in table)
            assert sum(found[key] for key in COUNTS) == len(scope)
            mine = [(at, seed, e) for at, seed, e in scope if e["league"] == league]
            assert found["partial"] == sum(1 for *_, e in mine if e["closed"] and e["missing"])
            assert found["open"] == sum(1 for at, seed, e in mine if (at, seed) == current)
            assert found["open"] + found["unfinished"] == sum(1 for *_, e in mine if not e["closed"])
            assert sum(a["partial"] for a in found["areas"]) == found["partial"]
            assert sum(a["unfinished"] for a in found["areas"]) == found["unfinished"]


def test_the_answer_of_the_command_carries_the_counts(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.enter(1)  # first map of the session with no baseline read: stays partial
    engine.leave(chaos=5)
    engine.play(2, {"chaos": 5}, {"chaos": 9})  # and this one stays open in the Hideout
    [answer] = engine.send(cmd="map_drops", range="all", session=engine.session_id)
    assert answer["maps"] == [] and answer["league"] == ALDUR
    assert counts(answer["outside"]) == (0, 1, 1, 0, 0, 0)
    engine.enter(3)  # map 2 closes
    engine._persist()
    [answer] = engine.send(cmd="map_drops", range="all", session=engine.session_id)
    assert counts(answer["outside"]) == (1, 1, 1, 0, 0, 0) and [m["runs"] for m in answer["maps"]] == [1]


def test_unpriced_units_are_told_apart_from_a_price_of_zero():
    none, scrap, half = (
        Stack(4, 0.0, (Lot(4, None, "none"),)), Stack(4, 0.0, (Lot(4, 0.0, "ninja"),)),
        Stack(4, 0.5, (Lot(2, 1.0, "ninja"), Lot(2, None, "none"))))
    loot = {"none": none, "scrap": scrap, "half": half}
    stored = json.dumps({key: [s.quantity, s.value_divine_unit] for key, s in loot.items()})
    quotes = json.dumps({key: [lot.to_json() for lot in s.lots] for key, s in loot.items()})
    [area] = aggregate([("MapPit", stored, "[]", 80, quotes)] * 3)
    items = {item["id"]: item for item in area["items"]}
    assert {key: item["unpriced"] for key, item in items.items()} == {"none": 12, "scrap": 0, "half": 6}
    assert (area["quantity"], area["unpriced"]) == (36, 18)
    assert {key: item["quantity"] for key, item in items.items()} == {"none": 12, "scrap": 12, "half": 12}
    assert items["half"]["value_per_map"] == 2.0 and area["unpriced_runs"] == 3
    [priced] = aggregate([("MapPit", json.dumps({"scrap": [4, 0.0]}), "[]", 80,
                           json.dumps({"scrap": [Lot(4, 0.0, "ninja").to_json()]}))] * 3)
    assert priced["unpriced_runs"] == 0
    assert (priced["quantity"], priced["unpriced"], priced["loot_per_map"]) == (12, 0, 0.0)


def test_quote_coverage_includes_rare_drops_but_excludes_items_marked_not_a_drop():
    common = ('{"chaos": [1, 1.0], "fake": [1, 0.0]}', '["fake"]')
    [area] = aggregate([("MapPit", *common)] * 2 + [
        ("MapPit", '{"chaos": [1, 1.0], "rare": [2, 0.0], "other": [1, 3.0]}', "[]"),
    ])
    assert (area["quantity"], area["unpriced"]) == (6, 2)
    assert (area["runs"], area["unpriced_runs"], area["loot_per_map"]) == (3, 1, 2.0)
    assert area["items"][0]["share"] == 0.5
    assert area["others"] == {"quantity": 3, "unpriced": 2, "value_per_map": 1.0, "share": 0.5, "estimated_runs": 0}


@pytest.mark.parametrize("estimated", [False, True], ids=["firm", "estimated"])
def test_map_drop_summary_and_rows_count_estimated_contributing_runs(tmp_path, estimated):
    store = RunStore(tmp_path / "t.db")
    for seed in range(1, 8):
        at = T0 + timedelta(minutes=10 * seed)
        loot = {"mixed": Stack(2, 1.0)}
        if seed in {1, 2, 3}:
            loot["firm"] = Stack(3, 1.0)
        if seed == 4:
            loot.update(rare_a=Stack(1, 1.0), rare_b=Stack(1, 1.0))
        store.save(Run(seed, "MapPit", seed, at, at + timedelta(minutes=5) if seed != 6 else None,
                       loot=loot, missing_segments=int(seed == 7), league=ALDUR, league_confirmed=True,
                       estimated_counts=estimated and seed >= 4), 1)

    [summary] = map_drops(store, lambda inventory: [], None, 1, ALDUR)
    store.close()
    rows = {item["id"]: item for item in summary["items"]}
    assert summary["runs"] == 5
    assert summary["loot_per_map"] == 4.2
    assert summary["estimated_runs"] == (2 if estimated else 0)
    assert rows["mixed"]["estimated_runs"] == (2 if estimated else 0)
    assert rows["mixed"]["avg_quantity"] == 2
    assert rows["firm"]["estimated_runs"] == 0
    assert summary["others"]["estimated_runs"] == (1 if estimated else 0)


def test_map_refused_by_the_rule_of_the_table_is_not_counted_as_shown(tmp_path):
    store = RunStore(tmp_path / "t.db")
    for seed in (1, 2, 3):
        save(store, seed)
    store.db.execute("UPDATE runs SET loot_divine = 49 WHERE seed = 2")
    found = left_out(store, None, None, ALDUR)
    assert (found["counted"], found["unreadable"], found["partial"]) == (2, 1, 0)
    assert found["counted"] == sum(m["runs"] for m in map_drops(store, lambda inventory: [], None, None, ALDUR))


def test_the_command_for_all_sessions_counts_the_maps_of_all_of_them(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    for seed, session in ((1, engine.session_id), (2, engine.session_id + 7), (3, engine.session_id + 7)):
        save(engine.store, seed, session=session, missing=1)
    asked = lambda session: counts(engine.send(cmd="map_drops", range="all", session=session)[0]["outside"])  # noqa: E731
    assert asked("all") == (0, 3, 0, 0, 0, 0) and asked(engine.session_id) == (0, 1, 0, 0, 0, 0)
    assert asked(engine.session_id + 7) == (0, 2, 0, 0, 0, 0)
