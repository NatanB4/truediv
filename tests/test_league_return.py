"""League selected or changed with a map return still unread (F2).

First selection (none → A): the map was run without a league and the return is from the same character.
It is read after selection. Quantities are kept unpriced (the map had no league and A's quotes are already active),
and profit is "?" because prices are missing, excluded from Div/h, and never 0. The map closes after the read.

Switch (A → B): switching league changes character, and the inventory read afterward may belong to someone else.
Behavior is unchanged: the entry is flagged without loot, and the read only becomes the new league's baseline.
"""

from datetime import timedelta
import json
import sqlite3

import numpy as np
import pytest

from test_db_locked import Lock, errors, watched

from test_late_read import GH, GW, _engine_at_the_return
from test_league import ALDUR, CHAOS, HIDEOUT, RITES, T0, LeagueEngine, serve, unconfirmed
from truediv.contracts import SnapshotResult
from truediv.engine_guard import COMMAND_BUSY
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def out_of_the_map(engine, seed=2):
    """Enter the map and return to the Hideout without a return read yet (capture did not arrive)."""
    engine.enter(seed)
    engine.clock += timedelta(minutes=5)
    engine.tracker.feed(AreaGenerated(engine.clock, HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(engine.clock, HIDEOUT, 1))
    assert engine.tracker.pending


def new_prices(engine):
    """The new league's download is applied before the return. Its price is available and must not apply to the map."""
    engine.download()
    assert engine.catalog.get("chaos").value_divine == CHAOS[engine.league.choice.id]


def assert_kept_without_price(run, quantity):
    assert run.missing_segments == 0  # the entry was read
    assert run.loot["chaos"].quantity == quantity
    assert [lot.unit for lot in run.loot["chaos"].lots] == [None]  # unpriced, neither 0 nor the selected league's quote
    assert run.loot["chaos"].unpriced == quantity


# Both cases
def test_first_choice_with_the_return_still_unread_keeps_the_loot_without_price(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    assert engine.league.choice.id is None
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    new_prices(engine)
    loot = engine.read(chaos=14)
    engine._persist()
    run = engine.tracker.runs[0]
    assert loot["chaos"].quantity == 4 and loot["chaos"].lots[0].unit is None and run.league is None
    assert_kept_without_price(run, 4)
    assert run.ended_at == engine.clock and engine.tracker.current is None  # once the return is read, the league-less map closes
    assert engine.rows("league, missing_segments") == [(None, 0)]
    stored = json.loads(engine.rows("quotes_json")[0][0])["chaos"]
    assert [lot.get("u") for lot in stored] == [None]

    # UI and Div/h: "?" for missing price, never firm 0 profit, and exclude the map from the rate.
    shown = engine._with_quality(engine.payloads.run(run, 0.0, False))
    assert shown["confidence"]["level"] == "unknown"
    assert "mostly_unpriced" in [reason["code"] for reason in shown["confidence"]["reasons"]]
    stats = engine.tracker.session_stats(engine.clock)
    assert stats["coverage"]["counted"] == 0 and stats["coverage"]["left_out"] == 1
    assert stats["rate_map"] is None and stats["rate_real"] is None

    # The next entry is in the chosen league, with the baseline left by the return and Aldur's price.
    engine.enter(2)
    assert engine.leave(chaos=16)["chaos"].lots[0].unit == CHAOS[ALDUR]
    assert engine.tracker.runs[1].league == ALDUR


def test_change_with_the_return_still_unread_marks_the_entry_as_before(tmp_path, server):
    """A → B: the inventory read after switching may belong to a different character. Flag the entry without loot
    (prior behavior chosen by the owner), and use the read as the new league's baseline, without Aldur's quotes."""
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"chaos": 10}, {"chaos": 20})
    engine.read(chaos=20)
    out_of_the_map(engine)
    engine._return_image = "imagem da volta parcial"
    engine.send(cmd="league_set", league=RITES)
    assert engine._return_image is None and engine.tracker.current is None and not engine.tracker.pending
    new_prices(engine)
    assert engine.read(chaos=25) is None
    engine._persist()
    second = engine.tracker.runs[1]
    assert second.league == ALDUR and second.missing_segments == 1 and second.loot == {}
    assert engine.tracker.last_inventory["chaos"].lots[0].unit == CHAOS[RITES]
    assert engine.rows("league, missing_segments") == [(ALDUR, 0), (ALDUR, 1)]


def test_confirming_the_same_league_with_the_return_still_unread_keeps_the_loot_priced(tmp_path, server):
    """Control: confirming the active league changes nothing, and a later return is read using that league's quotes."""
    engine = unconfirmed(tmp_path)
    engine.download()
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    engine.read(chaos=14)
    engine._persist()
    [run] = engine.tracker.runs
    assert run.missing_segments == 0 and run.loot["chaos"].quantity == 4
    assert [lot.unit for lot in run.loot["chaos"].lots] == [CHAOS[ALDUR]]
    assert run.ended_at is None  # confirming closes nothing
    assert engine.rows("league, league_confirmed, missing_segments") == [(ALDUR, 1, 0)]


def test_reentering_the_map_after_the_first_choice_does_not_add_to_the_map_without_league(tmp_path, server):
    """Without a return read, the next entry into the same map closes the pending entry as flagged, as without selection."""
    engine = LeagueEngine(tmp_path)
    engine.read(chaos=10)
    out_of_the_map(engine, 1)
    engine.send(cmd="league_set", league=ALDUR)
    engine.enter(1)  # returned to the map before the return read
    run = engine.tracker.runs[0]
    assert run.missing_segments == 1 and run.loot == {}


# Real engine: late return, locked database, new session
def real_engine(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))  # baseline of 10 chaos, MapPit, back to the Hideout
    assert engine.league.choice.id is None and engine.tracker.pending
    engine.league.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], T0)
    return engine


def choose(engine, league=ALDUR):
    engine.sent.clear()
    engine.commands.put({"cmd": "league_set", "league": league})
    engine._handle_commands()


def read_the_return(engine, chaos=14):
    engine._snapshot(SnapshotResult(), "volta", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8),
                     Assessment(Quality.COMPLETE), inventory={"chaos": Stack(chaos, 0.1)})


def saved(engine):
    """(session, league, loot, quotes, flagged entries, closed?) for each saved map."""
    db = sqlite3.connect(engine.store.path)
    try:
        rows = db.execute("SELECT session_id, league, loot_json, quotes_json, missing_segments, ended_at IS NOT NULL "
                          "FROM runs ORDER BY started_at").fetchall()
    finally:
        db.close()
    return [(session, league, {k: v[0] for k, v in json.loads(loot).items()},
             [lot.get("u") for lots in json.loads(quotes or "{}").values() for lot in lots], missing, bool(closed))
            for session, league, loot, quotes, missing, closed in rows]


def test_return_that_arrives_after_the_first_choice_is_read_with_its_partial_image_kept(tmp_path):
    engine = real_engine(tmp_path)
    engine.tracker.return_failed(T0, "inventory_closed")  # capture failed: return awaits a full read
    engine._return_image = image = object()  # the partial return image is its evidence and goes along with it
    choose(engine)
    assert engine.league.choice.id == ALDUR and engine._return_image is image and engine.tracker.pending
    engine._return_image = None
    read_the_return(engine)
    assert saved(engine) == [(engine.session_id, None, {"chaos": 4}, [None], 0, True)]
    assert any(message.get("type") == "loot_revelation" for message in engine.sent)
    engine.store.close()


def test_first_choice_with_the_database_locked_changes_nothing_and_the_return_is_read_later(tmp_path):
    engine = real_engine(tmp_path)
    lock = Lock(tmp_path)
    tracker = engine.tracker
    choose(engine)
    assert errors(engine) == [COMMAND_BUSY]  # rejected before touching anything: nothing changes, even in memory
    assert engine.league.choice.id is None and engine.tracker is tracker and tracker.pending
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    choose(engine)
    assert errors(engine) == [] and engine.league.choice.id == ALDUR and engine.tracker.pending
    assert engine.store.setting("league") == ALDUR  # the selection is in the database as well as in memory
    lock = Lock(tmp_path)  # the return arrives while the database is locked again: it waits in memory, and the database does not report less
    read_the_return(engine)
    assert engine.tracker.runs[0].loot["chaos"].quantity == 4
    assert engine._unsaved  # the map waits for the database in memory, with what was read
    lock.release()
    engine.now += DB_RETRY_SECONDS + 1
    engine._retry_writes()
    assert saved(engine) == [(engine.session_id, None, {"chaos": 4}, [None], 0, True)]
    engine.store.close()


def test_new_session_before_the_return_closes_the_map_marked_and_nothing_enters_the_new_one(tmp_path):
    engine = real_engine(tmp_path)
    old = engine.session_id
    choose(engine)
    engine.commands.put({"cmd": "session_new"})
    engine._handle_commands()
    assert engine.session_id != old and not engine.tracker.pending
    read_the_return(engine)
    assert engine.tracker.runs == [] and engine.tracker.last_inventory["chaos"].quantity == 14  # only the baseline
    assert saved(engine) == [(old, None, {}, [], 1, True)]
    engine.store.close()
