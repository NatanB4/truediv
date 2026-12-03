"""Restaurar uma cópia do banco não reativa uma autorização velha de apagar capturas da volta.

A proteção da prova cega e a retenção ficam no banco, mas as capturas ficam na pasta, que a restauração não troca.
Antes, restaurar uma cópia feita com a proteção desligada e retenção de 7 dias fazia a abertura seguinte apagar, sem
confirmação, as capturas que o banco atual protegia. Depois de restaurar, a abertura só apaga o que apagaria com as
chaves do banco atual e também com as da cópia (na dúvida, o dado fica)."""

from datetime import UTC, datetime, timedelta
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from tests.test_engine_backups import FakeEngine
from tests.test_support_data import capture
from truediv import db_backup, db_recovery, engine_lock, retention
from truediv.engine_data import DataMixin
from truediv.store import RunStore

KEYS = (retention.PROTECT_SETTING, retention.RETENTION_SETTING)


class Opening(DataMixin):
    """A abertura do motor: só a retenção das capturas (engine.run → `_prune_captures`)."""

    def __init__(self, db, out):
        self.store, self.out = RunStore(db), out

    def log(self, *_args, **_kwargs):
        pass


def _keys(store, protect, days):
    for key, value in zip(KEYS, (protect, days), strict=True):
        store.set_setting(key, value)


def _setup(tmp_path, current, copy, copy_at):
    """Banco atual com as chaves `current`, cópia com as chaves `copy` e capturas de 20 e 40 dias na pasta."""
    db, out = tmp_path / "data" / "truediv.db", tmp_path / "live"
    out.mkdir()
    store = RunStore(db)
    _keys(store, *copy)
    made = db_backup.backup(store.db, db_backup.folder_for(db), "manual", copy_at)
    _keys(store, *current)
    store.close()
    now = datetime.now(UTC)
    files = {age: capture(out, now - timedelta(days=age), 7) for age in (20, 40)}
    return db, out, made, files


def _restore(route, db, made, monkeypatch):
    if route == "engine":
        engine = FakeEngine(db)
        assert engine.send(cmd="backup_restore", name=made.name, confirm=True) is True
        assert engine.emitted[-1]["type"] == "backup_restored"
    elif route == "cli":
        monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
        assert db_backup.main(["--db", str(db), "restore", made.name, "--yes"]) == 0
    else:
        monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
        assert db_recovery.main(["--db", str(db), "restore", made.name]) == 0


def _open(db, out, times=2):
    for _ in range(times):  # abertura repetida
        opening = Opening(db, out)
        try:
            opening._prune_captures()
        finally:
            opening.store.close()


NOW = datetime.now()
# (atual, cópia) -> idades que ficam depois de restaurar e abrir
CASES = [
    ((None, None), ("0", "7"), {20, 40}),  # o defeito: atual protegido, cópia sem proteção
    (("1", "7"), ("0", "7"), {20, 40}),
    (("0", "0"), ("0", "7"), {20, 40}),  # atual guarda tudo
    (("0", "30"), ("0", "7"), {20}),  # o maior prazo
    (("0", "7"), (None, None), {20, 40}),  # cópia protegida
    (("0", "7"), ("0", "7"), set()),  # controle: as mesmas chaves dos dois lados apagam como antes
]


@pytest.mark.parametrize("route", ["engine", "cli", "recovery"])
@pytest.mark.parametrize(("current", "copy", "kept"), CASES)
@pytest.mark.parametrize("copy_at", [NOW - timedelta(days=60), NOW], ids=["copy_older", "copy_newer"])
def test_restore_never_widens_what_the_opening_deletes(tmp_path, monkeypatch, route, current, copy, kept, copy_at):
    db, out, made, files = _setup(tmp_path, current, copy, copy_at)
    _restore(route, db, made, monkeypatch)
    _open(db, out)
    assert {age for age, path in files.items() if path.exists()} == kept
    assert not list(db_backup.folder_for(db).glob("*.partial*")), "o temporário da troca não fica"


def test_restoring_the_pre_restore_back_and_opening_twice_changes_nothing(tmp_path, monkeypatch):
    db, out, made, files = _setup(tmp_path, (None, None), ("0", "7"), NOW - timedelta(days=60))
    saved = db_backup.restore(db, made)
    _open(db, out)
    db_backup.restore(db, saved)
    _open(db, out)
    assert all(path.exists() for path in files.values())


def test_old_copy_without_settings_restores_and_deletes_nothing(tmp_path):
    db, out, _, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    old = tmp_path / "old.db"
    with sqlite3.connect(old) as con:
        con.execute("CREATE TABLE runs (started_at TEXT NOT NULL, seed INTEGER NOT NULL, PRIMARY KEY (started_at, seed))")
    con.close()
    db_backup.restore(db, old)
    _open(db, out)
    assert all(path.exists() for path in files.values())


@pytest.mark.parametrize("damage", ["corrupt", "newer", "missing"])
def test_recovery_without_a_trusted_current_db_keeps_the_captures(tmp_path, monkeypatch, capsys, damage):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    if damage == "corrupt":
        raw = bytearray(db.read_bytes())
        raw[:100] = b"\xde\xad\xbe\xef" * 25
        db.write_bytes(bytes(raw))
    elif damage == "newer":
        with sqlite3.connect(db) as con:
            con.execute("PRAGMA user_version = 999")
        con.close()
    else:
        db.unlink()
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    assert db_recovery.main(["--db", str(db), "restore", made.name]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    _open(db, out)
    assert all(path.exists() for path in files.values()), "banco atual desconhecido: a proteção fica ligada"


def test_locked_db_at_the_opening_deletes_nothing(tmp_path):
    db, out, _, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    opening = Opening(db, out)
    opening.store.db.execute("PRAGMA busy_timeout = 100")
    holder = sqlite3.connect(db, timeout=0, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            opening._prune_captures()  # o motor cerca a fase (guard.run): o erro vai para o log e nada sai
    finally:
        holder.rollback()
        holder.close()
        opening.store.close()
    assert all(path.exists() for path in files.values())


def test_a_failure_while_preparing_the_copy_leaves_the_current_db_as_it_was(tmp_path, monkeypatch):
    db, out, made, files = _setup(tmp_path, (None, None), ("0", "7"), NOW)

    def broken(*_args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(retention, "keep_after_restore", broken)
    with pytest.raises(db_backup.BackupError, match="não foi possível aplicar a cópia") as error:
        db_backup.restore(db, made)
    assert isinstance(error.value.__cause__, sqlite3.OperationalError)
    with sqlite3.connect(db) as con:
        assert retention.capture_keys(con) == {}  # o banco atual não recebeu as chaves da cópia
    con.close()
    _open(db, out)
    assert all(path.exists() for path in files.values())
    assert not list(db_backup.folder_for(db).glob("*.partial*")), "o temporário da troca não fica"


class FakeLock:
    def __init__(self):
        self.held = True

    def release(self):
        self.held = False


def test_cli_holds_the_engine_lock_until_the_swap_and_refuses_a_db_that_changed_meanwhile(tmp_path, monkeypatch):
    """Revisão: a linha de comando soltava a trava antes de restaurar; uma recuperação no meio gravava a proteção e
    a troca a desligava de novo. Agora a trava fica até o fim, e o banco que mudou depois do preparo não é trocado."""
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    lock = FakeLock()
    monkeypatch.setattr(engine_lock, "hold", lambda: lock)
    prepare, seen = db_backup._stage, []

    def meanwhile(chosen, staged, current):
        prepare(chosen, staged, current)
        seen.append(lock.held)
        with sqlite3.connect(db) as other:  # outro programa grava a proteção entre o preparo e a troca
            other.execute("UPDATE settings SET value = '1' WHERE key = ?", (retention.PROTECT_SETTING,))
        other.close()

    monkeypatch.setattr(db_backup, "_stage", meanwhile)
    assert db_backup.main(["--db", str(db), "restore", made.name, "--yes"]) == 1
    assert seen == [True] and lock.held is False
    with sqlite3.connect(db) as con:
        assert retention.capture_keys(con)[retention.PROTECT_SETTING] == "1"
    con.close()
    _open(db, out)
    assert all(path.exists() for path in files.values())
    assert not list(db_backup.folder_for(db).glob("*.partial*"))


@pytest.mark.parametrize("value", ["\u00b2", "7.0", " 7", "-7", "9" * 40, "x"])
def test_unreadable_retention_is_keep_all_never_an_error(value):
    assert retention.retention_days(value) == 0


def test_recovery_with_an_unreadable_retention_restores_and_keeps_the_captures(tmp_path, monkeypatch):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "\u00b2"), NOW)
    db.write_bytes(b"broken sqlite" * 1024)
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    assert db_recovery.restore(db, made.name)["previous_state"] == "corrupt"
    assert db.exists() and not list(db.parent.glob("*.restoring*"))
    _open(db, out)
    assert all(path.exists() for path in files.values())


def test_any_failure_in_the_middle_of_a_recovery_puts_the_original_back(tmp_path, monkeypatch):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    db.write_bytes(b"broken sqlite" * 1024)
    before = db.read_bytes()

    def broken(*_args):
        raise ValueError("falha não prevista")

    monkeypatch.setattr(retention, "keep_after_restore", broken)
    with pytest.raises(Exception, match="falha não prevista"):
        db_recovery.restore(db, made.name)
    assert db.read_bytes() == before
    assert not list(db.parent.glob("*.restoring*")) and not list(made.parent.glob("*set_aside*"))


def test_rotation_removes_only_its_own_old_leftovers(tmp_path):
    import os

    folder = tmp_path / "backups"
    folder.mkdir()
    old = (datetime.now() - timedelta(days=2)).timestamp()
    names = {
        "truediv-20261101-100000-pre_restore.staged.partial": (old, False),  # sobra velha da troca
        "truediv-20261101-100000-daily.partial": (old, False),  # sobra velha da cópia
        "truediv-20261101-100000-daily.partial-journal": (old, False),
        "truediv-20261201-100000-pre_restore.staged.partial": (None, True),  # a troca em andamento
        "user-notes.partial.keep": (old, True),  # de outra pessoa
        "truediv-notas.partial": (old, True),  # fora do padrão exato
    }
    for name, (mtime, _) in names.items():
        path = folder / name
        path.write_bytes(b"x")
        if mtime:
            os.utime(path, (mtime, mtime))
    db_backup.rotate(folder)
    assert {path.name for path in folder.iterdir()} == {name for name, (_, kept) in names.items() if kept}


def test_a_temporary_file_is_never_a_copy_to_restore(tmp_path, monkeypatch):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    for suffix in (".staged.partial", ".partial", ".restoring"):
        temp = made.with_name(made.stem + suffix)
        temp.write_bytes(made.read_bytes())
        with pytest.raises(db_backup.BackupError, match="temporário"):
            db_backup.restore(db, temp)
        monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
        assert db_backup.main(["--db", str(db), "restore", temp.name, "--yes"]) == 1
        temp.unlink()


def test_a_protection_committed_after_the_last_check_is_never_overwritten(tmp_path, monkeypatch, capsys):
    """Revisão 2: outro programa confirmava a proteção depois da última conferência e a troca a sobrescrevia. Agora a
    conferência final e a troca acontecem com o banco atual travado, sem janela entre elas."""
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    writer = sqlite3.connect(db, timeout=0, isolation_level=None)
    prepare, open_copy = db_backup._stage, db_backup._readonly

    def meanwhile(chosen, staged, current):
        prepare(chosen, staged, current)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE settings SET value = '1' WHERE key = ?", (retention.PROTECT_SETTING,))

    def opening(path):
        if path.name.endswith(".staged.partial") and writer.in_transaction:
            writer.execute("COMMIT")  # confirma depois de todas as conferências de antes da troca
        return open_copy(path)

    monkeypatch.setattr(db_backup, "_stage", meanwhile)
    monkeypatch.setattr(db_backup, "_readonly", opening)
    try:
        assert db_backup.main(["--db", str(db), "restore", made.name, "--yes"]) == 1
    finally:
        writer.close()
    assert "tente de novo" in capsys.readouterr().out
    with sqlite3.connect(db) as con:
        assert retention.capture_keys(con)[retention.PROTECT_SETTING] == "1"
    con.close()
    _open(db, out)
    assert all(path.exists() for path in files.values())


def test_a_db_locked_by_another_program_is_a_plain_refusal(tmp_path, monkeypatch, capsys):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    before = db.read_bytes()
    monkeypatch.setattr(engine_lock, "hold", lambda: SimpleNamespace(release=lambda: None))
    monkeypatch.setattr(db_backup, "LOCK_SECONDS", 0.1)
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        assert db_backup.main(["--db", str(db), "restore", made.name, "--yes"]) == 1
    finally:
        holder.close()
    assert "travado" in capsys.readouterr().out
    assert db.read_bytes() == before and not list(made.parent.glob("*.partial*"))


@pytest.mark.parametrize("suffix", [".PARTIAL", ".STAGED.PARTIAL", ".Restoring"])
def test_a_temporary_in_any_case_is_never_a_copy(tmp_path, suffix):
    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    temp = made.with_name(made.stem + suffix)
    temp.write_bytes(made.read_bytes())
    with pytest.raises(db_backup.BackupError, match="temporário"):
        db_backup.restore(db, temp)


@pytest.mark.skipif(sys.platform != "win32", reason="no Windows, arquivo aberto sem partilha de exclusão não sai")
def test_a_reader_blocking_the_swap_does_not_leave_the_prepared_file(tmp_path, monkeypatch):
    from pathlib import Path

    db, out, made, files = _setup(tmp_path, ("0", "7"), ("0", "7"), NOW)
    db.write_bytes(b"broken sqlite" * 1024)
    before = db.read_bytes()
    target = db.with_name(db.name + ".restoring")
    check, unlink, readers = db_backup._check, Path.unlink, []

    def checked(path, *args, **kwargs):
        check(path, *args, **kwargs)
        if path == target:
            readers.append(path.open("rb"))  # um leitor (antivírus, indexador) segura o arquivo preparado

    def remove(path, *args, **kwargs):
        try:
            return unlink(path, *args, **kwargs)
        except PermissionError:
            if path == target and readers and not readers[-1].closed:
                readers[-1].close()  # o leitor solta logo depois
            raise

    monkeypatch.setattr(db_backup, "_check", checked)
    monkeypatch.setattr(Path, "unlink", remove)
    with pytest.raises(db_backup.BackupError):
        db_recovery.restore(db, made.name)
    for reader in readers:
        reader.close()
    assert db.read_bytes() == before and not list(db.parent.glob("*.restoring*"))
