"""Sessões do jogador: migração, abertura, nova, continuar, excluir e estatísticas por sessão."""

from datetime import datetime, timedelta, timezone
import sqlite3

from history_world import World, freeze, screen
from test_engine_resilience import _engine
from truediv.engine_data import DataMixin
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import QualityStore
from truediv.runs import Run, RunTracker, Stack
from truediv.sessions import OPEN_RECENT_SETTING, UNKNOWN_NAME, SessionStore, log_boundaries, migrate
from truediv.store import RunStore

from test_engine_reset import T0, FakeEngine, play_one_map

class ImagesEngine(FakeEngine, DataMixin):
    pass


BRT = timezone(timedelta(hours=-3))


def _old_run(store, at, seed, loot=1.0):
    """Run gravada como no banco de antes das sessões (sem session_id)."""
    store.save(Run(seed, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300,
                   loot={"divine": Stack(1, loot)}))


def _pre_session_db(path):
    """Banco no formato antigo: tabela runs sem a coluna session_id."""
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, area TEXT NOT NULL,
                  ended_at TEXT, entries INTEGER NOT NULL, deaths INTEGER NOT NULL, map_seconds REAL NOT NULL,
                  loot_divine REAL NOT NULL, loot_json TEXT NOT NULL, missing_segments INTEGER NOT NULL,
                  PRIMARY KEY (started_at, seed))""")
    for seed, hours in ((1, 30), (2, 20), (3, 2), (4, 1)):
        at = (T0 - timedelta(hours=hours)).isoformat()
        db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (at, seed, "MapPit", at, 1, 0, 300, 1.0, '{"divine": [1, 1.0]}', 0))
    db.commit()
    db.close()


def test_migration_splits_old_runs_by_the_log_backs_up_and_is_idempotent(tmp_path):
    path = tmp_path / "truediv.db"
    _pre_session_db(path)
    log = tmp_path / "truediv.log"
    log.write_text(
        f"{(T0 - timedelta(hours=25)).astimezone(BRT):%Y-%m-%d %H:%M:%S%z} Lendo C:/x/Client.txt.\n"
        f"{(T0 - timedelta(hours=3)).astimezone(BRT):%Y-%m-%d %H:%M:%S%z} Sessão arquivada e zerada.\n"
        "linha sem data\n", encoding="utf-8")
    store = RunStore(path)
    assert list(tmp_path.glob("backups/truediv-*-pre_migration.db")), "backup antes de migrar, na mesma pasta"

    assert migrate(store, log_boundaries([log])) == 3
    sessions = SessionStore(store).list()
    assert [s["maps"] for s in sessions] == [2, 1, 1]  # mais recente primeiro
    assert sessions[-1]["name"] == UNKNOWN_NAME  # antes do primeiro registro do log
    assert store.db.execute("SELECT COUNT(*) FROM runs WHERE session_id IS NULL").fetchone()[0] == 0

    assert migrate(store, log_boundaries([log])) == 0
    store.close()
    again = RunStore(path)  # reabrir não cria outro backup nem outra sessão
    assert len(list(tmp_path.glob("backups/truediv-*-pre_migration.db"))) == 1
    assert len(SessionStore(again).list()) == 3
    again.close()


def test_migration_without_log_puts_everything_in_previous(tmp_path):
    store = RunStore(tmp_path / "truediv.db")
    _old_run(store, T0, 1)
    _old_run(store, T0 + timedelta(hours=1), 2)
    assert migrate(store, log_boundaries([tmp_path / "missing.log"])) == 1
    assert [(s["name"], s["maps"]) for s in SessionStore(store).list()] == [(UNKNOWN_NAME, 2)]


def test_first_open_creates_an_empty_active_session_without_prompt(tmp_path):
    engine = FakeEngine(tmp_path)
    assert engine.session_prompt is None
    assert engine.session_info()["id"] == engine.session_id
    assert SessionStore(engine.store).list()[0]["maps"] == 0


def _engine_with_previous_session(tmp_path, mode=None):
    first = FakeEngine(tmp_path)
    if mode:
        first.store.set_setting("session_on_open", mode)
    play_one_map(first.tracker)
    first._persist()
    first.store.close()
    return first.session_id, FakeEngine(tmp_path)


def test_open_asks_and_keeps_the_previous_session_until_the_answer(tmp_path):
    previous, engine = _engine_with_previous_session(tmp_path)
    assert engine.session_prompt["id"] == previous and engine.session_prompt["maps"] == 1
    assert engine.session_id == previous and len(engine.tracker.runs) == 1  # continuar é o padrão seguro
    assert engine.tracker.last_inventory is None
    engine.send(cmd="session_open_choice", choice="continue", remember=True)
    assert engine.session_prompt is None and engine.open_mode == "continue"


def test_startup_prompt_counts_only_unreadable_maps_outside_the_profit(tmp_path, monkeypatch):
    freeze(monkeypatch)
    first = World(_engine(tmp_path))
    session = first.engine.session_id
    try:
        first.add(session, 2)
        first.engine.store.set_setting(OPEN_RECENT_SETTING, "0")
        first.engine.store.db.execute("UPDATE runs SET loot_json = '{' WHERE seed = 5002")
        first.engine.store.db.commit()
    finally:
        first.engine.store.close()
    reopened = World(_engine(tmp_path))
    try:
        prompt = reopened.send(cmd="state")["session_prompt"]
        listed = reopened.send(cmd="sessions")["sessions"][0]
        history = reopened.history(session)
        assert prompt["id"] == listed["id"] == session
        assert prompt.get("unreadable") == listed["unreadable"] == history["totals"]["unreadable"] == 1
        assert prompt["maps"] == listed["maps"] == 2
        assert prompt["profit_divine"] == listed["profit_divine"] == screen(history)["profit"] == 1 - 0.0324
    finally:
        reopened.engine.store.close()


def test_remembered_new_starts_a_clean_session_on_open(tmp_path):
    previous, engine = _engine_with_previous_session(tmp_path, "new")
    assert engine.session_prompt is None
    assert engine.session_id != previous and engine.tracker.runs == []
    assert engine.tracker.last_inventory is None
    old = SessionStore(engine.store).get(previous)
    assert old["ended_at"] is not None and old["maps"] == 1


def test_new_session_has_no_inventory_and_next_reading_is_the_base(tmp_path):
    engine = FakeEngine(tmp_path)
    play_one_map(engine.tracker)
    engine.send(cmd="session_new", name="Farm de breach")
    assert engine.session_info()["name"] == "Farm de breach"
    tracker = engine.tracker
    assert tracker.last_inventory is None and tracker.session_stats(T0)["loot_divine"] == 0
    # Sem leitura na sessão nova, a grade antiga não serve de base: o mapa fica sem lucro inventado.
    at = T0 + timedelta(hours=1)
    tracker.feed(AreaGenerated(at, "MapPit", 21))
    tracker.feed(AreaLoaded(at, "MapPit", 21))
    tracker.feed(AreaGenerated(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.snapshot({"chaos": Stack(99, 0.1)})
    assert tracker.runs[0].missing_segments == 1 and tracker.runs[0].loot == {}
    play_one_map(tracker, T0 + timedelta(hours=2), seed=12)  # a leitura seguinte vira a base: 10 → 20
    assert tracker.runs[1].loot == {"chaos": Stack(10, 0.1)}


def test_continue_rename_and_delete_sessions(tmp_path):
    engine = ImagesEngine(tmp_path)
    engine.quality, engine.out, engine.crops = QualityStore(engine.store.db), tmp_path / "live", tmp_path / "crops"
    first = engine.session_id
    play_one_map(engine.tracker)
    engine.send(cmd="session_new")
    second = engine.session_id
    play_one_map(engine.tracker, T0 + timedelta(hours=1), seed=12)
    engine._persist()

    engine.send(cmd="session_activate", id=first)
    assert engine.session_id == first and [r.seed for r in engine.tracker.runs] == [11]
    assert engine.tracker.last_inventory is None
    engine.send(cmd="session_rename", id=second, name="  Segunda  ")
    sessions = {s["id"]: s for s in engine.emitted[-1]["sessions"]}
    assert sessions[second]["name"] == "Segunda" and sessions[second]["ended_at"] is not None

    engine.send(cmd="session_rename", id=second, name="   ")
    assert engine.emitted[-1]["type"] == "error"
    engine.send(cmd="session_delete", id=999)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.session.missing", "params": {},
        "message": "Sessão não encontrada.", "cmd": "session_delete"
    }

    engine.send(cmd="session_delete", id=second, confirm=True, protected=True, mark=engine._forget_preview(second)["mark"])
    assert engine.store.history(session_id=second) == [] and SessionStore(engine.store).get(second) is None
    engine.send(cmd="session_delete", id=first, confirm=True, protected=True,
                mark=engine._forget_preview(first)["mark"])  # a ativa: começa outra, zerada
    assert engine.session_id not in (first, second) and engine.tracker.runs == []
    assert engine.store.history() == []


def test_history_and_stats_are_filtered_by_session(tmp_path):
    engine = FakeEngine(tmp_path)
    first = engine.session_id
    for i in range(5):
        _save(engine, first, T0 + timedelta(minutes=10 * i), i, 1.0)
    engine.send(cmd="session_new")
    second = engine.session_id
    _save(engine, second, T0 + timedelta(hours=2), 50, 9.0)

    now = T0 + timedelta(hours=3)
    tracker = RunTracker()
    one = engine.stats.periods(first, tracker, now, False)["all"]
    two = engine.stats.periods(second, tracker, now, False)["all"]
    every = engine.stats.periods(None, tracker, now, False)["all"]
    assert (one["overall"]["runs"], two["overall"]["runs"], every["overall"]["runs"]) == (5, 1, 6)
    assert one["overall"]["p50"] == 1.0
    assert [r["seed"] for r in engine.store.history(session_id=second)] == [50]


def _save(engine, session_id, at, seed, loot):
    engine.store.save(Run(seed, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300,
                          loot={"divine": Stack(1, loot)}), session_id)


def _recent_previous(tmp_path, recent=None):
    first = FakeEngine(tmp_path)
    if recent is not None:
        first.store.set_setting("session_open_recent_min", str(recent))
    play_one_map(first.tracker, at=datetime.now().astimezone() - timedelta(minutes=12))
    first._persist()
    first.store.close()
    return first.session_id, FakeEngine(tmp_path)


def test_recent_session_continues_without_asking_and_says_so(tmp_path):
    """Uma pergunta por vez (caso 4 de abertura da sessão): mapa há menos de 30 min continua sem perguntar, com o aviso."""
    previous, engine = _recent_previous(tmp_path)
    assert engine.session_prompt is None and engine.session_id == previous
    assert engine.session_resumed["id"] == previous and engine.session_resumed["last_at"]
    assert engine.session_info()["open_recent"] == 30
    engine.send(cmd="session_new")
    assert engine.session_resumed is None  # o aviso some quando o jogador mexe nas sessões


def test_recent_window_zero_always_asks(tmp_path):
    previous, engine = _recent_previous(tmp_path, recent=0)
    assert engine.session_prompt["id"] == previous and engine.session_resumed is None
    engine.send(cmd="session_open_recent", value=15)
    assert engine.open_recent == 15
    engine.send(cmd="session_open_recent", value=7)
    assert engine.emitted[-1]["type"] == "error" and engine.open_recent == 15
