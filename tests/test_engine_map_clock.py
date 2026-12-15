"""Map time through the real loop, with Client.txt, clock, and PID controlled."""

from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from test_game_access import System
from test_log_clock import HOME, PIT, World
from truediv import engine, engine_health, engine_loop, engine_quality, game_access
from truediv.log_watcher import ClientTail
from truediv.runs import Stack


class EndTick(Exception):
    pass


@pytest.fixture
def game(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.pid, world.alive = 34116, True

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return world.wall.astimezone(tz)

    def end_tick(_):
        raise EndTick

    monkeypatch.setattr(engine, "datetime", Clock)
    monkeypatch.setattr(engine_loop, "datetime", Clock)
    monkeypatch.setattr(engine_quality, "datetime", Clock)
    monkeypatch.setattr(engine, "time", SimpleNamespace(sleep=end_tick))
    monkeypatch.setattr(engine, "ClientTail", lambda path, **options: ClientTail(path, lambda: world.wall, lambda: world.mono, **options))
    monkeypatch.setattr(engine, "Health", lambda tail, offline: engine_health.Health(
        tail, offline, alive=lambda pid: world.alive and pid == world.pid, clock=lambda: world.mono))
    desktop = SimpleNamespace(focused_window=lambda _: None)

    def start():
        motor = engine.Engine(world.path, tmp_path / "cache", tmp_path / "live", tmp_path / "runs.db",
                              lambda _: None, offline=True)
        world.engine = motor

    def append(lines):
        with world.path.open("a", encoding="utf-8") as stream:
            stream.write(lines.replace("[DEBUG Client 34116]", f"[DEBUG Client {world.pid}]"))

    def tick(seconds=0, lines=""):
        world.wait(seconds=seconds, poll=False)
        if lines:
            append(lines)
        with pytest.raises(EndTick):
            world.engine.run(desktop)

    def quit():
        world.engine.commands.put({"cmd": "quit"})
        world.engine.run(desktop)

    world.start, world.append, world.tick, world.quit = start, append, tick, quit
    start()
    yield world
    world.engine.store.close()


def saved_runs(world):
    return [(seed, seconds, missing, json.loads(loot)) for seed, seconds, missing, loot in
            world.engine.store.db.execute("SELECT seed, map_seconds, missing_segments, loot_json FROM runs ORDER BY rowid")]


@pytest.mark.parametrize("observe_exit", [True, False], ids=["pid-gone", "pid-replaced-between-polls"])
def test_game_exit_stops_map_and_discards_the_inventory_base(game, observe_exit):
    game.tick(lines=game.area(HOME))
    game.engine.tracker.snapshot({"divine": Stack(2, 1.0)}, game.wall)
    game.tick(lines=game.area(PIT))
    game.wait(seconds=300, poll=False)
    game.alive = False
    with game.path.open("a", encoding="utf-8") as stream:
        stream.write(game.line("Abnormal disconnect: Disconnected from the server."))
    if observe_exit:
        game.tick()
        assert saved_runs(game) == [(7, 300, 1, {})]
        game.tick(600)
        assert game.engine.tracker.location.value == "unknown"
    else:
        game.wait(seconds=600, poll=False)
    game.pid += 1
    game.alive = True
    game.tick(lines=game.area(HOME))
    assert game.engine.tracker.snapshot({"divine": Stack(10, 1.0)}, game.wall) is None
    game.tick(lines=game.area(("MapCrypt", 8, "Crypt")))
    assert saved_runs(game) == [(7, 300, 1, {}), (8, 0, 0, {})]


@pytest.mark.parametrize("exit_mode", ["pid-gone", "log-reset"])
@pytest.mark.parametrize("reentry", ["direct", "hideout", "other-area", "aborted-area", "new-seed", "expired"])
def test_only_a_direct_same_instance_restart_recovers_entry_loot(game, exit_mode, reentry):
    game.tick(lines=game.area(HOME))
    base_at = game.wall
    game.engine.tracker.snapshot({"divine": Stack(2, 1.0)}, base_at, ref="entry-reading")
    game.tick(lines=game.area(PIT))
    game.tick(10, game.line("Abnormal disconnect: Disconnected from the server.", at=game.wall))
    if exit_mode == "pid-gone":
        game.alive = False
        game.tick()
    else:
        game.path.write_text("", encoding="utf-8")
    game.pid += 1
    game.alive = True
    delay = 31 * 60 if reentry == "expired" else 32
    game.wait(seconds=delay, poll=False)
    game.tick(lines=game.line("Connected to example.login.pathofexile2.com in 40ms.")
              + game.line("[SCENE] Set Source [CharacterSelect]"))
    if reentry == "hideout":
        game.tick(lines=game.area(HOME))
    elif reentry == "other-area":
        game.tick(lines=game.area(("MapCrypt", 8, "Crypt")))
    elif reentry == "aborted-area":
        game.tick(lines=game.line('Generating level 79 area "MapCrypt" with seed 8'))
    game.tick(lines=game.area((PIT[0], 9, PIT[2]) if reentry == "new-seed" else PIT))
    tracker = game.engine.tracker
    game.tick(lines=game.area(HOME))
    loot = tracker.snapshot({"divine": Stack(5, 1.0)}, game.wall)
    with game.engine.capture_log_path.open(encoding="utf-8") as log:
        records = [json.loads(line) for line in log]
    restored = [record for record in records if record.get("event") == "base_restored"]
    if reentry == "direct":
        assert loot == {"divine": Stack(3, 1.0)}
        assert tracker.current.missing_segments == 0
        assert tracker.entry_base_at == base_at and tracker.entry_base_ref == "entry-reading"
        assert [set(record) for record in restored] == [{"logged_at", "event"}]
    else:
        assert loot is None
        assert tracker.runs[0].missing_segments >= 1
        assert not restored


@pytest.mark.parametrize("reentered", [False, True], ids=["first-entry", "reentry-and-loading"])
def test_engine_restart_recovers_the_open_map_clock(game, reentered):
    game.tick(lines=game.area(PIT))
    if reentered:
        game.wait(seconds=100, poll=False)
        game.tick(lines=game.area(HOME))
        game.wait(seconds=60, poll=False)
        game.tick(lines=game.area(PIT))
        game.wait(seconds=40, poll=False)
        game.tick(lines=game.line('Generating level 79 area "MapPit" with seed 7'))
        game.wait(seconds=10, poll=False)
        game.tick(lines=game.line("[SCENE] Set Source [Pit]") + game.line("[LOADING SCREEN] (Pit) Duration = 10 seconds"))
    game.wait(seconds=300 if not reentered else 90, poll=False)
    game.engine.store.close()  # engine crash without a session close
    game.start()

    game.wait(seconds=300, poll=False)
    game.tick(lines=game.area(HOME))
    assert game.engine.tracker.snapshot({"divine": Stack(5, 1.0)}, game.wall) is None
    game.tick(lines=game.area(("MapCrypt", 8, "Crypt")))
    assert saved_runs(game) == [(7, 530 if reentered else 600, 2 if reentered else 1, {}), (8, 0, 0, {})]


@pytest.mark.parametrize("reused_pid", [False, True], ids=["dead-pid", "reused-pid"])
def test_late_engine_restart_with_dead_pid_closes_map_at_last_log_line(game, monkeypatch, reused_pid):
    game.tick(lines=game.area(PIT))
    game.wait(seconds=360, poll=False)
    game.append(game.line("Abnormal disconnect: Disconnected from the server."))
    ended = game.wall
    game.engine.store.close()
    game.alive = False
    game.wait(seconds=3 * 3600, poll=False)
    if reused_pid:
        monkeypatch.setattr(engine, "Health", engine_health.Health)
        monkeypatch.setattr(game_access, "_windows", lambda: System(created_at=game.wall))
    game.start()

    live = game.engine.tracker.map_seconds_now(game.wall)
    game.quit()
    assert saved_runs(game) == [(7, 360, 1, {})]
    assert game.engine.tracker.location.value == "unknown" and live == 0
    assert game.engine.store.db.execute("SELECT ended_at FROM runs").fetchone() == (ended.isoformat(),)


def test_engine_restart_with_new_game_pid_cannot_credit_old_entry(game):
    game.tick(lines=game.area(HOME))
    game.engine.tracker.snapshot({"divine": Stack(2, 1.0)}, game.wall)
    game.tick(lines=game.area(PIT))
    game.wait(seconds=300, poll=False)
    game.engine.store.close()

    game.pid += 1
    game.append(game.area(HOME))
    game.start()
    assert game.engine.tracker.snapshot({"divine": Stack(10, 1.0)}, game.wall) is None
    game.tick(60)
    game.tick(lines=game.area(("MapCrypt", 8, "Crypt")))
    game.wait(seconds=300, poll=False)
    game.tick(lines=game.area(HOME))
    game.engine.tracker.snapshot({"divine": Stack(12, 1.0)}, game.wall)
    game.quit()
    assert saved_runs(game) == [(7, 0, 1, {}), (8, 300, 0, {"divine": [2, 1.0]})]
