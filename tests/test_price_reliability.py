from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
import sqlite3

import pytest

from truediv.confidence import confidence
from truediv.engine_commands import CommandsMixin
from truediv.payloads import Payloads
from truediv.period_totals import OlderMaps, history_totals
from truediv.quotes import combined, describe, stamped
from truediv.runs import Run, RunTracker
from truediv.store import RunStore


class Desk(CommandsMixin):
    def __init__(self, store, market, run):
        self.store = store
        self.payloads = Payloads(None)
        self.payloads.catalog = type("EmptyCatalog", (), {"get": lambda self, key: None})()
        def effective(scope):
            quote = market.get(scope)
            return uncertain(quote).lots[0] if isinstance(quote, (int, float)) else quote

        self.payloads.attach_price_reliability(store, effective)
        self.tracker = RunTracker()
        self.tracker.runs.append(run)
        self.messages = []
        self.emit = self.messages.append

    def publish(self, *, force=False):
        pass

    def action(self, command, item, value, **fields):
        run = self.tracker.runs[0]
        self._dispatch(command, {"item_id": item, "unit": value, "league": run.league, "source": "ninja",
                                 **fields})


def uncertain(value):
    return stamped(2, value, "ninja", range_unknown=True)


def test_confirmation_is_local_to_one_item_league_and_price_and_can_be_undone(tmp_path):
    path = tmp_path / "runs.db"
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
    run.loot = {"first": uncertain(2), "second": stamped(1, 3, "ninja", low=1, high=5)}
    market = {("A", "first"): 2}
    store = RunStore(path)
    desk = Desk(store, market, run)
    row = next(item for item in desk.payloads.run(run, 0, False)["loot"] if item["id"] == "first")
    assert row["price_reliability"][0]["confirmed"] is False

    for _ in range(2):
        desk.action("price_confirm", "first", 2, market=2)
    store.close()
    store.close()  # Restore and engine shutdown can both close the same store.
    store = RunStore(path)
    try:
        desk = Desk(store, market, run)
        rows = desk.payloads.run(run, 0, False)["loot"]
        assert {item["id"]: item["reason"] for item in rows} == {"first": None, "second": "wide_range"}
        assert confidence(rows)["firm_divine"] == 4
        assert len(desk.payloads.price_reliability.listed()) == 1
        run.league = "B"
        assert any(item["reason"] == "range_unknown" for item in desk.payloads.run(run, 0, False)["loot"])
        run.league = "A"
        desk.action("price_unconfirm", "first", 2)
        assert not desk.payloads.price_reliability.listed()
    finally:
        store.close()


def test_changed_feed_lapses_and_a_matching_price_later_does_not_revive_confirmation(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    try:
        run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
        run.loot = {"first": uncertain(2)}
        market = {("A", "first"): 2}
        desk = Desk(store, market, run)
        desk.action("price_confirm", "first", 2, market=2)
        assert confidence(desk.payloads.run(run, 0, False)["loot"])["level"] == "firm"
        market["A", "first"] = 3
        desk.payloads.price_reliability.observe("A")
        assert confidence(desk.payloads.run(run, 0, False)["loot"])["level"] == "approx"
        desk.action("price_confirm", "first", 2, market=2)
        assert desk.messages[-1]["type"] == "error"
        market["A", "first"] = 2
        desk.payloads.price_reliability.observe("A")
        assert not desk.payloads.price_reliability.listed()
    finally:
        store.close()


def test_unpriced_item_cannot_be_confirmed_even_with_a_forged_zero(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    try:
        run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
        run.loot = {"missing": stamped(1, None, "none")}
        desk = Desk(store, {}, run)
        desk.action("price_confirm", "missing", 0, market=None)
        assert desk.messages[-1]["type"] == "error"
        row = desk.payloads.run(run, 0, False)["loot"][0]
        assert row["unit"] is None and row["reason"] == "unpriced" and not row.get("price_reliability")
    finally:
        store.close()


def test_confirmation_overrides_only_the_matching_quote_after_recalibration(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    try:
        run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
        normal = stamped(1, 1.0, "ninja", low=0.5, high=1.5, range_source="ggg_exchange")
        outside = stamped(1, 2.0, "ninja", low=2.01, high=2.05, range_source="ggg_exchange")
        run.loot = {"first": normal, "second": outside}
        market = {("A", key): stack.lots[0] for key, stack in run.loot.items()}
        desk = Desk(store, market, run)
        desk.action("price_confirm", "first", 1)
        assert desk.messages[-1]["type"] == "error"
        desk.action("price_confirm", "second", 2)
        assert desk.messages[-1]["type"] == "price_reliability"
        assert confidence(desk.payloads.run(run, 0, False)["loot"])["firm_share"] == 1
        market["A", "second"] = replace(outside.lots[0], unit=2.05)
        desk.payloads.price_reliability.observe("A")
        rows = desk.payloads.run(run, 0, False)["loot"]
        assert {item["id"]: item["reason"] for item in rows} == {"first": None, "second": "outside_range"}
    finally:
        store.close()


def test_confirming_one_lot_does_not_hide_a_small_uncertain_lot_or_another_item():
    wide = stamped(30, 2, "ninja", low=0, high=4)
    smaller = stamped(1, 4, "ninja", low=1, high=7)
    firm = stamped(95, 1, "ninja")
    mixed = combined(wide, combined(firm, smaller))
    trusted = ("ninja", 2)
    assert describe(combined(firm, smaller))["reason"] == "wide_range"
    assert describe(mixed, trusted)["reason"] == "wide_range"
    assert describe(combined(wide, stamped(1, 2, "community", range_unknown=True)), trusted)["reason"] == "range_unknown"
    assert confidence([describe(wide, trusted), describe(smaller)])["level"] == "approx"


@pytest.mark.parametrize("remove", ["undo", "lapse"])
def test_older_map_and_period_confidence_are_recomputed_after_removal(tmp_path, remove):
    store = RunStore(tmp_path / "runs.db")
    try:
        when = datetime(2026, 1, 1, tzinfo=UTC)
        run = Run(1, "MapA", 7, when, when, loot={"first": uncertain(2)}, league="A", league_confirmed=True)
        market = {("A", "first"): 2}
        desk = Desk(store, market, run)
        store.save(run)

        def build(record):
            payload = desk.payloads.record(record)
            return {**payload, "confidence": confidence(payload["loot"])}

        older = OlderMaps(build)

        def levels():
            older.show(store.history_rows(), desk._confidence_marks())
            parts = older.confidences(None)
            return parts[0]["level"], history_totals([], parts, False)["confidence"]["level"]

        desk.action("price_confirm", "first", 2, market=2, source="ninja")
        assert levels() == ("firm", "firm")
        assert older.payload(desk.payloads.items)["loot"][0]["reason"] is None
        if remove == "undo":
            desk.action("price_unconfirm", "first", 2, source="ninja")
        else:
            market["A", "first"] = 3
            desk.payloads.price_reliability.observe("A")
        assert levels() == ("approx", "approx")
        assert older.payload(desk.payloads.items)["loot"][0]["reason"] == "range_unknown"
    finally:
        store.close()


def test_older_period_loot_keeps_all_price_reasons_for_one_item(tmp_path):
    with closing(RunStore(tmp_path / "runs.db")) as store:
        when = datetime(2026, 1, 1, tzinfo=UTC)
        lots = [
            stamped(1, 2, "ninja", low=1.8, high=1.9),
            stamped(1, 3, "ninja", low=2.9, high=3.1, volume_divine=0),
            stamped(1, 4, "ninja", range_unknown=True),
            stamped(1, 5, "ninja", low=2, high=8),
        ]
        for seed, stack in enumerate(lots, 1):
            run = Run(seed, "MapA", seed, when, when, loot={"first": stack}, league="A", league_confirmed=True)
            store.save(run)
        desk = Desk(store, {}, run)
        older = OlderMaps(desk.payloads.record)
        older.show(store.history_rows(), desk._confidence_marks())
        [row] = older.payload(desk.payloads.items)["loot"]
        assert set(row["price_reasons"]) == {"outside_range", "low_volume", "range_unknown", "wide_range"}


def test_older_loot_recomputes_firm_value_before_averaging(tmp_path):
    with closing(RunStore(tmp_path / "runs.db")) as store:
        when = datetime(2026, 1, 1, tzinfo=UTC)
        mixed = combined(stamped(1, 1, "ninja", range_unknown=True), stamped(1, None, "none"))
        run = Run(1, "MapA", 1, when, when, loot={"first": mixed}, league="A", league_confirmed=True)
        store.save(run)
        desk = Desk(store, {("A", "first"): 1}, run)
        older = OlderMaps(desk.payloads.record)
        older.show(store.history_rows(), desk._confidence_marks())
        [row] = older.payload(desk.payloads.items)["loot"]
        assert (row["total"], row["unpriced"], row["firm_divine"]) == (1, 1, 0)
        assert row["price_reasons"] == ["range_unknown"]

        desk.action("price_confirm", "first", 1)
        older.show(store.history_rows(), desk._confidence_marks())
        [row] = older.payload(desk.payloads.items)["loot"]
        assert (row["total"], row["unpriced"], row["firm_divine"]) == (1, 1, 1)


def test_historical_amount_and_forged_source_cannot_confirm_current_quote(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    try:
        run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
        run.loot = {"first": combined(uncertain(2), uncertain(3))}
        market = {("A", "first"): 3}
        desk = Desk(store, market, run)
        for unit, source in [(2, "ninja"), (3, "community")]:
            desk.action("price_confirm", "first", unit, source=source, market=3)
            assert desk.messages[-1]["type"] == "error"
        desk.action("price_confirm", "first", 3, source="ninja", market=3)
        assert desk.messages[-1]["type"] == "price_reliability"
        desk.action("price_unconfirm", "first", 3)
        market["A", "first"] = stamped(1, 3, "ninja").lots[0]
        desk.action("price_confirm", "first", 3, source="ninja")
        assert desk.messages[-1]["type"] == "error"
    finally:
        store.close()


def test_lapse_under_database_lock_cannot_revive_after_restart_and_revert(tmp_path):
    path = tmp_path / "runs.db"
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
    run.loot = {"first": uncertain(2)}
    market = {("A", "first"): 2}
    store = RunStore(path)
    try:
        desk = Desk(store, market, run)
        desk.action("price_confirm", "first", 2, source="ninja", market=2)
        assert desk.payloads.price_reliability.listed()
        store.db.execute("PRAGMA busy_timeout=0")
        locker = sqlite3.connect(path)
        try:
            locker.execute("BEGIN IMMEDIATE")
            market["A", "first"] = 3
            try:
                desk.payloads.price_reliability.observe("A")
            except sqlite3.OperationalError:
                pass  # Even if cleanup cannot write to the main database, this quote has lapsed.
            assert not desk.payloads.price_reliability.listed()
        finally:
            locker.close()
    finally:
        store.close()
    market["A", "first"] = 2
    reopened = RunStore(path)
    try:
        desk = Desk(reopened, market, run)
        desk.payloads.price_reliability.observe("A")
        assert not desk.payloads.price_reliability.listed()
    finally:
        reopened.close()


@pytest.mark.parametrize("changed", [{"unit": 3}, {"source": "ninja"}])
def test_effective_community_value_and_source_lapse_but_conversion_does_not(tmp_path, changed):
    store = RunStore(tmp_path / "runs.db")
    try:
        run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
        run.loot = {"first": stamped(1, 2, "community", rate=400, range_unknown=True)}
        original = run.loot["first"].lots[0]
        market = {("A", "first"): original}
        desk = Desk(store, market, run)
        desk.action("price_confirm", "first", 2, source="community")
        assert desk.payloads.price_reliability.listed()[0]["source"] == "community"
        market["A", "first"] = replace(original, rate=600)
        desk.payloads.price_reliability.observe("A")
        assert desk.payloads.price_reliability.listed()
        market["A", "first"] = replace(original, **changed)
        desk.payloads.price_reliability.observe("A")
        assert not desk.payloads.price_reliability.listed()
    finally:
        store.close()


def test_current_uncertain_quote_can_be_confirmed_without_a_visible_run(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    try:
        when = datetime(2026, 1, 1, tzinfo=UTC)
        visible = Run(1, "MapA", 7, when, league="A", league_confirmed=True)
        hidden = Run(2, "MapB", 9, when, when, loot={"first": uncertain(2)}, league="A", league_confirmed=True)
        store.save(hidden)
        desk = Desk(store, {("A", "first"): 2}, visible)
        quote = {"item_id": "first", "unit": 2, "league": "A", "source": "ninja"}

        desk._dispatch("price_confirm", {**quote, "started_at": when.isoformat(), "seed": hidden.seed})
        assert desk.messages[-1]["type"] == "error"
        assert not desk.payloads.price_reliability.listed()

        desk._dispatch("price_confirm", quote)
        assert desk.messages[-1]["type"] == "price_reliability"
    finally:
        store.close()


def test_reopening_rearms_confirmation_before_it_can_be_used(tmp_path):
    path = tmp_path / "runs.db"
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC), league="A", league_confirmed=True)
    scope = "A", "first"
    market = {scope: 2}
    initial = RunStore(path)
    try:
        desk = Desk(initial, market, run)
        desk.action("price_confirm", "first", 2)
        assert desk.messages[-1]["type"] == "price_reliability"
    finally:
        initial.close()

    reopened = RunStore(path)
    try:
        service = Desk(reopened, market, run).payloads.price_reliability
        assert service.confirmed(*scope) == ("ninja", 2)
    finally:
        reopened.db.close()  # The process died without recording a clean shutdown.

    later = RunStore(path)
    try:
        assert Desk(later, market, run).payloads.price_reliability.confirmed(*scope) is None
    finally:
        later.close()


@pytest.mark.parametrize("replacement", [None, 3])
def test_missing_quote_suspends_confirmation_across_restart_until_same_key_returns(tmp_path, replacement):
    path = tmp_path / "runs.db"
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC),
              loot={"first": uncertain(2)}, league="A", league_confirmed=True)
    scope = "A", "first"
    market = {scope: 2}
    store = RunStore(path)
    try:
        desk = Desk(store, market, run)
        desk.action("price_confirm", "first", 2)
        assert desk.payloads.price_reliability.confirmed(*scope) == ("ninja", 2)
        market[scope] = None
        desk.payloads.price_reliability.observe("A")
        assert desk.payloads.price_reliability.confirmed(*scope) is None
        assert desk.payloads.price_reliability.listed()[0]["active"] is False
        row = desk.payloads.run(run, 0, False)["loot"][0]
        assert row["reason"] == "range_unknown"
        assert row["price_reliability"][0]["confirmed"] is True  # Still offers Undo.
        assert row["price_reliability"][0]["active"] is False
    finally:
        store.close()

    reopened = RunStore(path)
    try:
        service = Desk(reopened, market, run).payloads.price_reliability
        assert service.listed()[0]["active"] is False
        if replacement is not None:
            market[scope] = replacement
            service.observe("A")
        market[scope] = 2
        service.observe("A")
        assert service.confirmed(*scope) == (("ninja", 2) if replacement is None else None)
    finally:
        reopened.close()


def test_lapse_survives_restart_even_if_legacy_sidecar_cannot_be_written(tmp_path, monkeypatch):
    from truediv import price_reliability

    path = tmp_path / "runs.db"
    store = RunStore(path)
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC),
              loot={"first": uncertain(2)}, league="A", league_confirmed=True)
    scope = "A", "first"
    market = {scope: 2}
    desk = Desk(store, market, run)
    desk.action("price_confirm", "first", 2)
    assert desk.payloads.price_reliability.confirmed(*scope) == ("ninja", 2)

    def unwritable(*args):
        raise OSError("legacy sidecar is unwritable")

    monkeypatch.setattr(price_reliability, "write_atomic", unwritable, raising=False)
    market[scope] = 3
    try:
        desk.payloads.price_reliability.observe("A")
        state = store.db.execute("SELECT unit, observed_source, observed_unit, observation_open FROM price_confirmations").fetchone()
        assert state == ("2.0", "ninja", "3.0", 0)
    except OSError:
        pass
    finally:
        store.db.close()  # Simulate interruption before any shutdown cleanup.

    market[scope] = 2
    reopened = RunStore(path)
    try:
        service = Desk(reopened, market, run).payloads.price_reliability
        service.observe("A")
        assert service.confirmed(*scope) is None
    finally:
        reopened.close()


@pytest.mark.parametrize("interrupted", [True, False])
def test_failed_sqlite_lapse_rolls_back_but_cannot_restore_trust_after_interruption(tmp_path, interrupted):
    path = tmp_path / "runs.db"
    store = RunStore(path)
    run = Run(1, "MapA", 7, datetime(2026, 1, 1, tzinfo=UTC),
              loot={"first": uncertain(2), "second": uncertain(5)}, league="A", league_confirmed=True)
    scope, other = ("A", "first"), ("A", "second")
    market = {scope: 2, other: 5}
    desk = Desk(store, market, run)
    desk.action("price_confirm", "first", 2)
    desk.action("price_confirm", "second", 5)
    service = desk.payloads.price_reliability
    assert service.confirmed(*scope) == ("ninja", 2)
    assert service.confirmed(*other) == ("ninja", 5)
    before = store.db.execute("SELECT * FROM price_confirmations ORDER BY item_id").fetchall()
    try:
        store.db.execute("""CREATE TRIGGER fail_observation BEFORE UPDATE OF observed_source, observed_unit
            ON price_confirmations WHEN OLD.item_id='second' BEGIN SELECT RAISE(ABORT, 'synthetic write error'); END""")
        market[scope] = 3
        market[other] = 6
        with pytest.raises(sqlite3.IntegrityError, match="synthetic write error"):
            service.observe("A")
        assert not store.db.in_transaction
        assert store.db.execute("SELECT * FROM price_confirmations ORDER BY item_id").fetchall() == before
        market[scope] = 2
        market[other] = 5
        assert service.confirmed(*scope) is None
        assert service.confirmed(*other) is None
    finally:
        if interrupted:
            store.db.close()
        else:
            store.close()  # A failed checkpoint still releases the database for restore or shutdown.

    reopened = RunStore(path)
    try:
        assert not Desk(reopened, market, run).payloads.price_reliability.listed()
    finally:
        reopened.close()
