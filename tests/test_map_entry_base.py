"""Follow the Hideout baseline through Client.txt to the first map's return."""

from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from test_engine_capture import A, B, READY, _Clock, _Desktop
from test_late_read import IN_HIDEOUT, IN_MAP
from test_passive_base import CLOSED, show
from test_return_view import frame as inventory_frame
from truediv import engine_capture
from truediv.capture import Capture, Outcome
from truediv.contracts import SnapshotResult
from truediv.engine import Engine
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack


def append_area(path, at, lines):
    with path.open("a", encoding="utf-8") as stream:
        for line in lines:
            stream.write(f"{at:%Y/%m/%d %H:%M:%S} 1 abc [DEBUG Client 42] {line}\n")


@pytest.mark.parametrize("transition", ["direto", "tooltip_ao_sair", "area_gerada_sem_carregar", "fade_ao_fechar"])
def test_first_map_keeps_the_hideout_base(tmp_path, monkeypatch, transition):
    client = tmp_path / "Client.txt"
    now = datetime.now().astimezone()
    append_area(client, now - timedelta(minutes=2), IN_HIDEOUT)
    messages = []
    engine = Engine(client, tmp_path / "cache", tmp_path / "live", tmp_path / "runs.db", messages.append,
                    offline=True, env_league="Test League")
    with closing(engine.store):
        engine.league.set_available([{"id": "Test League", "name": "Test League"}], now)
        engine._choose_league("Test League", False)
        engine.clock, engine.desktop = _Clock(), _Desktop()
        monkeypatch.setattr(engine_capture.time, "monotonic", engine.clock)
        monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: frame is not CLOSED)
        monkeypatch.setattr(engine_capture, "art_report", lambda frame: READY)
        monkeypatch.setattr(engine_capture, "save_capture", lambda *args: None)
        read_at = now - timedelta(minutes=2)
        monkeypatch.setattr(engine_capture, "_now", lambda: read_at)
        monkeypatch.setattr(engine, "_assess", lambda *_: Assessment(Quality.COMPLETE))
        monkeypatch.setattr(engine, "_read_grid", lambda frame: (
            SnapshotResult(), {"divine": Stack(5 if frame is B else 2, 1.0)}, 1.0))
        monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.CAPTURED, B))

        # Given that the first full Hideout read showed 2 divines.
        base = inventory_frame(items=[(0, 0), (0, 1), (2, 0)]) if transition == "fade_ao_fechar" else A
        show(engine, base, 0.5)
        before = messages[-1]["capture"]
        assert before["phase"] == "base" and before["reason"] is None
        base_id = engine.tracker._last_ref

        # When the player enters, a tooltip may appear over an empty cell.
        if transition == "tooltip_ao_sair":
            frame = A.copy()
            frame[:10, 20:30] = np.tile(np.array([25, 65], np.uint8), 50).reshape(10, 10, 1)
            show(engine, frame, 0.1)
        if transition == "fade_ao_fechar":
            partial = SimpleNamespace(ready=False, missing=((0, 0), (0, 1), (2, 0)))
            monkeypatch.setattr(engine_capture, "art_report", lambda _: partial)
            # Two nearly identical frames still show the grid, but the artwork is already fading.
            for opacity in (0.45, 0.44):
                fading = np.rint(5 + (base.astype(float) - 5) * opacity).astype(np.uint8)
                show(engine, fading, 0.15)
            show(engine, CLOSED, 0.2)
            assert engine.tracker.last_inventory_fresh, messages[-1]["capture"]
        if transition == "area_gerada_sem_carregar":
            append_area(client, now - timedelta(seconds=61), ['Generating level 65 area "SyntheticRoom" with seed 8'])
            engine.tail.poll()
            engine._feed_log()
        entered = now - timedelta(minutes=1)
        append_area(client, entered, IN_MAP[:1])
        engine.tail.poll()
        engine._feed_log()
        engine.publish(force=True)
        loading = messages[-1]
        assert loading["location"] == "loading" and loading["capture"]["reason"] is None
        assert loading["capture"]["base_at"] == before["base_at"]
        append_area(client, entered, IN_MAP[1:])
        assert engine.tail.poll() is None
        engine._feed_log()
        engine.publish(force=True)

        # Then the applied baseline matches the overlay, and the return counts only the difference.
        state = messages[-1]
        assert state["location"] == "map" and state["capture"]["phase"] == "map"
        assert state["capture"]["reason"] is None
        assert state["capture"]["base_at"] == before["base_at"]
        assert engine.tracker.entry_base_ref == base_id
        append_area(client, now, IN_HIDEOUT)
        arrival = engine.tail.poll()
        assert arrival is not None
        engine._feed_log(save=False)
        read_at = now
        engine._on_arrival(arrival, engine.desktop)
        state = messages[-1]
        assert state["location"] == "hideout" and state["capture"]["phase"] == "done"
        assert state["current"]["state"] == "confirmed" and state["current"]["profit_divine"] == 3.0
        run = engine.tracker.current
        entry, = engine.quality.entries((run.started_at.isoformat(), run.seed))
        assert entry.base_read_id == base_id and run.missing_segments == 0


@pytest.mark.parametrize("lost_base", [False, True], ids=["sem_primeira_leitura", "base_perdida"])
def test_first_map_without_a_base_warns_immediately_and_the_return_is_the_next_base(tmp_path, lost_base):
    client = tmp_path / "Client.txt"
    now = datetime.now().astimezone()
    append_area(client, now - timedelta(minutes=2), IN_HIDEOUT)
    messages = []
    engine = Engine(client, tmp_path / "cache", tmp_path / "live", tmp_path / "runs.db", messages.append, offline=True)
    with closing(engine.store):
        if lost_base:
            engine._snapshot(SnapshotResult(), "passiva", {"divine": Stack(2, 1.0)}, 1.0)
            assert messages[-1]["capture"]["phase"] == "base"
            engine._base_dirty("close_jump")
        engine.publish(force=True)
        state = messages[-1]
        assert state["location"] == "hideout" and state["capture"]["reason"] == "no_base"
        assert state["capture"].get("base_lost", False) is lost_base
        append_area(client, now - timedelta(minutes=1), IN_MAP)
        engine.tail.poll()
        engine._feed_log()
        engine.publish(force=True)
        capture = messages[-1]["capture"]
        assert (capture["phase"], capture["reason"], capture["base_at"]) == ("map", "no_base", None)
        assert not capture.get("base_lost")

        append_area(client, now, IN_HIDEOUT)
        assert engine.tail.poll() is not None
        engine._feed_log(save=False)
        engine._snapshot(SnapshotResult(), "volta", {"divine": Stack(5, 1.0)}, 1.0)
        state = messages[-1]
        assert (state["capture"]["phase"], state["capture"]["reason"]) == ("base", "no_base")
        assert not state["capture"].get("base_lost")
        assert engine.tracker.last_inventory_fresh
        assert engine.tracker.current.missing_segments == 1 and not engine.tracker.current.loot


def test_after_unclassified_area_the_passive_read_is_only_the_next_baseline(tmp_path):
    client = tmp_path / "Client.txt"
    now = datetime.now().astimezone()
    append_area(client, now - timedelta(minutes=4), IN_HIDEOUT)
    messages = []
    engine = Engine(client, tmp_path / "cache", tmp_path / "live", tmp_path / "runs.db", messages.append, offline=True)
    with closing(engine.store):
        before = {"divine": Stack(2, 1.0), "chaos": Stack(4, 0.1)}
        after = {"divine": Stack(5, 1.0), "chaos": Stack(4, 0.1)}
        base_at = now - timedelta(minutes=3)
        base_id = engine.quality.add_read(base_at, "passiva", engine.session_id, before)
        engine.tracker.snapshot(before, base_at, ref=base_id)
        detour = ['Generating level 79 area "EndgameCitadelOnFire" with seed 8',
                  "[SCENE] Set Source [Citadel]", "[LOADING SCREEN] (Citadel) Duration = 1 seconds"]
        for minutes_ago, lines in ((2, IN_MAP), (1, detour), (0, IN_HIDEOUT)):
            append_area(client, now - timedelta(minutes=minutes_ago), lines)
            assert engine.tail.poll() is None
            engine._feed_log()
        run = engine.tracker.current
        assert run is not None and engine.tracker.pending
        engine._snapshot(SnapshotResult(), "passiva", after, 1.0, frame=B, quality=Assessment(Quality.COMPLETE))

        key = (run.started_at.isoformat(), run.seed)
        with pytest.raises(ValueError) as error:
            engine._q_run_base_set({"started_at": key[0], "seed": key[1], "entry": 1, "read_id": base_id})
        assert error.value.args[0].fields["code"] == "engine.quality.entry_read_missing"
        assert engine.quality.entries(key) == []
        assert engine.quality.run_state(key) == ({}, 1, [])
        assert messages[-1]["current"]["state"] == "partial"
        assert messages[-1]["capture"]["reason"] == "unclassified_transition"

        read_id = engine.tracker._last_ref
        _, inventory = engine.quality.read_inventory(read_id)
        assert {item: stack.quantity for item, stack in inventory.items()} == {"divine": 5, "chaos": 4}
        assert engine.tracker.last_inventory_fresh
        next_map = [IN_MAP[0].replace("240446755", "9"), *IN_MAP[1:]]
        append_area(client, now, next_map)
        assert engine.tail.poll() is None
        engine._feed_log()
        assert engine.tracker.entry_base_ref == read_id
