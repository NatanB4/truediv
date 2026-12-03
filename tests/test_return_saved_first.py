"""A volta é gravada antes da captura dela: a captura pode levar segundos, e o motor pode morrer no meio.

O motor de verdade, com o laço de verdade (`Engine.run`) e o banco em arquivo. A morte é de mentira (uma exceção que
ninguém segura e a conexão fechada sem commit), em cada ponto: antes e depois de cada comando que grava e de cada
commit, na captura e no fim da volta do laço. O que ficou é lido por outra conexão e pelo motor reaberto.
"""

import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from test_clock_reopen import Game
from test_db_locked import Lock
from test_log_clock import CRYPT, HOME, PIT
from truediv import engine as engine_module, engine_capture
from truediv.capture import Capture, Outcome
from truediv.contracts import SnapshotResult
from truediv.engine_late import LateRead
from truediv.engine_screen import DB_BUSY_MS, DB_RETRY_SECONDS
from truediv.log_clock import JUMP
from truediv.read_quality import Assessment, Quality
from truediv.runs import ReturnRead, Stack

HALF, WHOLE = "map_known", "map_in_one_batch"  # o mapa já gravado na entrada, ou inteiro no lote da volta
NOTHING = {HALF: [(7, 0, None, 0, 0, 1, 0.5)], WHOLE: []}  # o que havia no banco antes da volta
PROVED = [(7, 5, None, 0, 0, 1, 0.5)]  # o que o log provou: 5 min de mapa, uma entrada, sem a volta lida
READ = [(7, 5, None, 4, 0, 1, 0.5)]  # e a volta lida


class Died(BaseException):
    pass


def dies(*args):
    raise Died


class Back(Game):
    """No mapa há 5 minutos, com a base lida (10 chaos). `steps` guarda o que o motor fez, em ordem."""

    def __init__(self, tmp_path, monkeypatch, scene=HALF):
        super().__init__(tmp_path, monkeypatch)
        self.monkeypatch, self.steps, self.dies_at, self.sent = monkeypatch, [], None, []
        self.on_capture = self.on_poll = lambda: None
        self.ready()
        self.play(self.read(10))
        self.go(PIT, poll=scene == HALF)
        if scene == HALF:
            self.feed()
        self.wait(minutes=5, poll=scene == HALF)
        frame = np.full((262, 630, 3), 20, np.uint8)

        def capture(*args):
            self.step("capture")
            self.on_capture()
            return Capture(Outcome.CAPTURED_OPEN, frame)

        monkeypatch.setattr(engine_capture, "capture_grid", capture)
        monkeypatch.setattr(engine_capture, "save_capture", lambda *args: None)

    def ready(self):
        engine = self.engine
        engine.emit = self.sent.append
        engine.mono = lambda: self.mono
        engine._read_grid = lambda frame: (SnapshotResult(), {"chaos": Stack(14, 1.0)}, 1.0)
        engine._assess = lambda frame, result: Assessment(Quality.COMPLETE)
        engine._prune_captures = engine._apply_inventory_key = lambda: None
        engine.health.check_screen = lambda: None
        engine._handle_commands = lambda: self.on_poll()  # começo da volta do laço, depois do primeiro estado da tela
        engine._backup_job.next_check = float("inf")

    def step(self, name):
        self.steps.append(name)
        if self.dies_at == len(self.steps) - 1:
            raise Died

    def watch(self):
        """Antes de cada comando que grava, e antes e depois de cada commit: em todos o motor pode morrer."""
        game, db = self, self.engine.store.db

        class Watched:
            def __getattr__(self, name):
                value = getattr(db, name)
                if name not in ("execute", "executemany", "commit"):
                    return value

                def call(*args):
                    if name != "commit" and args[0].lstrip()[:6].upper() not in ("INSERT", "UPDATE", "DELETE"):
                        return value(*args)
                    what = "commit" if name == "commit" else " ".join(args[0].split()[:3])
                    game.step(f"{what}:before")
                    found = value(*args)
                    if name == "commit":  # depois de um comando é o mesmo que antes do commit dele
                        game.step("commit:after")
                    return found
                return call

            def __enter__(self):
                return db.__enter__()

            def __exit__(self, *args):
                return db.__exit__(*args)

        for owner in (self.engine.store, self.engine.quality, self.engine.notices):
            owner.db = Watched()

    def back(self):
        """O jogador volta ao Hideout e o laço dá uma volta. Devolve True se o motor morreu nela."""
        self.go(HOME, poll=False)

        def end(seconds):
            self.step("end")
            raise Died

        self.monkeypatch.setattr(engine_module, "time", SimpleNamespace(sleep=end, monotonic=lambda: self.mono))
        desktop = SimpleNamespace(focused_window=lambda pid: 1, game_alive=lambda pid: True)
        try:
            self.engine.run(desktop)
        except Died:
            return self.dies_at is not None and self.dies_at < len(self.steps)
        return False

    def links(self):
        db = sqlite3.connect(self.folder / "truediv.db")
        try:
            return db.execute("SELECT COUNT(*) FROM inventory_reads WHERE run_started_at IS NOT NULL").fetchone()[0]
        finally:
            db.close()

    def told(self):
        return [m["message"] for m in self.sent if m.get("type") in ("error", "notice")]

    def timeout(self):
        return self.engine.store.db.execute("PRAGMA busy_timeout").fetchone()[0]


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def new(scene=HALF):
        folder = tmp_path / str(len(made))
        folder.mkdir()
        made.append(Back(folder, monkeypatch, scene))
        return made[-1]

    yield new
    for game in made:
        if game.engine is not None:
            game.engine.store.close()


def reopened(game):
    """O motor sobe de novo, com o jogador no Hideout. Devolve (seed, loot, entradas marcadas) de cada mapa."""
    game.crash()
    game.steps, game.dies_at = [], None
    game.wait(minutes=1)
    game.open()
    found = [(row[0], row[3], row[4]) for row in game.maps()]
    game.crash()
    return found


@pytest.mark.parametrize("scene", [HALF, WHOLE])
def test_engine_that_dies_in_the_capture_keeps_what_the_log_proved(make, scene):
    game = make(scene)
    assert game.maps() == NOTHING[scene]
    game.on_capture = dies
    game.back()
    assert game.steps == ["capture"] and game.maps() == PROVED
    assert reopened(game) == [(7, 0, 1)]  # a volta que ninguém leu fica marcada
    assert game.maps()[0][1] == 5


@pytest.mark.parametrize("scene", [HALF, WHOLE])
def test_death_before_and_after_each_write_never_leaves_half_of_the_return(make, scene):
    """Com o banco livre. Antes do primeiro commit fica o que havia; depois dele o tempo, a entrada e a volta ficam."""
    point, seen, died = 0, set(), True
    while died:
        game = make(scene)
        game.watch()
        game.dies_at = point
        died = game.back()
        steps, rows, linked = list(game.steps), game.maps(), game.links()
        first = steps.index("INSERT INTO runs:before") if "INSERT INTO runs:before" in steps else len(steps)
        saved = "commit:after" in steps[first:]
        assert ("capture" in steps) <= saved, steps  # nunca chega à captura sem ter gravado
        assert rows == (READ if linked else PROVED if saved else NOTHING[scene]), steps
        if died and (saved, linked) not in seen:  # o que o motor reaberto acha disto
            assert reopened(game) == [(7, 4 * linked, 1 - linked)] * len(rows), steps
        seen.add((saved, linked))
        point += 1
    assert seen == {(False, 0), (True, 0), (True, 1)} and linked == 1


@pytest.mark.parametrize("scene", [HALF, WHOLE])
@pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE", "READER"])
def test_death_with_the_database_locked_leaves_what_there_was(make, scene, kind):
    """Com o banco ocupado a captura segue, sem nada na tela antes dela, e o que não gravou não fica pela metade."""
    point, died = 0, True
    while died:
        game = make(scene)
        game.watch()
        game.engine.store.db.execute("PRAGMA busy_timeout = 0")
        game.dies_at, locks, seen = point, [], []
        game.on_poll = lambda: locks.append(Lock(game.folder, kind))
        game.on_capture = lambda: seen.append((game.told(), game.engine.db_quiet()))
        died = game.back()
        assert seen in ([], [([], False)])  # nem aviso, nem intervalo: a captura é a de sempre
        assert died or "capture" in game.steps
        locks[0].release()
        assert game.maps() == NOTHING[scene] and game.links() == 0
        if died:
            assert reopened(game) == [(7, 0, 1)] * len(NOTHING[scene])
        point += 1
    assert point > 2
    game.dies_at = None
    game.mono += DB_RETRY_SECONDS + 1
    game.engine._retry_writes()
    assert game.maps() == READ and game.links() == 1


@pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE", "READER"])
def test_lock_that_ends_during_the_capture_is_never_noticed(make, kind):
    game = make()
    locks = []
    game.on_poll = lambda: locks.append(Lock(game.folder, kind))
    game.on_capture = lambda: locks[0].release()
    game.back()
    assert game.maps() == READ and game.links() == 1 and game.told() == []
    assert not game.engine._unsaved and not game.engine._late_reads and not game.engine.db_quiet()


@pytest.mark.parametrize("trouble", [None, "EXCLUSIVE", "READER", OverflowError("não cabe"),
                                     sqlite3.DatabaseError("ilegível")], ids=str)
def test_attempt_before_the_capture_never_waits_and_gives_the_wait_back(make, monkeypatch, trouble):
    game = make()
    engine, waits = game.engine, []
    assert game.timeout() == DB_BUSY_MS
    engine.store.db.execute("PRAGMA busy_timeout = 1234")
    locks = []
    if isinstance(trouble, str):
        game.on_poll = lambda: locks.append(Lock(game.folder, trouble))
    real = engine.store.save

    def save(run, session):
        waits.append(game.timeout())
        if isinstance(trouble, Exception):
            raise trouble
        real(run, session)

    monkeypatch.setattr(engine.store, "save", save)

    def captured():
        waits.append((game.timeout(), engine.store.db.in_transaction))
        for lock in locks:
            lock.release()
        raise Died

    game.on_capture = captured
    game.back()
    assert game.steps == ["capture"] and waits == [0, (1234, False)]
    assert game.maps() == (PROVED if trouble is None else NOTHING[HALF])
    text = (game.folder / "truediv.log").read_text(encoding="utf-8")
    assert ("antes da captura" in text) is (trouble is not None) and game.told() == []


def test_map_whose_return_waits_for_the_database_is_not_saved_without_it(make):
    """O loot nunca entra no banco sem a leitura que o explica."""
    game = make()
    lock = Lock(game.folder)
    game.engine.store.db.execute("PRAGMA busy_timeout = 0")
    game.back()
    run, = game.engine.tracker.runs
    assert run.loot and [late.back.run for late in game.engine._late_reads if late.back] == [run]
    lock.release()
    game.wait(minutes=1)
    game.go(PIT, poll=False)
    game.wait(minutes=1, poll=False)
    game.steps.clear()
    game.on_capture = dies
    game.back()
    assert run.entries == 2 and game.steps == ["capture"]
    assert game.maps() == NOTHING[HALF] and game.links() == 0


def test_only_the_map_whose_return_waits_is_left_for_later(make):
    game = make()
    run, = game.engine.tracker.runs
    other = SimpleNamespace(**vars(run), loot_divine=0.0)
    back = ReturnRead(other, 1, None, True, {}, None)
    game.engine._late_reads.append(LateRead(game.wall, "volta", game.engine.session_id, {}, [], (), 262, back=back))
    run.map_seconds = other.map_seconds = 300.0
    game.engine._save_proven([other])
    assert game.maps() == NOTHING[HALF]
    game.engine._save_proven([other, run])
    assert game.maps() == PROVED


def test_map_waits_for_the_count_of_the_tablets(make):
    """Mapa gravado sem a contagem dos tablets dele daria um uso a mais."""
    game = make(WHOLE)
    game.engine.publish(force=True)
    game.engine._strategy.changed = {"tablet_uses": "{}"}
    game.on_capture = dies
    game.back()
    assert game.steps == ["capture"] and game.maps() == []


@pytest.mark.parametrize("dies_in", ["save", "capture"])
def test_clock_jump_is_saved_with_the_map_before_the_capture(make, monkeypatch, dies_in):
    """O relógio salta no mapa e o motor morre na captura, ou entre as duas gravações: o mesmo mapa é reconhecido."""
    game = make()
    game.jump(seconds=600 + JUMP.seconds)
    game.tail.poll()
    with monkeypatch.context() as patch:
        if dies_in == "save":
            patch.setattr(game.engine.store, "save", dies)  # entre a gravação do salto e a do mapa
        else:
            game.on_capture = dies
        game.back()
    assert game.setting() and game.maps() == (NOTHING[HALF] if dies_in == "save" else PROVED)
    game.crash()
    game.wait(minutes=1)
    game.open()
    game.play(game.read(14), PIT, 1, HOME, game.read(16))
    (seed, inside, _, loot, missing, entries, _), = game.maps()
    assert (seed, loot, missing, entries) == (7, 2, 1, 2)
    assert inside == (1 if dies_in == "save" else 6)


def test_new_map_in_the_batch_saves_the_one_before_it_too(make):
    """O lote fecha um mapa e traz outro inteiro: os dois ficam."""
    game = make()
    game.go(CRYPT, poll=False)
    game.wait(minutes=3, poll=False)
    game.on_capture = dies
    game.back()
    assert [(row[0], row[1], row[2]) for row in game.maps()] == [(7, 5, 5), (8, 3, None)]


def test_only_the_map_the_log_changed_is_written_before_the_capture(make, monkeypatch):
    """O anterior já está gravado: um commit a menos entre a volta e a captura."""
    game = make()
    game.play(CRYPT, 2)
    saved, real = [], game.engine.store.save
    monkeypatch.setattr(game.engine.store, "save", lambda run, session: (saved.append(run.seed), real(run, session)))
    game.on_capture = lambda: saved.append("capture")
    game.back()
    assert saved[:2] == [8, "capture"] and set(saved[2:]) == {7, 8}


def test_slow_disk_before_the_capture_counts_against_the_proof_of_the_return(make, monkeypatch):
    """O jogador pode ter tirado itens do baú enquanto o disco demorava: a volta nunca é firme sem prova."""
    game = make()
    real = game.engine.store.save

    def slow(run, session):
        game.mono += 1.0
        real(run, session)

    monkeypatch.setattr(game.engine.store, "save", slow)
    game.back()
    assert game.maps()[0][3:5] == (0, 1)
