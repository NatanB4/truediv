"""Session receipt (F2) and CSV export."""

import csv
from datetime import datetime, timedelta, timezone
import io

import pytest

from truediv import coverage
from truediv.confidence import Level, confidence
from truediv.engine_receipts import ReceiptMixin
from truediv.history_cache import HistoryCache
from truediv.payloads import Payloads
from truediv.quotes import combined, stamped
from truediv.runs import Run
from truediv.session_receipt import csv_filename, csv_text, receipt
from tests.history_world import World, freeze
from tests.test_costs import FakeCatalog
from tests.test_engine_reset import FakeEngine, play_one_map
from tests.test_engine_resilience import _engine

T0 = datetime(2026, 11, 26, 20, 0, tzinfo=timezone.utc)
META = {"id": 9, "name": "Noite de breach", "started_at": T0.isoformat(),
        "ended_at": (T0 + timedelta(hours=2)).isoformat(), "maps": 2, "profit_divine": 5.0}


def run(name, profit, minutes, loot=(), level_flags=None, started=0, state="confirmed"):
    items = [{"name": n, "icon": None, "quantity": q, "total": t, "unit": t / q} for n, q, t in loot]
    return {"name": name, "profit_divine": profit, "loot_divine": profit + 0.3, "cost_divine": 0.3, "deaths": 1,
            "seconds": minutes * 60, "entries": 1, "started_at": (T0 + timedelta(minutes=started)).isoformat(),
            "loot": items, "confidence": confidence(items, **(level_flags or {})), "state": state}


def totals(runs, window_minutes=60):
    """Session numbers under the engine's rule, each map with a `window_minutes` window."""
    return coverage.totals([coverage.Figures(coverage.RunState(r["state"]), r["loot_divine"], r["cost_divine"], r["seconds"],
                                             window_minutes * 60, deaths=r["deaths"],
                                             level=Level(r["confidence"]["level"])) for r in runs])


RUNS = [run("Pit", 4.0, 6, [("Divine Orb", 4, 4.3)]), run("Ice Cave", 1.0, 5, [("Chaos Orb", 9, 1.3)], {"stale": 1}, 10)]


def test_receipt_has_profit_rates_best_map_and_biggest_drop():
    result = receipt(META, RUNS, [], totals(RUNS))
    assert result["maps"] == 2 and result["profit_divine"] == 5.0 and result["deaths"] == 2
    assert round(result["rate_map"], 2) == round(5.0 / (11 / 60), 2)
    assert result["rate_real"] == 2.5  # 5 div in a 2 h session (two 1 h windows)
    assert result["coverage"] == {"waiting": 0, "partial": 0, "confirmed": 2, "counted": 2, "left_out": 0}
    assert result["rate_level"] == "approx"  # Ice Cave has a stale baseline: include it in the rate, which becomes "~"
    assert result["best_map"]["name"] == "Pit"
    assert result["top_drop"] == {"name": "Divine Orb", "icon": None, "quantity": 4, "unit": 1.075, "total": 4.3, "map": "Pit"}
    assert result["confidence"]["level"] == "approx"
    assert result["compare"]["enough"] is False


@pytest.mark.parametrize(("stack", "unit", "reason"), [
    (stamped(2, None, "none"), None, "unpriced"),
    (stamped(2, 1.2, "ninja", low=0.9, high=1.1), 1.2, "outside_range"),
])
def test_receipt_preserves_the_top_drops_price_status(stack, unit, reason):
    loot = Payloads(FakeCatalog()).items({"chaos": stack})
    runs = [{**run("Pit", stack.value, 6), "loot": loot, "confidence": confidence(loot)}]
    top = receipt(META, runs, [], totals(runs))["top_drop"]
    assert (top["id"], top["quantity"], top["map"]) == ("chaos", 2, "Pit")
    assert (top["unit"], top["total"], top["reason"]) == (unit, stack.value, reason)
    assert top.get("price_reasons", []) == ([reason] if unit is not None else [])


def test_receipt_reports_the_top_drops_unpriced_units():
    stack = combined(stamped(1, 1.0, "ninja"), stamped(1, None, "none"))
    loot = Payloads(FakeCatalog()).items({"chaos": stack})
    runs = [{**run("Pit", 1.0, 6), "loot": loot, "confidence": confidence(loot)}]
    top = receipt(META, runs, [], totals(runs))["top_drop"]
    assert (top["id"], top["quantity"], top["unit"], top["total"], top["unpriced"]) == ("chaos", 2, 1.0, 1.0, 1)


def test_compares_with_previous_sessions_only_when_there_are_enough():
    others = [previous(p) for p in (1.0, 2.0, 8.0)]  # 1 h of confirmed map in each
    compare = receipt(META, RUNS, others, totals(RUNS))["compare"]
    assert compare["enough"] is True and compare["profit_p50"] == 2.0
    assert compare["profit_better_than"] == 67  # 5 div > 1 and 2, < 8
    assert compare["rate_better_than"] == 100


@pytest.mark.parametrize("previous_level", ["firm", "approx", "unknown"])
def test_receipt_median_uses_the_confidence_of_previous_profits_even_without_a_rate(tmp_path, monkeypatch, previous_level):
    freeze(monkeypatch)
    world = World(_engine(tmp_path))

    def short_map(level):
        return lambda number, at: Run(number, "MapPit", number, at, at + timedelta(minutes=4), map_seconds=240.0,
                                      loot={"divine": stamped(2, 1.0, "ninja", None)}, league="L",
                                      league_confirmed=level != "approx", missing_segments=int(level == "unknown"))

    for index, level in enumerate(("firm", "firm", previous_level)):
        session = world.session(str(index))
        world.add(session, 1, short_map(level), newest=timedelta(days=9 - index))
    own = world.session("atual")
    world.add(own, 1, short_map("firm"), newest=timedelta(days=1))
    compare = world.send(cmd="session_receipt", session=own)["compare"]
    world.engine.store.close()
    assert (compare["profit_p50"], compare["rate_p50"]) == (2.0, None)
    assert compare["profit_level"] == previous_level


def previous(rate, seconds=3600.0, level="firm"):
    return {"profit_divine": rate, "rate_map": rate, "rate_map_seconds": seconds, "rate_level": level}


def compared(others, minutes=10.0):
    own = [run("Pit", 4.0, minutes)]
    found = receipt(META, own, others, totals(own))["compare"]
    return found["rate_p50"], found["rate_better_than"], found["rate_level"]


@pytest.mark.parametrize("seconds,level,expected", [
    (299.999, "firm", (None, None, None)), (300.0, "firm", (2.0, 100, "approx")), (599.999, "firm", (2.0, 100, "approx")),
    (600.0, "firm", (2.0, 100, "firm")), (600.0, "approx", (2.0, 100, "approx")), (0.0, None, (None, None, None)),
    (None, None, (None, None, None)),
])
def test_rate_of_a_previous_session_counts_only_if_the_screen_shows_it(seconds, level, expected):
    """A4: a 4 min session's rate is extrapolated, so its receipt shows "—" and it does not enter other sessions' median.
    A 5 to 10 min session qualifies with a badge, as on screen (overlay/src/rates.js)."""
    assert compared([previous(1.0), previous(3.0), previous(2.0, seconds, level)]) == expected


def test_fewer_than_three_usable_rates_compare_no_rate_but_still_the_profit():
    others = [previous(1.0), previous(3.0), previous(500.0, 240.0), previous(900.0, 60.0)]
    own = [run("Pit", 4.0, 10)]
    found = receipt(META, own, others, totals(own))["compare"]
    assert (found["sessions"], found["enough"], found["profit_p50"]) == (4, True, 251.5)
    assert (found["rate_p50"], found["rate_better_than"], found["rate_level"]) == (None, None, None)
    assert compared([*others, previous(2.0)]) == (2.0, 100, "firm"), "as curtas não puxam a mediana nem a contagem"


@pytest.mark.parametrize("rated", range(5))
def test_rate_phrase_needs_three_previous_sessions_with_a_rate(tmp_path, monkeypatch, rated):
    """Through the real engine: 5 prior sessions, `rated` of them with Div/h (others have 4 min of map time). Compare
    profit with all, and rate only from 3 sessions with Div/h. The count is never 1 or 2 (the UI has no copy for that)."""
    freeze(monkeypatch)
    world = World(_engine(tmp_path))

    def mapa(minutes, divine):
        return lambda number, at: Run(number, "MapPit", number, at, at + timedelta(minutes=12), map_seconds=60.0 * minutes,
                                      loot={"divine": stamped(divine, 1.0, "ninja", None)}, league="L", league_confirmed=True)

    for index in range(5):
        world.add(world.session(str(index)), 1, mapa(10 if index < rated else 4, 1), newest=timedelta(days=9 - index))
    own = world.session("esta")
    world.add(own, 1, mapa(10, 2), newest=timedelta(days=1))
    compare = world.send(cmd="session_receipt", session=own)["compare"]
    world.engine.store.close()
    assert (compare["sessions"], compare["enough"], compare["profit_better_than"]) == (5, True, 100)
    found = [compare[key] for key in ("rate_sessions", "rate_better_than", "rate_p50", "rate_level")]
    assert found == ([0, None, None, None] if rated < 3 else [rated, 100, pytest.approx(6.0), "firm"])


@pytest.mark.parametrize("minutes,better", [(299.999 / 60, None), (5.0, 100), (9.0, 100), (60.0, 67)])
def test_rate_of_a_short_session_is_not_said_to_be_better_than_the_others(minutes, better):
    """The UI hides this session's rate under 5 min, while the other sessions' median stays valid."""
    assert compared([previous(1.0), previous(2.0), previous(8.0)], minutes) == (2.0, better, "firm")


def test_only_the_sessions_that_count_mark_the_comparison():
    good = [previous(1.0), previous(2.0), previous(3.0)]
    assert compared([*good, previous(9.0, 120.0, "approx")])[2] == "firm", "a que não entra não marca"
    assert compared([*good, previous(9.0, 600.0, "approx")])[2] == "approx"
    assert compared([*good, previous(9.0, 599.0, "firm")])[2] == "approx"
    without = {"profit_divine": 5.0, "rate_map": None, "rate_map_seconds": 4000.0, "rate_level": None}
    assert compared([*good, without]) == (2.0, 100, "firm"), "sessão só de mapas \"?\" não tem taxa"


def test_csv_opens_in_portuguese_excel_and_never_runs_formulas():
    text = csv_text([run("=HYPERLINK(1)", -0.5, 2.5), RUNS[1]])
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
    assert rows[0][0] == "Data" and rows[0][8] == "Lucro (div)"
    assert rows[1][2] == "'=HYPERLINK(1)"
    assert rows[1][5] == "2,5" and rows[1][8] == "-0,500"
    assert rows[2][10] == "Base antiga"


def test_csv_filename_has_no_path_characters():
    assert csv_filename({"name": "../25/11 22:05 ç"}) == "truediv-25-11-22-05.csv"


@pytest.mark.parametrize(("loot", "pending", "amount", "reasons"), [
    (3.0, 0, "3,000", "sem leitura válida antes do mapa ou na volta"),
    (0.0, 0, "0,000", "sem leitura válida antes do mapa ou na volta"),
    (3.0, 1, "3,000", "itens não lidos, sem leitura válida antes do mapa ou na volta"),
])
def test_csv_describes_incomplete_inventory_independently_of_saved_loot(loot, pending, amount, reasons):
    row = run("Pit", loot, 10, level_flags={"missing": 1, "pending": pending})
    row.update(loot_divine=loot, cost_divine=0)
    exported, = csv.DictReader(io.StringIO(csv_text([row])[1:]), delimiter=";")
    assert exported["Motivos"] == reasons
    assert exported["Loot (div)"] == exported["Lucro (div)"] == amount
    assert exported["Conta no Div/h"] == "não"


class ReceiptEngine(FakeEngine, ReceiptMixin):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        payloads = Payloads(FakeCatalog())
        self.history = HistoryCache(self.store, payloads.record, lambda: 0)


def test_new_session_sends_the_receipt_of_the_one_that_closed(tmp_path):
    engine = ReceiptEngine(tmp_path)
    play_one_map(engine.tracker)
    engine._persist()
    closed = engine.session_id
    engine.send(cmd="session_new")
    receipts = [m for m in engine.emitted if m.get("type") == "session_receipt"]
    assert len(receipts) == 1 and receipts[0]["closed"] is True and receipts[0]["session"]["id"] == closed
    assert receipts[0]["maps"] == 1
    assert receipts[0]["top_drop"]["id"] == "chaos"


def test_empty_session_has_no_receipt(tmp_path):
    engine = ReceiptEngine(tmp_path)
    engine.send(cmd="session_new")
    assert not [m for m in engine.emitted if m.get("type") == "session_receipt"]


# W7: league and "unpriced" on the receipt and CSV.
def league_run(name, league, confirmed=True, unpriced=0, started=0):
    return {**run(name, 1.0, 5, [("Chaos Orb", 10, 1.3)], started=started), "league": league,
            "league_confirmed": confirmed, "unpriced_items": unpriced}


def test_receipt_names_the_leagues_and_counts_items_without_quote():
    meta = {**META, "leagues": [{"league": "Runes of Aldur", "maps": 2}]}
    runs = [league_run("Pit", "Runes of Aldur", unpriced=2), league_run("Ice Cave", "Runes of Aldur", unpriced=1, started=10)]
    result = receipt(meta, runs, [], totals(runs))
    assert result["leagues"] == [{"league": "Runes of Aldur", "maps": 2}]
    assert result["unpriced_items"] == 3  # excluded from loot and profit: the receipt says how many
    plain = receipt(META, RUNS, [], totals(RUNS))
    assert plain["unpriced_items"] == 0 and plain["leagues"] == []


def test_compare_only_uses_sessions_of_the_same_league_and_never_a_mixed_one():
    aldur = [{"league": "Runes of Aldur", "maps": 3}]
    others = ([{"profit_divine": p, "map_seconds": 3600, "leagues": aldur} for p in (1.0, 2.0, 8.0)]
              + [{"profit_divine": 90.0, "map_seconds": 3600, "leagues": [{"league": "Forbidden Rites", "maps": 3}]}] * 3
              + [{"profit_divine": 70.0, "map_seconds": 3600, "leagues": [{"league": None, "maps": 3}]}] * 3
              + [{"profit_divine": 50.0, "map_seconds": 3600, "leagues": aldur + [{"league": None, "maps": 1}]}] * 3)
    compare = receipt({**META, "leagues": aldur}, RUNS, others, totals(RUNS))["compare"]
    assert (compare["sessions"], compare["enough"], compare["mixed"], compare["profit_p50"]) == (3, True, False, 2.0)
    # Old session (no recorded league) compares only with other old sessions.
    old = receipt({**META, "leagues": [{"league": None, "maps": 2}]}, RUNS, others, totals(RUNS))["compare"]
    assert (old["sessions"], old["profit_p50"]) == (3, 70.0)
    # Session with maps from two leagues sums different economies and is compared with none.
    both = aldur + [{"league": "Forbidden Rites", "maps": 1}]
    mixed = receipt({**META, "leagues": both}, RUNS, others, totals(RUNS))["compare"]
    assert (mixed["sessions"], mixed["enough"], mixed["mixed"], mixed["profit_p50"]) == (0, False, True, None)


def test_csv_has_the_league_recorded_on_each_map_and_its_items_without_quote():
    text = csv_text([league_run("Pit", "Runes of Aldur", unpriced=2), league_run("Ice Cave", "Forbidden Rites", False, started=5),
                     league_run("Old Map", None, started=10), league_run("Trap", "=cmd()", started=15)])
    rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
    assert rows[0][11:] == ["Liga", "Itens sem cotação", "Conta no Div/h"]
    assert [row[11:] for row in rows[1:]] == [
        ["Runes of Aldur", "2", "sim"], ["Forbidden Rites (não confirmada)", "0", "sim"], ["não registrada", "0", "sim"],
        ["'=cmd()", "0", "sim"]]
    plain = list(csv.reader(io.StringIO(csv_text(RUNS)[1:]), delimiter=";"))  # map without the fields: invent nothing
    assert plain[1][11:] == ["não registrada", "0", "sim"]
