"""Corrupted unique name and cell in the database. An unreadable name is rejected and never included in totals or
written back. A cell from a deleted session is removed so it cannot flag other sessions."""

from datetime import timedelta
import json

import pytest

from history_world import HIDEOUT, NOW, World, freeze
from test_bad_reads import END, REFUSED, SEPARATOR, damage, key_of, levels, with_cell
from test_engine_resilience import _engine
from test_run_damage import ask
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY as UNID
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import QualityStore
from truediv.quotes import Stack
from truediv.runs import Run

FOO = "unique:Foo"
NAME_REFUSED = "Não foi possível salvar o nome do único. Tente de novo."
SOURCE = "CAST(replace(CAST({0} AS BLOB), CAST('\"s\": \"' AS BLOB), x'2273223a2022ff') AS TEXT)"  # invalid byte in the source


class Uniques:
    price = 5.0

    def label_item(self, key):
        return "Foo", self.price, False

    def label_items(self):
        return []

    def update_prices(self, prices):
        pass


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    built.engine.unique_reader = Uniques()
    yield built
    built.engine.store.close()


def errors(answer: list[dict]) -> list[str]:
    return [message["message"] for message in answer if message["type"] == "error"]


def named(world: World, prices=(5.0,), live: bool = True) -> Run:
    """A closed map with 10 divines and one unique at each price, all with names already selected. The pieces were
    already in the inventory at read 1. Selecting that read as the baseline removes them from loot."""
    engine, start = world.engine, NOW - timedelta(hours=2)

    def move(minutes, area, seed):
        at = start + timedelta(minutes=minutes)
        for event in (AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)):
            engine.tracker.feed(event)

    def read(minutes, inventory, source):
        at = start + timedelta(minutes=minutes)
        read_id = engine.quality.add_read(at, source, engine.session_id, inventory)
        engine.tracker.snapshot(inventory, at, ref=read_id)
        engine._after_read(read_id)
        engine._persist()

    pieces = {UNID: Stack(len(prices), 0.0)}
    move(0, HIDEOUT, 1)
    read(1, {"divine": Stack(1, 1.0), **pieces}, "passiva")
    read(2, {"divine": Stack(2, 1.0)}, "passiva")
    move(3, "MapPit", 7)
    move(8, HIDEOUT, 1)
    read(9, {"divine": Stack(12, 1.0), **pieces}, "volta")
    run = engine.tracker.runs[-1]
    move(10, "MapCrypt", 8)
    move(11, HIDEOUT, 1)
    read(12, {"divine": Stack(12, 1.0)}, "volta")
    for price in prices:
        engine.unique_reader.price = price
        assert not errors(ask(world, cmd="unique_identify", started_at=run.started_at.isoformat(), seed=7, item_id=FOO, id=None))
    if not live:
        ask(world, cmd="session_new")
    return run


def row(world: World) -> tuple:
    return world.engine.store.db.execute(
        "SELECT CAST(loot_json AS BLOB), loot_divine, CAST(quotes_json AS BLOB), missing_segments FROM runs WHERE seed = 7").fetchone()


def loot(world: World) -> dict:
    return {key: value[0] for key, value in json.loads(row(world)[0]).items()}


def set_base(world: World, run: Run) -> list[str]:
    return errors(ask(world, cmd="run_base_set", entry=1, read_id=1, started_at=run.started_at.isoformat(), seed=run.seed))


BROKEN = [("item_id", END), ("stack_json", END), ("removed_json", END), ("stack_json", SOURCE), ("stack_json", "'{{'"),
          ("removed_json", "'{{'")]


# N6: the unreadable name is excluded from totals
@pytest.mark.parametrize("live", [True, False], ids=["no tracker", "no banco"])
def test_good_names_follow_the_base_and_come_back(world, live):
    run = named(world, live=live)
    assert loot(world) == {"divine": 10, FOO: 1} and row(world)[1] == 15.0
    assert set_base(world, run) == []
    assert loot(world) == {"divine": 11}, "a peça já estava na bolsa: o único sai do loot"
    ask(world, cmd="run_base_reset", entry=1, started_at=run.started_at.isoformat(), seed=run.seed)
    assert loot(world) == {"divine": 10, FOO: 1}
    assert errors(ask(world, cmd="unique_unidentify", id=1)) == []
    assert loot(world) == {"divine": 10, UNID: 1} and row(world)[1] == 10.0


@pytest.mark.parametrize("column,how", BROKEN)
@pytest.mark.parametrize("live", [True, False], ids=["no tracker", "no banco"])
def test_name_that_does_not_read_is_refused_in_the_base_and_in_the_undo(world, column, how, live):
    run = named(world, live=live)
    damage(world, "unique_picks", column, how, "status = 'named'")
    before, memory = row(world), dict(run.loot)
    assert set_base(world, run) == [REFUSED]
    assert errors(ask(world, cmd="unique_unidentify", id=1)) == [NAME_REFUSED]
    assert row(world) == before and run.loot == memory
    ask(world, cmd="state")
    assert any(message["type"] == "state" for message in world.engine.emitted), "o overlay continua respondendo"


@pytest.mark.parametrize("column", ["run_started_at", "candidates_json", "status"])
def test_piece_with_replaced_text_is_refused(world, column):
    named(world)
    damage(world, "unique_picks", "candidates_json", "'[\"Foo\"]'")
    damage(world, "unique_picks", column, END)
    before = row(world)
    assert errors(ask(world, cmd="unique_unidentify", id=1)) == [NAME_REFUSED]
    assert row(world) == before


@pytest.mark.parametrize("live", [True, False], ids=["no tracker", "no banco"])
@pytest.mark.parametrize("bad", [1, 2])
def test_undo_never_takes_the_lot_of_the_other_piece(world, bad, live):
    """Two uniques with the same name and different prices. When the source is swapped, the stored stack does not match
    its lot and undo would remove the other price or save the swapped text."""
    named(world, (5.0, 6.0), live)
    assert row(world)[1] == 21.0
    damage(world, "unique_picks", "stack_json", SOURCE, f"id = {bad}")
    before = row(world)
    assert errors(ask(world, cmd="unique_unidentify", id=bad)) == [NAME_REFUSED]
    assert row(world) == before
    good = 3 - bad
    assert errors(ask(world, cmd="unique_unidentify", id=good)) == []
    assert row(world)[1] == pytest.approx(21.0 - (5.0, 6.0)[good - 1]), "a peça que se lê continua podendo voltar"
    assert b"ufffd" not in row(world)[2]


# N7: the corrupted cell is removed with its session
LOST = [("run_started_at", END), ("run_started_at", SEPARATOR), ("run_started_at", "'ontem'"), ("run_started_at", "''"),
        ("run_started_at", "CAST({0} AS BLOB)"), ("run_seed", "'x'")]


@pytest.mark.parametrize("column,how", LOST)
@pytest.mark.parametrize("both", [False, True], ids=["um lado", "os dois"])
@pytest.mark.parametrize("status", ["pending", "labeled"])
def test_deleting_the_session_of_the_cell_leaves_the_others_as_they_were(world, column, how, both, status):
    first, second, _ = with_cell(world)
    world.activate(second)
    other = world.maps[-1][1]
    read_id = world.engine.quality.add_read(other.started_at, "volta", second, {})
    world.engine.quality.add_unknowns(read_id, key_of(other), 1, [(0, 0, 1, "y.png")])
    damage(world, "unknown_cells", "status", f"'{status}'", f"read_id != {read_id}")
    damage(world, "unknown_cells", "status", "'labeled'", f"read_id = {read_id}")
    damage(world, "unknown_cells", column, how, f"read_id != {read_id}")
    if both:
        damage(world, "unknown_cells", "run_seed", "'x'", f"read_id != {read_id}")
        damage(world, "unknown_cells", "run_started_at", "'ontem'", f"read_id != {read_id}")
    ask(world, cmd="session_delete", id=first, confirm=True, protected=True, mark=world.engine._forget_preview(first)["mark"])
    assert set(levels(world, second, other.seed)) == {"firm"}
    db = world.engine.store.db
    assert db.execute("SELECT read_id FROM unknown_cells").fetchall() == [(read_id,)], "e só as dela saem"
    assert [world.engine.quality.lost_cells(scope) for scope in (second, None)] == [0, 0]


@pytest.mark.parametrize("where", ["texto", "número", "real", "sessão da leitura", "mapa sem sessão"])
@pytest.mark.parametrize("active", [True, False])
def test_deleting_a_session_keeps_the_cell_of_a_map_of_another_one(world, where, active):
    """The cell's link to its read is wrong and points to the deleted session. Its map is readable and belongs to another
    session. The cell belongs to that map, as does the "?"."""
    first, second, _ = with_cell(world)
    world.activate(second if active else first)
    other, quality, db = world.maps[-1][1], world.engine.quality, world.engine.store.db
    wrong = db.execute("SELECT id FROM inventory_reads").fetchone()[0]
    read_id = quality.add_read(other.started_at, "volta", second, {})
    quality.add_unknowns(read_id, key_of(other), 1, [(0, 0, 1, "y.png")])
    if where == "sessão da leitura":
        db.execute("UPDATE inventory_reads SET session_id = ? WHERE id = ?", (first, read_id))
    else:
        value = {"texto": str(wrong), "real": float(wrong)}.get(where, wrong)
        db.execute("UPDATE unknown_cells SET read_id = ? WHERE read_id = ?", (value, read_id))
    if where == "mapa sem sessão":
        db.execute("UPDATE runs SET session_id = NULL WHERE seed = ?", (other.seed,))
    db.commit()
    quality._changed()
    ask(world, cmd="session_delete", id=first, confirm=True, protected=True, mark=world.engine._forget_preview(first)["mark"])
    assert db.execute("SELECT run_started_at, run_seed, status FROM unknown_cells").fetchall() == [(*key_of(other), "pending")]
    assert quality.counts() == {key_of(other): {"pending": 1, "labeled": 0, "dismissed": 0}}
    scope = "all" if where == "mapa sem sessão" else second
    assert world.history(scope)["totals"]["confidence"]["level"] == "unknown"
    assert next(run for run in world.history(scope)["runs"] if run["seed"] == other.seed)["confidence"]["level"] == "unknown"


@pytest.mark.parametrize("column,how", [("run_started_at", END), ("run_seed", "'x'")])
def test_deleting_a_session_takes_its_broken_cell_even_if_the_other_half_is_of_another_map(world, column, how):
    """A new session on the same map (the same seed), or two maps at the same instant. The readable half does not assign
    the cell to a different session."""
    first, second, run = with_cell(world)
    world.activate(second)
    db, other = world.engine.store.db, world.maps[-1][1]
    same = {"run_started_at": ("seed", run.seed), "run_seed": ("started_at", run.started_at.isoformat())}[column]
    db.execute(f"UPDATE runs SET {same[0]} = ? WHERE seed = ?", (same[1], other.seed))
    damage(world, "unknown_cells", "status", "'pending'")
    damage(world, "unknown_cells", column, how)
    ask(world, cmd="session_delete", id=first, confirm=True, protected=True, mark=world.engine._forget_preview(first)["mark"])
    assert db.execute("SELECT COUNT(*) FROM unknown_cells").fetchone() == (0,)
    assert world.history(second)["totals"]["confidence"]["level"] == "firm"


@pytest.mark.parametrize("active", [True, False])
def test_deleting_a_session_keeps_the_broken_cell_of_another_one(world, active):
    """The remaining session's unreadable map cell keeps that session marked "?"."""
    first, second, _ = with_cell(world)
    world.activate(second if active else first)
    other = world.maps[-1][1]
    read_id = world.engine.quality.add_read(other.started_at, "volta", second, {})
    world.engine.quality.add_unknowns(read_id, key_of(other), 1, [(0, 0, 1, "y.png")])
    for column, how in (("status", "'pending'"), ("run_started_at", "'ontem'"), ("run_seed", "'x'")):
        damage(world, "unknown_cells", column, how)
    ask(world, cmd="session_delete", id=first, confirm=True, protected=True, mark=world.engine._forget_preview(first)["mark"])
    assert world.engine.store.db.execute("SELECT read_id FROM unknown_cells").fetchall() == [(read_id,)]
    assert world.history(second)["totals"]["confidence"]["reasons"] == [{"code": "unknown_cells", "count": 1}]
    assert world.history(second)["totals"]["confidence"]["level"] == "unknown"


def test_every_lost_cell_counts_once_however_many_times_it_is_asked(world):
    first, _, run = with_cell(world)
    read_id = world.engine.store.db.execute("SELECT id FROM inventory_reads").fetchone()[0]
    world.engine.quality.add_unknowns(read_id, key_of(run), 1, [(0, 1, 1, "y.png"), (0, 2, 1, "z.png")])
    for column, how in (("status", "'pending'"), ("run_started_at", "'ontem'"), ("run_seed", "'x'")):
        damage(world, "unknown_cells", column, how)
    quality = world.engine.quality
    for _ in range(3):  # every change recalculates from scratch
        quality._changed()
        assert (quality.counts(), quality.lost_cells(first), quality.lost_cells(None)) == ({}, 3, 3)
    assert world.history(first)["totals"]["confidence"]["reasons"] == [{"code": "unknown_cells", "count": 3}]
    assert QualityStore(world.engine.store.db).lost_cells(first) == 3, "sem ninguém ter pedido `counts` antes"
