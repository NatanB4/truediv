"""A corrupted read or cell in the database (truediv/quality_store.py). An unreadable read is rejected with a handled
error (map loot never comes from altered text, and startup never crashes). An unreadable cell counts as visible."""

from datetime import datetime, timedelta, timezone
import json
import math
import sqlite3

import pytest

from history_world import HIDEOUT, NOW, World, freeze
from test_engine_resilience import _engine
from test_run_check import poison, two_sessions, valid
from test_run_damage import ask
from truediv import retention
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import EntryRead, QualityStore
from truediv.quotes import Stack
from truediv.runs import Run
from truediv.store import RunStore

REFUSED = "Não foi possível salvar a conferência. Tente de novo."
END = "CAST(CAST({0} AS BLOB) || x'ff' AS TEXT)"
MIDDLE = "CAST(CAST(substr({0}, 1, 5) AS BLOB) || x'ff' || CAST(substr({0}, 7) AS BLOB) AS TEXT)"
# Inside the JSON: with the byte changed, it would still parse, but with a different item.
INSIDE = "CAST(replace(CAST({0} AS BLOB), CAST('divine' AS BLOB), x'646976ff6e65') AS TEXT)"
SEPARATOR = "CAST(replace(CAST({0} AS BLOB), CAST('T' AS BLOB), x'ff') AS TEXT)"  # Python accepts either one in the date


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def played(world: World, minutes_ago: int = 120, end: bool = True) -> Run:
    """A map with its return read, the possible baselines, and a cell to review, through the engine path."""
    engine, start = world.engine, NOW - timedelta(minutes=minutes_ago)

    def move(minutes: float, area: str, seed: int) -> None:
        at = start + timedelta(minutes=minutes)
        for event in (AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)):
            engine.tracker.feed(event)

    def read(minutes: float, divine: int, source: str) -> int:
        at, inventory = start + timedelta(minutes=minutes), {"divine": Stack(divine, 1.0)}
        read_id = engine.quality.add_read(at, source, engine.session_id, inventory)
        engine.tracker.snapshot(inventory, at, ref=read_id)
        engine._after_read(read_id)
        engine._persist()
        return read_id

    move(0, HIDEOUT, 1)
    read(1, 1, "passiva")
    read(2, 2, "passiva")
    move(3, "MapPit", 7)
    move(8, HIDEOUT, 1)
    back = read(9, 12, "volta")
    run = engine.tracker.runs[-1]
    engine.quality.add_unknowns(back, key_of(run), 1, [(0, 0, 1, "x.png")])
    if end:
        move(10, "MapCrypt", 8)  # another map closes the first one
        move(11, HIDEOUT, 1)
        read(12, 20, "volta")
    return run


def key_of(run: Run) -> tuple[str, int]:
    return run.started_at.isoformat(), run.seed


def damage(world: World, table: str, column: str, how: str, where: str = "1") -> None:
    db = world.engine.store.db
    assert db.execute(f"UPDATE {table} SET {column} = {how.format(column)} WHERE {where}").rowcount > 0
    db.commit()
    world.engine.quality._changed()


def stored(world: World) -> list[tuple]:
    return world.engine.store.db.execute(
        "SELECT seed, CAST(loot_json AS BLOB), loot_divine, missing_segments FROM runs ORDER BY started_at").fetchall()


READS = [("inventory_json", END), ("inventory_json", MIDDLE), ("inventory_json", "'{{'"), ("inventory_json", "'[1]'"),
         ("base_kind", END), ("base_kind", "'xyz'"), ("loot_json", END), ("loot_json", MIDDLE), ("loot_json", "'{{\"a\": 1}}'"),
         ("loot_json", INSIDE), ("entered_at", END), ("at", END), ("at", MIDDLE), ("at", SEPARATOR)]


# N2, N3 and M1: an unreadable read cannot be used for calculations or corrections
@pytest.mark.parametrize("column,how", READS)
@pytest.mark.parametrize("live", [True, False], ids=["no tracker", "no banco"])
def test_read_that_does_not_read_is_refused_and_the_loot_stays(world, column, how, live):
    run = played(world)
    key = key_of(run)
    if not live:
        ask(world, cmd="session_new")
    damage(world, "inventory_reads", column, how, "run_seed = 7")
    before = stored(world)
    with pytest.raises(sqlite3.DataError):
        world.engine.quality.entries(key)
    for message in ({"cmd": "run_check"}, {"cmd": "run_base_set", "entry": 1, "read_id": 1}, {"cmd": "run_base_reset", "entry": 1}):
        answer = ask(world, **message, started_at=key[0], seed=key[1])
        assert [m["message"] for m in answer if m["type"] == "error"] == [REFUSED], "erro tratado, sem o texto do erro"
    assert stored(world) == before
    ask(world, cmd="state")
    state = valid(next(m for m in world.engine.emitted if m["type"] == "state"))
    assert not any(m["type"] == "error" for m in world.engine.emitted), "o overlay continua respondendo"
    assert [row["can_rebase"] for row in state["notices"]["items"] if row.get("seed") == 7] in ([], [False])


@pytest.mark.parametrize("column,how", [("inventory_json", END), ("inventory_json", INSIDE), ("inventory_json", "'{{'"),
                                        ("at", END), ("source", END)])
def test_base_that_does_not_read_is_not_offered(world, column, how):
    run = played(world)
    damage(world, "inventory_reads", column, how, "run_started_at IS NULL")
    before = stored(world)
    entry = world.engine.quality.entries(key_of(run))[0]
    with pytest.raises(sqlite3.DataError):
        world.engine.quality.candidates(entry, key_of(run))
    answer = ask(world, cmd="run_base_set", entry=1, read_id=1, started_at=run.started_at.isoformat(), seed=run.seed)
    assert [m["message"] for m in answer if m["type"] == "error"] == [REFUSED]
    if column != "source":
        with pytest.raises(sqlite3.DataError):
            world.engine.quality.read_inventory(1)
    assert stored(world) == before


def test_previous_return_that_does_not_read_leaves_no_base(world):
    """The entry context starts at the previous return. With that timestamp changed, any baseline would qualify."""
    run = played(world)
    quality, db = world.engine.quality, world.engine.store.db
    entry = quality.entries((key := world.engine.tracker.runs[-1].started_at.isoformat(), 8))[0]
    assert isinstance(entry, EntryRead) and quality.candidates(entry, (key, 8))
    db.execute("UPDATE inventory_reads SET at = CAST(CAST(at AS BLOB) || x'ff' AS TEXT) WHERE run_seed = ?", (run.seed,))
    with pytest.raises(sqlite3.DataError):
        quality.candidates(entry, (key, 8))


@pytest.mark.parametrize("column", ["run_started_at", "image", "status", "item_id"])
def test_cell_that_does_not_read_is_refused(world, column):
    played(world)
    db = world.engine.store.db
    db.execute("UPDATE unknown_cells SET item_id = 'annul', label_quantity = 2, label_unit = 1.0, status = 'labeled'")
    damage(world, "unknown_cells", column, END)
    before = stored(world)
    with pytest.raises(sqlite3.DataError):
        world.engine.quality.cell(1)
    for command in ("cell_restore", "cell_dismiss"):
        answer = ask(world, cmd=command, id=1)
        assert [m["message"] for m in answer if m["type"] == "error"] == [REFUSED]
    assert stored(world) == before


@pytest.mark.parametrize("column,how", READS)
def test_app_opens_with_the_open_map_of_a_crash_and_a_read_that_does_not_read(world, tmp_path, column, how):
    run = played(world, end=False)
    damage(world, "inventory_reads", column, how)
    before = stored(world)
    world.engine.store.close()
    world.engine = _engine(tmp_path)  # the engine crashed with the map open and started again
    assert [found.seed for found in world.engine.tracker.runs] == [run.seed]
    assert world.engine.tracker.runs[0].ended_at is None and stored(world) == before, "não conferido: fica como estava"
    ask(world, cmd="session_new")
    answer = ask(world, cmd="session_activate", id=1)
    assert not [m for m in answer if m["type"] == "error"] and world.engine.session_id == 1


@pytest.mark.parametrize("how", [END, SEPARATOR, "'ontem'", "CAST({0} AS BLOB)"])
def test_last_read_that_does_not_read_is_refused_and_the_app_opens(world, tmp_path, how):
    """Only the timestamp of the standalone read after the return is corrupted. The map's inputs are readable."""
    run = played(world, end=False)
    quality, session = world.engine.quality, world.engine.session_id
    late = quality.add_read(NOW - timedelta(minutes=100), "passiva", session, {"divine": Stack(12, 1.0)})
    damage(world, "inventory_reads", "at", how, f"id = {late}")
    assert len(quality.entries(key_of(run))) == 1
    with pytest.raises(sqlite3.DataError):
        quality.last_read_at(session, run.started_at)
    world.engine.store.close()
    world.engine = _engine(tmp_path)
    assert [found.seed for found in world.engine.tracker.runs] == [run.seed]


@pytest.mark.parametrize("value", ["x", math.inf, 1e12, 1e14, -1e14, 1e15])
@pytest.mark.parametrize("column", ["map_seconds", "hideout_seconds", "loading_seconds", "death_seconds"])
def test_app_opens_with_a_time_that_does_not_fit_in_a_date(world, tmp_path, column, value):
    """Even a finite duration can exceed the calendar range when added to the map's start. It is unreadable like infinity."""
    run = played(world, end=False)
    poison(world, run, column, value)
    world.engine.store.close()
    world.engine = _engine(tmp_path)
    totals = world.history(1)["totals"]
    assert totals["unreadable"] == int(column == "map_seconds")
    assert [(row["seed"], row["damaged"]) for row in world.history(1)["runs"]] == (
        [] if column == "map_seconds" else [(7, True)])


def test_time_up_to_the_ceiling_is_still_a_time(world):
    first, _ = two_sessions(world)
    for value, kept in ((1e9, 4), (math.nextafter(1e9, math.inf), 3)):
        poison(world, world.maps[1][1], "map_seconds", value)
        assert world.history(first)["totals"]["runs"] == kept


# N4: an unreadable cell always keeps profit from being firm
UNREAD = {"pending": "'pending'", "status trocado": END, "status desconhecido": "'xyz'", "status vazio": "''",
          "status BLOB": "CAST('labeled' AS BLOB)", "status de outra caixa": "'LABELED'"}


def levels(world: World, session: int, seed: int = 5002) -> list[str]:
    """The badge for the map, period (today and all time), receipt, and overlay (when the session is active)."""
    page, receipt = world.history(session), world.send(cmd="session_receipt", session=session)
    found = [next(run for run in page["runs"] if run["seed"] == seed)["confidence"]["level"]]
    found += [world.history(scope, period)["totals"]["confidence"]["level"] for scope in (session, "all")
              for period in ("all", "month")] + [receipt["confidence"]["level"]]
    if session == world.engine.session_id:
        ask(world, cmd="state")
        found.append(next(m for m in world.engine.emitted if m["type"] == "state")["confidence"]["level"])
    return found


def with_cell(world: World) -> tuple[int, int, Run]:
    first, second = two_sessions(world)
    run = world.maps[1][1]
    read_id = world.engine.quality.add_read(run.started_at, "volta", first, {})
    world.engine.quality.add_unknowns(read_id, key_of(run), 1, [(0, 0, 1, "x.png")])
    damage(world, "unknown_cells", "status", "'labeled'")
    return first, second, run


@pytest.mark.parametrize("case", UNREAD)
@pytest.mark.parametrize("active", [True, False])
def test_cell_of_unreadable_status_counts_as_pending(world, case, active):
    first, second, run = with_cell(world)
    world.activate(first if active else second)
    assert set(levels(world, first)) == {"firm"}, "a célula rotulada não marca nada"
    damage(world, "unknown_cells", "status", UNREAD[case])
    assert set(levels(world, first)) == {"unknown"}
    assert world.engine.quality.counts()[key_of(run)] == {"pending": 1, "labeled": 0, "dismissed": 0}
    assert world.history(second)["totals"]["confidence"]["level"] == "firm"


@pytest.mark.parametrize("column,how", [
    ("run_started_at", END), ("run_started_at", "CAST({0} AS BLOB)"), ("run_started_at", "'ontem'"), ("run_started_at", "''"),
    ("run_started_at", SEPARATOR), ("run_seed", "'x'"), ("run_seed", "x'01'"), ("run_seed", "1.5")])
def test_cell_that_lost_half_of_its_key_counts_in_the_map_that_has_the_other_half(world, column, how):
    first, second, run = with_cell(world)
    damage(world, "unknown_cells", "status", "'pending'")
    world.activate(first)
    damage(world, "unknown_cells", column, how)
    assert set(levels(world, first)) == {"unknown"}
    assert world.engine.quality.counts() == {key_of(run): {"pending": 1, "labeled": 0, "dismissed": 0}}
    assert world.engine.quality.lost_cells(None) == 0
    assert world.history(second)["totals"]["confidence"]["level"] == "firm"


@pytest.mark.parametrize("known", [True, False], ids=["sessão da leitura", "sem sessão"])
@pytest.mark.parametrize("active", [True, False])
def test_cell_without_a_map_counts_in_the_set_of_its_session(world, known, active):
    first, second, _ = with_cell(world)
    world.activate(first if active else second)
    db = world.engine.store.db
    damage(world, "unknown_cells", "run_started_at", END)
    damage(world, "unknown_cells", "run_seed", "'x'")
    if not known:
        db.execute("DELETE FROM inventory_reads")
        world.engine.quality._changed()
    of_map, *of_sets = levels(world, first)
    assert of_map == "firm" and set(of_sets) == {"unknown"}
    totals = world.history(first)["totals"]
    assert totals["confidence"]["reasons"] == [{"code": "unknown_cells", "count": 1}]
    assert (totals["unreadable"], totals["runs"]) == (0, 4), "nenhum mapa sai da soma por causa dela"
    # one has no known session and counts in all of them; the other counts only in its own
    assert world.history(second)["totals"]["confidence"]["level"] == ("firm" if known else "unknown")
    assert [world.engine.quality.lost_cells(scope) for scope in (first, second, None)] == [1, int(not known), 1]


def test_cell_without_a_map_in_a_session_without_maps_is_not_an_empty_profit(world):
    first = world.session("Vazia")
    world.engine.quality.add_unknowns(world.engine.quality.add_read(NOW, "volta", first, {}), ("x", 0), 1, [(0, 0, 1, "x.png")])
    damage(world, "unknown_cells", "run_seed", "'x'")
    world.activate(first)
    ask(world, cmd="state")
    state = next(m for m in world.engine.emitted if m["type"] == "state")
    receipt = world.send(cmd="session_receipt", session=first)
    for found in (state["confidence"], world.history(first)["totals"]["confidence"], receipt["confidence"]):
        assert (found["level"], found["firm_share"]) == ("unknown", None)


def test_healthy_cells_of_two_reads_of_the_same_map_add_up(world):
    first, _, run = with_cell(world)
    other = world.engine.quality.add_read(run.started_at, "volta", first, {})
    world.engine.quality.add_unknowns(other, key_of(run), 2, [(0, 0, 1, "y.png"), (0, 1, 1, "z.png")])
    assert world.engine.quality.counts()[key_of(run)] == {"pending": 2, "labeled": 1, "dismissed": 0}
    damage(world, "unknown_cells", "status", "'labeled'")
    assert world.engine.quality.counts()[key_of(run)] == {"pending": 0, "labeled": 3, "dismissed": 0}


# N5: an unreadable map date leaves ownership of captures for that seed unknown
@pytest.mark.parametrize("bad", [None, "x", "9999-12-31T23:59:59-12:00", b"2026-11-30T10:12:00-03:00",
                                 bytearray(b"2026-11-30\xff10:12:00+00:00"), bytearray(b"2026-11-30T10:12:00+00:00\xff")])
@pytest.mark.parametrize("column", ["started_at", "ended_at"])
@pytest.mark.parametrize("broken,gone", [(2, 1), (1, 2)])
def test_capture_of_a_seed_with_an_unreadable_date_has_no_owner(tmp_path, column, bad, broken, gone):
    """`broken`: the session of the map with the unreadable date. `gone`: the session the player deletes."""
    store, start = RunStore(tmp_path / "t.db"), datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
    QualityStore(store.db)
    for session, minute in ((1, 0), (2, 7)):  # new session on the same map, with the same seed
        at = start + timedelta(minutes=minute)
        store.save(Run(1, "MapPit", 7, at, at + timedelta(minutes=5), map_seconds=300.0), session)
    if bad is not None:
        as_is = "CAST(? AS TEXT)" if isinstance(bad, bytearray) else "?"
        store.db.execute(f"UPDATE runs SET {column} = {as_is} WHERE session_id = ?", (bad, broken))
        store.db.commit()
    crops, captures = tmp_path / "crops", tmp_path / "live"
    crops.mkdir()
    captures.mkdir()
    files = []
    for minute in (4, 10):  # one capture per map
        files.append(captures / (start + timedelta(minutes=minute)).strftime("%Y%m%dT%H%M%S_000000Z_7.png"))
        files[-1].write_bytes(b"x")
    preview = retention.forget_preview(store.db, gone, crops, captures)
    assert preview["captures"] == (1 if bad is None else 0)
    assert retention.forget_session(store.db, gone, crops, captures)["runs"] == 1, "a sessão continua podendo sair"
    assert [file.exists() for file in files] == [bad is not None or session != gone for session in (1, 2)]
    store.close()


def test_good_database_gives_the_same_reads_as_before(world):
    run = played(world)
    entry, = world.engine.quality.entries(key_of(run))
    assert {key: stack.quantity for key, stack in entry.loot.items()} == {"divine": 10}
    found = world.engine.quality.candidates(entry, key_of(run))
    assert [(row["source"], row["inventory"]["divine"].quantity) for row in found] == [("passiva", 2), ("passiva", 1)]
    at, inventory = world.engine.quality.read_inventory(1)
    assert inventory["divine"].quantity == 1 and datetime.fromisoformat(at) == NOW - timedelta(minutes=119)
    assert world.engine.quality.read_inventory(999) is None and world.engine.quality.cell(999) is None
    assert world.engine.quality.last_read_at(world.engine.session_id, NOW - timedelta(days=1)) == NOW - timedelta(minutes=108)
    assert world.engine.quality.last_read_at(world.engine.session_id, NOW) is None
    assert json.loads(json.dumps(world.engine.quality.cell(1)))["status"] == "pending"
