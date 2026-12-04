"""Unidentified unique: the piece enters loot without a value, and the player chooses its name from the unique catalog.

- Each new piece on return becomes a row with reader suggestions. The dashboard receives one row per piece.
- The name only applies if it is in the unique catalog. The change affects map and session profit.
- Two pieces get different names. Repeating the command does not replace twice, and undo restores the original.
- Closed map (outside the tracker), map without rows, and baseline changed manually after selection.
- The v4 database with data migrates to v5 without losing anything.
"""

from datetime import timedelta
import json
import sqlite3

import pytest

from truediv import db_schema
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY as UNID, UnidentifiedUnique
from truediv.engine_uniques import UniquesMixin
from truediv.runs import RunTracker, Stack
from truediv.store import RunStore
from truediv.unique_picks import UniquePicks
from tests.test_quality import HIDEOUT, T0, FakeEngine, _key

HH, ASTRA = "unique:Headhunter", "unique:Astramentis"


class FakeUniques:
    ITEMS = {HH: ("Headhunter", 40.0), ASTRA: ("Astramentis", 2.5)}

    def label_item(self, key):
        found = self.ITEMS.get(key)
        return (found[0], found[1], False) if found else None


class UniqueEngine(FakeEngine, UniquesMixin):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.picks = UniquePicks(self.quality)
        self.unique_reader = FakeUniques()

    def read_with(self, inventory, pieces=(), at=T0):
        self._last_unidentified = tuple(pieces)
        return self.read(inventory, at=at)

    def send(self, cmd, **message):
        if cmd.startswith("unique_"):
            self._unique_command(cmd, message)
            return self.emitted[-1]
        return super().send(cmd, **message)

    def payload(self, run):
        return self._with_quality(self.payloads.run(run, 0, run is self.tracker.current))


def piece(row, col, *names):
    return UnidentifiedUnique(row, col, 1, 2, tuple(names), 0.76)


def map_with(engine, base, after, base_pieces=(), pieces=()):
    engine.read_with(base, base_pieces, at=T0)
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read_with(after, pieces, at=T0 + timedelta(minutes=5))
    return engine.tracker.runs[-1]


@pytest.mark.parametrize("command", ["unique_identify", "unique_unidentify"])
def test_unique_correction_reports_when_its_map_is_gone_at_write_time(tmp_path, monkeypatch, command):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(1, 0.0)}, pieces=[piece(1, 4, "Headhunter")])
    pick_id = engine.payload(run)["unidentified"][0]["id"]
    if command == "unique_unidentify":
        assert engine.send("unique_identify", **_key(run), id=pick_id, item_id=HH)["type"] == "notice"
    engine.tracker = RunTracker()
    before = engine.picks.get(pick_id)
    monkeypatch.setattr(engine.quality, "update_run", lambda *args, **kwargs: False)

    reply = engine.send(command, **_key(run), id=pick_id, item_id=HH)

    assert reply == {
        "type": "error", "code": "engine.unique.run_missing", "params": {},
        "message": "Esse mapa não está mais no histórico.",
    }
    assert engine.picks.get(pick_id) == before


def test_two_pieces_get_two_different_names_and_the_profit_follows(tmp_path):
    engine = UniqueEngine(tmp_path)
    old = piece(0, 0, "Astramentis")  # already in inventory before the map: no loot
    run = map_with(engine, {UNID: Stack(1, 0.0)}, {UNID: Stack(3, 0.0), "exalted": Stack(5, 0.002)}, [old],
                   [old, piece(1, 4, "Headhunter", "Astramentis"), piece(3, 8, "Astramentis")])
    assert run.loot[UNID].quantity == 2 and run.loot_divine == 0.01
    shown = engine.payload(run)["unidentified"]
    assert [p["candidates"] for p in shown] == [["Headhunter", "Astramentis"], ["Astramentis"]]

    first = engine.send("unique_identify", **_key(run), id=shown[0]["id"], item_id=HH)
    assert first["undo"] == {"cmd": "unique_unidentify", "id": shown[0]["id"], "item_id": UNID}
    engine.send("unique_identify", **_key(run), id=shown[1]["id"], item_id=ASTRA)
    assert UNID not in run.loot and run.loot[HH].quantity == 1 and run.loot[ASTRA].quantity == 1
    assert run.loot_divine == 0.01 + 40.0 + 2.5
    assert engine.payload(run)["unidentified"] == []
    saved = json.loads(engine.store.db.execute("SELECT loot_json FROM runs").fetchone()[0])
    assert saved[HH] == [1, 40.0] and saved[ASTRA] == [1, 2.5] and UNID not in saved
    assert engine.tracker.session_stats(T0 + timedelta(minutes=6))["loot_divine"] == run.loot_divine

    again = engine.send("unique_identify", **_key(run), id=shown[0]["id"], item_id=ASTRA)
    assert again["type"] == "error" and run.loot[HH].quantity == 1, "repetir não troca duas vezes"

    engine.send("unique_unidentify", id=shown[0]["id"])
    assert run.loot[UNID].quantity == 1 and HH not in run.loot and run.loot_divine == 0.01 + 2.5
    assert [p["id"] for p in engine.payload(run)["unidentified"]] == [shown[0]["id"]]
    assert engine.send("unique_unidentify", id=shown[0]["id"])["type"] == "error"


def test_name_outside_the_unique_catalog_is_refused(tmp_path):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(1, 0.0)}, pieces=[piece(0, 0, "Headhunter")])
    pick = engine.payload(run)["unidentified"][0]["id"]
    for bad in ("Headhunter", "exalted", "tablet:Breach Precursor Tablet", "unique:Não Existe", UNID, None, 3):
        answer = engine.send("unique_identify", **_key(run), id=pick, item_id=bad)
        assert answer == {
            "type": "error",
            "code": "engine.unique.choose_item", "params": {},
            "message": "Escolha o único na lista do catálogo."
        }, bad
    assert run.loot == {UNID: Stack(1, 0.0)}
    assert engine.send("unique_identify", started_at="x", seed=7, id=pick, item_id=HH)["type"] == "error"


def test_without_the_unique_catalog_nothing_changes(tmp_path):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(1, 0.0)}, pieces=[piece(0, 0)])
    engine.unique_reader = None
    assert "catálogo de únicos" in engine.send("unique_identify", **_key(run), id=None, item_id=HH)["message"]
    assert run.loot == {UNID: Stack(1, 0.0)}


def test_closed_map_from_the_database_and_piece_without_row(tmp_path):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(1, 0.0)})  # reader without pieces (old map): no row
    key = _key(run)
    engine.tracker = RunTracker()  # app reopened in another session: the map exists only in the database
    record = engine._with_quality(engine.payloads.record(engine.store.history()[0]))
    assert record["unidentified"] == [{"id": None, "candidates": [], "confidence": None, "row": None, "col": None}]
    engine.send("unique_identify", **key, id=None, item_id=ASTRA)
    row = engine.store.db.execute("SELECT loot_json, loot_divine FROM runs").fetchone()
    assert json.loads(row[0]) == {ASTRA: [1, 2.5]} and row[1] == 2.5
    record = engine._with_quality(engine.payloads.record(engine.store.history()[0]))
    assert record["unidentified"] == [] and record["loot_divine"] == 2.5


def test_excluded_unidentified_piece_cannot_be_named(tmp_path):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(1, 0.0)}, pieces=[piece(0, 0)])
    run.excluded = [UNID]  # "não foi drop" ("not a drop")
    answer = engine.send("unique_identify", **_key(run), id=None, item_id=HH)
    assert answer["type"] == "error" and run.loot == {UNID: Stack(1, 0.0)}


def test_manual_base_after_naming_does_not_bring_the_piece_back(tmp_path):
    engine = UniqueEngine(tmp_path)
    bag = piece(2, 2, "Headhunter")
    with_piece = engine.read_with({UNID: Stack(1, 0.0)}, [bag], at=T0 - timedelta(minutes=3))  # piece already in inventory
    engine.read_with({}, at=T0 - timedelta(minutes=1))  # read without it: becomes the automatic baseline
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read_with({UNID: Stack(1, 0.0)}, [bag], at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    engine.send("unique_identify", **_key(run), id=None, item_id=HH)
    assert run.loot == {HH: Stack(1, 40.0)}
    engine.send("run_base_set", **_key(run), entry=1, read_id=with_piece)  # the piece was already there: no loot
    assert run.loot == {}, "o nome escolhido sai junto; o não identificado não volta"
    engine.send("run_base_reset", **_key(run), entry=1)
    assert run.loot == {HH: Stack(1, 40.0)}, "de volta à base automática, o nome escolhido continua valendo"


def test_v4_database_with_data_migrates_and_gains_unique_picks(tmp_path):
    path = tmp_path / "truediv.db"
    db = sqlite3.connect(path)
    db_schema.migrate(db, db_schema.MIGRATIONS[:4])
    db.execute("INSERT INTO settings VALUES ('active_profile', '1')")
    db.commit()
    db.close()
    store = RunStore(path)
    assert db_schema.version(store.db) == db_schema.SCHEMA_VERSION
    assert store.setting("active_profile") == "1"
    assert store.db.execute("SELECT COUNT(*) FROM unique_picks").fetchone()[0] == 0
    assert list((tmp_path / "backups").glob("*pre_migration*")), "cópia antes de migrar banco com dados"


def _bag_map(engine, pieces_in_bag, pieces_back):
    """Read with the pieces already in inventory (baseline candidate), read without them (automatic baseline), and the return."""
    with_pieces = engine.read_with({UNID: Stack(len(pieces_in_bag), 0.0)} if pieces_in_bag else {}, pieces_in_bag,
                                   at=T0 - timedelta(minutes=3))
    engine.read_with({}, at=T0 - timedelta(minutes=1))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read_with({UNID: Stack(len(pieces_back), 0.0)}, pieces_back, at=T0 + timedelta(minutes=5))
    return engine.tracker.runs[-1], with_pieces


def test_undo_after_manual_base_never_counts_the_unique_twice(tmp_path):
    """Reader review: name, baseline with the piece already in inventory, undo, name again, and automatic baseline = 80 div."""
    engine = UniqueEngine(tmp_path)
    run, with_piece = _bag_map(engine, [piece(2, 2, "Headhunter")], [piece(2, 2, "Headhunter")])
    pick = engine.payload(run)["unidentified"][0]["id"]
    engine.send("unique_identify", **_key(run), id=pick, item_id=HH)  # 1
    assert run.loot == {HH: Stack(1, 40.0)} and run.loot_divine == 40.0
    engine.send("run_base_set", **_key(run), entry=1, read_id=with_piece)  # 2
    assert run.loot == {} and run.loot_divine == 0.0
    answer = engine.send("unique_unidentify", id=pick)  # 3: rejected, no phantom unidentified piece
    assert answer == {
        "type": "error",
        "code": "engine.unique.base_changed", "params": {},
        "message": "A base deste mapa mudou e esse único saiu do loot. Volte à base automática para desfazer."
    }
    assert run.loot == {} and engine.payload(run)["unidentified"] == []
    assert engine.send("unique_identify", **_key(run), id=pick, item_id=HH)["type"] == "error"  # 4: no piece to name
    assert run.loot == {}
    engine.send("run_base_reset", **_key(run), entry=1)  # 5
    assert run.loot == {HH: Stack(1, 40.0)} and run.loot_divine == 40.0
    saved = json.loads(engine.store.db.execute("SELECT loot_json FROM runs").fetchone()[0])
    assert saved == {HH: [1, 40.0]}
    engine.send("unique_unidentify", id=pick)  # back on automatic baseline, undo works
    assert run.loot == {UNID: Stack(1, 0.0)} and run.loot_divine == 0.0


def test_pieces_without_rows_keep_their_names_through_a_manual_base(tmp_path):
    engine = UniqueEngine(tmp_path)
    one_in_bag = engine.read_with({UNID: Stack(1, 0.0)}, at=T0 - timedelta(minutes=3))  # reader without pieces: no rows
    engine.read_with({}, at=T0 - timedelta(minutes=1))  # automatic baseline: inventory with no uniques
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read_with({UNID: Stack(2, 0.0)}, at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    assert run.loot == {UNID: Stack(2, 0.0)}
    assert [p["id"] for p in engine.payload(run)["unidentified"]] == [None, None]
    first = engine.send("unique_identify", **_key(run), id=None, item_id=HH)
    second = engine.send("unique_identify", **_key(run), id=None, item_id=ASTRA)
    assert first["undo"]["id"] != second["undo"]["id"], "cada peça sem linha ganha a sua, já com o nome"
    assert run.loot == {HH: Stack(1, 40.0), ASTRA: Stack(1, 2.5)} and run.loot_divine == 42.5
    assert engine.payload(run)["unidentified"] == []
    engine.send("run_base_set", **_key(run), entry=1, read_id=one_in_bag)  # one of the two was already in inventory
    assert sum(stack.quantity for stack in run.loot.values()) == 1 and UNID not in run.loot
    engine.send("run_base_reset", **_key(run), entry=1)
    assert run.loot == {HH: Stack(1, 40.0), ASTRA: Stack(1, 2.5)}, "a base automática devolve os dois nomes"


def test_deleting_a_session_removes_its_unique_rows(tmp_path):
    from truediv.sessions import SessionStore

    engine = UniqueEngine(tmp_path)
    map_with(engine, {}, {UNID: Stack(1, 0.0)}, pieces=[piece(0, 0, "Headhunter")])
    SessionStore(engine.store).delete(engine.session_id)
    assert engine.store.db.execute("SELECT COUNT(*) FROM unique_picks").fetchone()[0] == 0


def test_profit_check_counts_the_unnamed_unique_apart_from_unpriced_items(tmp_path):
    engine = UniqueEngine(tmp_path)
    run = map_with(engine, {}, {UNID: Stack(2, 0.0), "rune": Stack(1, 0.0)}, pieces=[piece(0, 0), piece(1, 1)])
    reasons = {r["code"]: r["count"] for r in engine.payload(run)["confidence"]["reasons"]}
    assert reasons.get("unnamed_unique") == 2 and reasons.get("unpriced") == 1
    engine.send("unique_identify", **_key(run), id=None, item_id=HH)
    reasons = {r["code"]: r["count"] for r in engine.payload(run)["confidence"]["reasons"]}
    assert reasons.get("unnamed_unique") == 1
