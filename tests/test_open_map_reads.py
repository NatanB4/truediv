"""Mapa que ficou aberto com uma leitura ilegível: ao abrir o app ele nunca é confirmado nem firme, e nada gravado muda.
A marca nasce na leitura da linha (`SessionStore.runs`), não de um conserto no banco."""

from datetime import timedelta
import json
import sqlite3
import sys

import pytest

from history_world import HIDEOUT, NOW, World, freeze
from test_bad_reads import key_of, played, stored
from test_engine_resilience import _engine
from test_run_damage import ask
from truediv import sessions
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import unread
from truediv.quotes import Stack

SHORT = ["[]", "[10]"]
WRONG = ['{"0": 10}', "7", "null", '"10"', '["10", 1.0]', "[true, 1.0]", '[10, "1"]', "[10, true]", "[10, null]",
         "[10, Infinity]", "[10, -1.0]", "[NaN, 1.0]"]
COLUMNS = ["inventory_json", "loot_json", "manual_loot_json"]
CASES = [(pile, column) for pile in SHORT for column in COLUMNS] + [(pile, "inventory_json") for pile in WRONG]
HEALTHY = ['{"divine": [10, 1.0]}', '{"divine": [10, 0.0]}', '{"divine": [10, 1]}', "{}"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def opened(world: World, second: bool):
    """Mapa aberto, sem célula a conferir (ela mascara o selo); com `second`, a reentrada ficou sem leitura."""
    run = played(world, end=False)
    if second:
        for minutes, area, seed in ((10, "MapPit", 7), (12, HIDEOUT, 1)):
            at = NOW - timedelta(minutes=120 - minutes)
            for event in (AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)):
                world.engine.tracker.feed(event)
        world.engine._persist()
        assert run.entries == 2
    world.engine.store.db.execute("DELETE FROM unknown_cells")
    world.engine.store.db.execute("UPDATE runs SET missing_segments = 0, league_confirmed = 1")
    world.engine.store.db.commit()
    return run


def put(world: World, column: str, text: str) -> None:
    db = world.engine.store.db
    if column == "manual_loot_json":
        db.execute("UPDATE inventory_reads SET manual_read_id = 1 WHERE run_seed = 7")
    db.execute(f"UPDATE inventory_reads SET {column} = ? WHERE run_seed = 7", (text,))
    db.commit()


def reopen(world: World, tmp_path) -> tuple[str, str]:
    world.engine.store.close()
    world.engine = _engine(tmp_path)
    ask(world, cmd="state")
    [row] = [m for m in world.engine.emitted if m["type"] == "state"][-1]["runs"]
    return row["state"], row["confidence"]["level"]


@pytest.mark.parametrize("second", [False, True], ids=["uma entrada", "2a entrada sem leitura"])
@pytest.mark.parametrize("pile,column", CASES)
def test_unreadable_stack_of_the_open_map_is_never_confirmed_nor_firm(world, tmp_path, pile, column, second):
    run = opened(world, second)
    loot = run.loot
    put(world, column, f'{{"chaos": {pile}, "divine": [10, 1.0]}}')
    saved = world.engine.store.db.execute("SELECT * FROM inventory_reads ORDER BY id").fetchall()
    for _ in range(2):
        assert reopen(world, tmp_path) == ("partial", "unknown")
    [found] = world.engine.tracker.runs
    assert found.loot == loot and 1 <= found.missing_segments <= found.entries, "o loot fica; a marca não passa das entradas"
    assert world.engine.store.db.execute("SELECT * FROM inventory_reads ORDER BY id").fetchall() == saved


@pytest.mark.parametrize("pile", SHORT + WRONG)
def test_the_mark_goes_with_the_map_when_the_session_closes(world, tmp_path, pile):
    opened(world, False)
    put(world, "inventory_json", f'{{"divine": {pile}}}')
    reopen(world, tmp_path)
    ask(world, cmd="session_new")
    rows = world.engine.store.db.execute("SELECT ended_at IS NOT NULL, missing_segments > 0 FROM runs").fetchall()
    assert rows == [(1, 1)]


@pytest.mark.parametrize("text", HEALTHY)
@pytest.mark.parametrize("column", COLUMNS)
def test_healthy_reads_keep_the_open_map_as_it_was(world, tmp_path, text, column):
    opened(world, False)
    put(world, column, text)
    assert reopen(world, tmp_path) == ("confirmed", "firm")
    assert world.engine.tracker.runs[0].missing_segments == 0


def test_second_entry_without_a_reading_is_marked_once_as_before(world, tmp_path):
    opened(world, True)
    assert reopen(world, tmp_path) == reopen(world, tmp_path) == ("partial", "unknown")
    assert world.engine.tracker.runs[0].missing_segments == 1


@pytest.mark.parametrize("damage", ["'{{'", "CAST(x'ff' AS TEXT)"])
def test_text_that_is_not_json_marks_the_open_map_too(world, tmp_path, damage):
    opened(world, False)
    world.engine.store.db.execute(f"UPDATE inventory_reads SET inventory_json = {damage} WHERE run_seed = 7")
    world.engine.store.db.commit()
    before = stored(world)
    assert reopen(world, tmp_path) == ("partial", "unknown") and stored(world) == before


def test_closed_map_with_an_unreadable_read_is_not_touched(world, tmp_path):
    opened(world, False)
    ask(world, cmd="session_new")
    put(world, "inventory_json", '{"divine": []}')
    runs = world.engine.sessions.runs(1)
    assert [(r.ended_at is None, r.missing_segments) for r in runs] == [(False, 0)]


def test_map_still_open_and_already_marked_is_not_marked_again(world):
    opened(world, True)
    put(world, "inventory_json", '{"divine": []}')
    world.engine.store.db.execute("UPDATE runs SET missing_segments = 1, ended_at = NULL")
    assert [r.missing_segments for r in world.engine.sessions.runs(1)] == [1]


# Dois mapas na sessão: o 7 (o primeiro) fechado e o 8 aberto, cada um com a sua leitura.
SHORT_READ = '{"divine": []}'


def two_maps(world: World) -> None:
    played(world)
    db = world.engine.store.db
    db.execute("DELETE FROM unknown_cells")
    db.execute("UPDATE runs SET missing_segments = 0, league_confirmed = 1")
    db.commit()


def marks(world: World) -> dict[int, int]:
    return dict(world.engine.store.db.execute("SELECT seed, missing_segments FROM runs").fetchall())


def both(world: World, tmp_path) -> dict[int, tuple[str, str]]:
    """O que a tela mostra de cada mapa ao reabrir."""
    world.engine.store.close()
    world.engine = _engine(tmp_path)
    ask(world, cmd="state")
    rows = [m for m in world.engine.emitted if m["type"] == "state"][-1]["runs"]
    return {row["seed"]: (row["state"], row["confidence"]["level"]) for row in rows}


@pytest.mark.parametrize("bad,expected", [(7, ("confirmed", "firm")), (8, ("partial", "unknown"))])
def test_the_mark_belongs_to_the_map_whose_read_is_damaged(world, tmp_path, bad, expected):
    two_maps(world)
    world.engine.store.db.execute("UPDATE inventory_reads SET inventory_json = ? WHERE run_seed = ?", (SHORT_READ, bad))
    world.engine.store.db.commit()
    assert both(world, tmp_path) == {7: ("confirmed", "firm"), 8: expected}
    ask(world, cmd="session_new")
    assert marks(world) == {7: 0, 8: int(bad == 8)}


@pytest.mark.parametrize("bad", [7, 8])
def test_with_both_maps_open_only_the_damaged_one_is_marked(world, bad):
    two_maps(world)
    db = world.engine.store.db
    db.execute("UPDATE runs SET ended_at = NULL")
    db.execute("UPDATE inventory_reads SET inventory_json = ? WHERE run_seed = ?", (SHORT_READ, bad))
    assert {r.seed: r.missing_segments for r in world.engine.sessions.runs(1)} == {7: int(bad == 7), 8: int(bad == 8)}
    assert marks(world) == {7: 0, 8: 0}, "ler não grava"


@pytest.mark.parametrize("bad", [1, 2, 3])
def test_every_read_of_the_map_is_looked_at(world, bad):
    run, engine = opened(world, False), world.engine
    for entry in (2, 3):
        at = NOW - timedelta(minutes=120 - 10 * entry)
        for step, area, seed in ((0, "MapPit", 7), (4, HIDEOUT, 1)):
            for event in (AreaGenerated, AreaLoaded):
                engine.tracker.feed(event(at + timedelta(minutes=step), area, seed))
        bag = {"divine": Stack(12 + entry, 1.0)}
        ref = engine.quality.add_read(at + timedelta(minutes=5), "volta", engine.session_id, bag)
        engine.tracker.snapshot(bag, at + timedelta(minutes=5), ref=ref)
        engine._after_read(ref)
        engine._persist()
    assert [entry.entry for entry in engine.quality.entries(key_of(run))] == [1, 2, 3]
    assert not unread(engine.store.db, key_of(run))
    engine.store.db.execute("UPDATE inventory_reads SET loot_json = '[' WHERE run_seed = 7 AND entry = ?", (bad,))
    assert unread(engine.store.db, key_of(run))
    assert [r.missing_segments for r in engine.sessions.runs(1)] == [1]


@pytest.mark.parametrize("kind", ["'outra'", "''", "7", "CAST(x'ff' AS TEXT)"])
def test_unknown_base_kind_marks_only_its_map(world, tmp_path, kind):
    two_maps(world)
    world.engine.store.db.execute(f"UPDATE inventory_reads SET base_kind = {kind} WHERE run_seed = 8")
    world.engine.store.db.commit()
    assert both(world, tmp_path) == {7: ("confirmed", "firm"), 8: ("partial", "unknown")}


@pytest.mark.parametrize("column", ["entry", "base_read_id", "manual_read_id", "session_id", "at", "entered_at"])
def test_text_that_is_not_utf8_in_any_column_of_the_read_marks_the_map(world, column):
    two_maps(world)
    world.engine.store.db.execute(f"UPDATE inventory_reads SET {column} = CAST(x'ff' AS TEXT) WHERE run_seed = 8")
    assert [r.missing_segments for r in world.engine.sessions.runs(1)] == [0, 1]


def spilled(world: World, seed: int) -> None:
    """A leitura do mapa cresce até ocupar páginas de estouro do SQLite."""
    db = world.engine.store.db
    [(raw,)] = db.execute("SELECT loot_json FROM inventory_reads WHERE run_seed = ?", (seed,)).fetchall()
    items = {f"item-{n}": [1, 0.0] for n in range(900)}
    db.execute("UPDATE inventory_reads SET loot_json = ? WHERE run_seed = ?", (json.dumps(json.loads(raw) | items), seed))
    db.commit()


@pytest.mark.parametrize("bad", [7, 8])
def test_unreadable_page_of_a_read_never_keeps_the_app_closed(world, tmp_path, bad):
    two_maps(world)
    loot = {run.seed: run.loot for run in world.engine.tracker.runs}
    spilled(world, bad)
    size = world.engine.store.db.execute("PRAGMA page_size").fetchone()[0]
    world.engine.store.close()
    path = tmp_path / "truediv.db"
    data = bytearray(path.read_bytes())
    page = data.index(b'"item-600"') // size * size
    data[page:page + 4] = b"\xff" * 4  # o elo para a página seguinte
    path.write_bytes(data)
    raw = sqlite3.connect(path)
    with pytest.raises(sqlite3.DatabaseError, match="malformed"):
        raw.execute("SELECT loot_json FROM inventory_reads WHERE run_seed = ?", (bad,)).fetchall()
    assert len(raw.execute("SELECT * FROM runs").fetchall()) == 2
    raw.close()
    world.engine = _engine(tmp_path)
    runs = world.engine.tracker.runs
    assert {run.seed: run.missing_segments for run in runs} == {7: 0, 8: int(bad == 8)}
    assert {run.seed: run.loot for run in runs} == loot
    ask(world, cmd="session_new")
    assert marks(world) == {7: 0, 8: int(bad == 8)}


def taken(path):
    """O banco inteiro preso por outra conexão."""
    other = sqlite3.connect(path)
    other.execute("BEGIN EXCLUSIVE")
    return other.close


def part_taken(path):
    """Um trecho do arquivo preso por outro programa (antivírus, nuvem): o SQLite diz erro de disco, não trava."""
    import msvcrt
    at = path.read_bytes().index(b'"item-600"')
    file = path.open("r+b")
    file.seek(at)
    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 8)

    def free() -> None:
        file.seek(at)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 8)
        file.close()
    return free


PART = pytest.param(part_taken, marks=pytest.mark.skipif(sys.platform != "win32", reason="trava de trecho do Windows"))


@pytest.mark.parametrize("mode", ["ask", "new"])
@pytest.mark.parametrize("hold", [taken, PART])
def test_locked_database_is_not_a_damaged_read(world, tmp_path, monkeypatch, hold, mode):
    two_maps(world)
    spilled(world, 8)
    world.engine.store.set_setting(sessions.OPEN_SETTING, mode)
    world.engine.store.close()
    connections = []

    def blocked(db, run):  # a trava cai entre a leitura dos mapas e a das leituras
        connections.append(db)
        db.execute("PRAGMA busy_timeout = 0")
        free = hold(tmp_path / "truediv.db")
        db.execute("PRAGMA shrink_memory")
        try:
            return unread(db, run)
        finally:
            free()

    with monkeypatch.context() as patch:
        patch.setattr(sessions, "unread", blocked)
        with pytest.raises(sqlite3.OperationalError):
            _engine(tmp_path)
    [db] = connections
    db.close()
    world.engine = _engine(tmp_path)
    ask(world, cmd="session_new")
    assert marks(world) == {7: 0, 8: 0}
