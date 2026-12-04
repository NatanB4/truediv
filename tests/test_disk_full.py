"""M4 do QA do motor: disco cheio chega ao jogador como disco cheio, e nada do que foi lido se perde calado.

O SQLite sem espaço é de verdade (`max_page_count` no tamanho do arquivo); o arquivo sem espaço é um `OSError 28` no
meio da escrita.
"""

from datetime import timedelta
import os
import sqlite3
from types import SimpleNamespace

import pytest

from test_db_locked import ARRIVAL, PIECE, capture_ready, errors, key_of, states, unknown_frame, watched
from test_engine_capture import HIDEOUT, T0
from test_late_read import IN_HIDEOUT, IN_MAP, _engine_at_the_return, _saved, open_engine
from test_nothing_half_done import ask
from truediv import atomic_file, capture, db_backup, engine_capture
from truediv.atomic_file import write_atomic
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.engine_capture import CAPTURE_FAILED, IMAGE_FULL, IMAGE_ONLY, IMAGE_UNSAVED
from truediv.engine_data import DISK_FULL_REPORT
from truediv.engine_guard import DISK_FULL
from truediv.engine_screen import DB_RETRY_SECONDS
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack


def no_space(*args, **kwargs):
    raise OSError(28, "No space left on device")


def fill_database(engine):
    """O banco não pode crescer nem uma página."""
    db = engine.store.db
    db.execute(f"PRAGMA max_page_count = {db.execute('PRAGMA page_count').fetchone()[0]}")


def free_space(engine):
    engine.store.db.execute("PRAGMA max_page_count = 1073741823")
    engine.now += DB_RETRY_SECONDS + 1


def big_inventory():
    return {f"item-{index}": Stack(1, 0.1) for index in range(4000)}


def count_runs(engine):
    return engine.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]


def messages(engine):
    return [m["message"] for m in engine.sent if m.get("type") == "log"]


# A imagem da volta
@pytest.mark.parametrize(("error", "message"), [(OSError(28, "No space left on device"), IMAGE_FULL),
                                                (PermissionError(13, "negado"), IMAGE_UNSAVED)])
def test_image_that_does_not_save_says_that_the_read_and_the_loot_are_in(tmp_path, monkeypatch, error, message):
    engine = watched(_engine_at_the_return(tmp_path))
    capture_ready(engine, monkeypatch)

    def broken(*args):
        raise error

    monkeypatch.setattr(engine_capture, "save_capture", broken)
    engine._capture_return(ARRIVAL, SimpleNamespace())
    assert messages(engine)[-1] == message  # antes: "não foi possível capturar ou salvar o inventário: OSError"
    assert not any(type(error).__name__ in text for text in messages(engine))  # nunca o tipo cru na tela
    assert engine.capture_status["phase"] == "done"
    assert "Traceback" in (tmp_path / "truediv.log").read_text(encoding="utf-8")
    engine.store.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)


def return_without_image(engine, monkeypatch, error, quality):
    """A captura da volta que lê a grade com `quality` e não consegue gravar a imagem."""
    capture_ready(engine, monkeypatch)
    monkeypatch.setattr(engine, "_assess", lambda grid, result: Assessment(quality, blank=int(quality is Quality.PARTIAL)))

    def broken(*args):
        raise error

    monkeypatch.setattr(engine_capture, "save_capture", broken)
    engine._capture_return(ARRIVAL, SimpleNamespace())


IMAGE_ERRORS = [OSError(28, "No space left on device"), PermissionError(13, "negado")]


@pytest.mark.parametrize("error", IMAGE_ERRORS, ids=["full", "denied"])
def test_partial_return_without_image_does_not_say_that_the_loot_is_in(tmp_path, monkeypatch, error):
    engine = watched(_engine_at_the_return(tmp_path))
    return_without_image(engine, monkeypatch, error, Quality.PARTIAL)
    assert engine.capture_status["phase"] == "pending" and engine.tracker.pending and not engine.tracker.runs[-1].loot
    assert messages(engine)[-1] == IMAGE_ONLY == "A imagem da captura não foi salva."
    assert not any("loot entrou" in text for text in messages(engine))
    assert "Traceback" in (tmp_path / "truediv.log").read_text(encoding="utf-8")
    engine.store.close()
    assert _saved(tmp_path)[0] == {}


@pytest.mark.parametrize("error", IMAGE_ERRORS, ids=["full", "denied"])
def test_return_without_base_and_without_image_does_not_say_that_the_loot_is_in(tmp_path, monkeypatch, error):
    engine = watched(open_engine(tmp_path))
    for area, seed, minute in (("MapPit", 7, 10), (HIDEOUT, 1, 15)):  # nenhuma leitura antes do mapa
        for event in (AreaGenerated, AreaLoaded):
            engine.tracker.feed(event(T0 + timedelta(minutes=minute), area, seed))
    assert engine.tracker.pending
    return_without_image(engine, monkeypatch, error, Quality.COMPLETE)
    assert engine.capture_status["phase"] == "base" and not engine.tracker.runs[-1].loot
    assert messages(engine)[-1] == IMAGE_ONLY and not any("loot entrou" in text for text in messages(engine))
    engine.store.close()


@pytest.mark.parametrize(("error", "message"), [(OSError(28, "No space left on device"), DISK_FULL),
                                                (ValueError("grade ilegível"), CAPTURE_FAILED)])
def test_return_that_was_not_read_says_so_and_leaves_the_entry_waiting(tmp_path, monkeypatch, error, message):
    engine = watched(_engine_at_the_return(tmp_path))
    capture_ready(engine, monkeypatch)

    def broken(grid):
        raise error

    monkeypatch.setattr(engine, "_read_grid", broken)
    engine._capture_return(ARRIVAL, SimpleNamespace())
    assert messages(engine)[-1] == message and engine.capture_status["phase"] == "failed"
    assert engine.tracker.pending and engine.tracker.runs[-1].loot == {}
    engine.store.close()


def test_image_cut_by_a_full_disk_leaves_no_half_file_behind(tmp_path, monkeypatch):
    frame, result = unknown_frame()
    out = tmp_path / "live"
    out.mkdir()
    arrival = capture.HideoutArrival(1, "MapPit", 7)
    capture.save_capture(frame, arrival, None, out, result)
    assert sorted(path.suffix for path in out.iterdir()) == [".json", ".png"]
    for name in ("fsync", "replace"):
        with monkeypatch.context() as patch:
            patch.setattr(atomic_file.os, name, no_space)
            with pytest.raises(OSError):
                capture.save_capture(frame, arrival, None, out, result)
        assert len(list(out.iterdir())) == 2, name


def test_file_that_already_existed_survives_a_write_cut_in_the_middle(tmp_path, monkeypatch):
    target = tmp_path / "x.json"
    write_atomic(target, b"antigo")
    real = os.fdopen

    class Cut:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:3])
            no_space()

    monkeypatch.setattr(atomic_file.os, "fdopen", lambda handle, mode: Cut(real(handle, mode)))
    with pytest.raises(OSError):
        write_atomic(target, b"novo conteudo")
    assert target.read_bytes() == b"antigo" and list(tmp_path.iterdir()) == [target]


def test_write_is_whole_before_it_gets_the_name(tmp_path, monkeypatch):
    seen = []
    real = os.replace
    monkeypatch.setattr(atomic_file.os, "fsync", lambda fd: seen.append("fsync"))
    monkeypatch.setattr(atomic_file.os, "replace", lambda a, b: (seen.append("replace"), real(a, b)))
    write_atomic(tmp_path / "x", b"dados")
    assert seen == ["fsync", "replace"] and (tmp_path / "x").read_bytes() == b"dados"


@pytest.mark.skipif(os.name != "nt", reason="Windows bloqueia a troca enquanto o destino está aberto")
@pytest.mark.parametrize("release", [True, False], ids=["reader-closes", "reader-stays"])
def test_replace_retries_while_destination_is_open(tmp_path, monkeypatch, release):
    target = tmp_path / "cache.json"
    target.write_bytes(b'{"version": 1}')
    other = tmp_path / ".other.tmp"
    other.write_bytes(b"outro escritor")
    pauses = []

    with target.open("rb") as reader:
        def pause(seconds):
            pauses.append(seconds)
            assert target.read_bytes() == b'{"version": 1}'
            if release:
                reader.close()

        monkeypatch.setattr(atomic_file, "sleep", pause)
        if release:
            write_atomic(target, b'{"version": 2}')
        else:
            with pytest.raises(PermissionError):
                write_atomic(target, b'{"version": 2}')

    assert len(pauses) == (1 if release else 4)
    assert target.read_bytes() == (b'{"version": 2}' if release else b'{"version": 1}')
    assert other.read_bytes() == b"outro escritor"
    assert set(tmp_path.iterdir()) == {target, other}


# O banco cheio
def test_return_with_the_database_full_is_kept_and_saved_with_its_link_when_there_is_room(tmp_path):
    engine = watched(_engine_at_the_return(tmp_path))
    fill_database(engine)
    frame, result = unknown_frame()
    engine._snapshot(result, "volta", {}, 1.0, frame, Assessment(Quality.COMPLETE),
                     inventory={"chaos": Stack(14, 0.1), **big_inventory()})
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 0 and run.loot["chaos"].quantity == 4  # antes: gravava o loot sem a leitura
    assert errors(engine) == [DISK_FULL] and len(engine._late_reads) == 1  # antes: só uma linha no log
    for _ in range(3):  # continua cheio: segue esperando, sem repetir o aviso
        engine.now += DB_RETRY_SECONDS + 1
        engine._retry_writes()
    assert errors(engine) == [DISK_FULL] and engine.store.history()[0]["loot"] == {}
    assert engine.store.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    free_space(engine)
    engine._retry_writes()
    assert engine._late_reads == [] and engine._unsaved == {}
    engine.store.close()
    loot, missing, linked = _saved(tmp_path)
    assert loot["chaos"] == 4 and len(loot) == 4001 and (missing, linked) == (0, 1)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert reopened.tracker.runs[-1].missing_segments == 0
    reopened.store.close()


@pytest.mark.parametrize("switch_session", [False, True])
def test_crop_that_does_not_fit_on_the_disk_waits_with_its_read(tmp_path, monkeypatch, switch_session):
    engine = watched(open_engine(tmp_path))
    from datetime import timedelta

    import numpy as np

    from test_engine_capture import HIDEOUT, T0
    from test_late_read import GH, GW
    from truediv import engine_late
    from truediv.contracts import SnapshotResult
    from truediv.log_watcher import AreaGenerated, AreaLoaded

    complete, blank = Assessment(Quality.COMPLETE), np.full((GH, GW, 3), 20, np.uint8)
    engine._snapshot(SnapshotResult(), "passiva", {}, 1.0, blank, complete, inventory={"chaos": Stack(10, 0.1)})
    at = T0 + timedelta(minutes=10)
    for event in (AreaGenerated(at, "MapPit", 7), AreaLoaded(at, "MapPit", 7),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        engine.tracker.feed(event)
    frame, result = unknown_frame()
    engine._last_unidentified = (PIECE,)
    active = engine.session_id
    with monkeypatch.context() as patch:
        patch.setattr(engine_late, "save_crop", no_space)
        engine._snapshot(result, "volta", {}, 1.0, frame, complete,
                         inventory={"chaos": Stack(14, 0.1), UNIDENTIFIED_UNIQUE_KEY: Stack(1, 0.0)})
        run = engine.tracker.runs[-1]
        assert run.missing_segments == 0 and errors(engine) == [DISK_FULL] and len(engine._late_reads) == 1
        assert engine.store.history() == []  # o mapa espera a leitura que o explica
        assert states(engine)[-1]["db_pending"] == 2
        if switch_session:
            assert ask(engine, "session_new") is False and DISK_FULL in errors(engine)
            assert engine.session_id == active and not engine.store.db.in_transaction
            assert engine.quality.entries(key_of(run)) == [] and len(engine._late_reads) == 1
    free_space(engine)
    if switch_session:
        assert ask(engine, "session_new") is False and errors(engine) == []
        assert engine.session_id != active and engine._late_reads == []
        saved, = engine.sessions.runs(active)
        assert saved.ended_at is not None and saved.loot["chaos"].quantity == 4
    else:
        engine._retry_writes()
    cells = engine.quality.cells(key_of(run))
    assert [(c["row"], c["col"]) for c in cells] == [(2, 3)] and os.path.getsize(cells[0]["image"]) > 0
    assert [p["candidates"] for p in engine.picks.pending(key_of(run))] == [["Astramentis"]]
    assert engine.quality.entries(key_of(run))[0].loot["chaos"].quantity == 4
    engine.store.close()


def test_maps_that_do_not_fit_wait_in_memory_and_the_bank_stays_whole(tmp_path):
    from datetime import timedelta

    from test_engine_capture import T0
    from truediv.log_watcher import AreaGenerated, AreaLoaded

    engine = watched(open_engine(tmp_path))
    fill_database(engine)
    for index in range(60):
        at = T0 + timedelta(minutes=10 * index)
        engine.tracker.feed(AreaGenerated(at, "MapPit", index + 1))
        engine.tracker.feed(AreaLoaded(at, "MapPit", index + 1))
        engine.tracker.runs[-1].loot = {"chaos": Stack(index + 1, 0.1), "x" * 500: Stack(1, 0.1)}
        engine._persist()
    assert errors(engine) == [DISK_FULL] and engine._unsaved
    saved = count_runs(engine)
    assert 0 < len(engine._unsaved) and saved < 60
    assert engine.store.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    free_space(engine)
    engine._retry_writes()
    assert engine._unsaved == {} and count_runs(engine) == 60
    quantities = engine.store.db.execute("SELECT seed, json_extract(loot_json, '$.chaos[0]') FROM runs ORDER BY seed").fetchall()
    assert quantities == [(seed, seed) for seed in range(1, 61)]
    engine.store.close()


def test_command_with_the_disk_full_says_disk_full(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))

    def full(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(engine.quality, "cells", full)
    monkeypatch.setattr(engine.store, "save_profile", full)
    run = engine.tracker.runs[-1]
    profile = {"name": "QA", "components": [{"kind": "manual", "label": "x", "price": 1, "unit": "div", "quantity": 1}]}
    for command in ({"cmd": "run_check", "started_at": run.started_at.isoformat(), "seed": run.seed},
                    {"cmd": "profile_save", "profile": profile}):
        engine.commands.put(command)
    engine._handle_commands()
    assert errors(engine) == [DISK_FULL, DISK_FULL] and not engine.store.db.in_transaction
    engine.store.close()


def test_report_that_does_not_fit_says_disk_full_and_leaves_no_half_zip(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    target = tmp_path / "relatorio.zip"
    target.write_bytes(b"relatorio anterior")
    monkeypatch.setattr(atomic_file.os, "fsync", no_space)
    engine.commands.put({"cmd": "support_bundle", "path": str(target)})
    engine._handle_commands()
    answer = [m for m in engine.sent if m["type"] == "support_bundle"][-1]
    assert answer == {
        "type": "support_bundle", "ok": False,
        "code": "engine.support.disk_full", "params": {},
        "message": DISK_FULL_REPORT
    }
    assert target.read_bytes() == b"relatorio anterior" and not list(tmp_path.glob("*.tmp"))
    engine.store.close()


def test_daily_copy_without_room_tells_the_player_and_does_not_fill_the_log(tmp_path, monkeypatch):
    engine = watched(_engine_at_the_return(tmp_path))
    monkeypatch.setattr(db_backup.os, "fsync", no_space)
    for minute in range(5):  # a tentativa volta a cada minuto, e o motor segue gravando os mapas
        engine._backup_job.next_check = 0.0
        engine._engine_guard._told.clear()
        engine._daily_backup(False)
        engine._persist()
    assert errors(engine) == [DISK_FULL]
    text = (tmp_path / "truediv.log").read_text(encoding="utf-8")
    assert text.count("Cópia diária do banco não feita") == 1
    assert list((tmp_path / "backups").iterdir()) == []
    monkeypatch.undo()
    engine._backup_job.next_check = 0.0
    engine._daily_backup(False)
    assert len(list((tmp_path / "backups").glob("*-daily.db"))) == 1
    engine.store.close()


# O temporário do arquivo inteiro
def test_folder_without_permission_is_told_at_the_first_try(tmp_path, monkeypatch):
    """O `mkstemp` no Windows trata a recusa como nome repetido e tenta `os.TMP_MAX` nomes (2.147.483.647 no 3.12)."""
    tries = []

    def denied(*args, **kwargs):
        tries.append(args)
        raise PermissionError(13, "negado")

    monkeypatch.setattr(atomic_file.os, "open", denied)
    with pytest.raises(PermissionError):
        atomic_file.write_atomic(tmp_path / "relatorio.zip", b"x")
    assert len(tries) == 1 and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("taken", [0, 1, 19, 20, 1000])
def test_temporary_name_that_exists_is_changed_a_limited_number_of_times(tmp_path, monkeypatch, taken):
    real, tries = atomic_file.os.open, []

    def busy(path, flags, *args):
        tries.append(path)
        if len(tries) <= taken:
            raise FileExistsError(17, "existe")
        return real(path, flags, *args)

    monkeypatch.setattr(atomic_file.os, "open", busy)
    target = tmp_path / "relatorio.zip"
    if taken >= 20:
        with pytest.raises(FileExistsError):
            atomic_file.write_atomic(target, b"novo")
        assert list(tmp_path.iterdir()) == [] and len(tries) == 20
        return
    atomic_file.write_atomic(target, b"novo")
    assert target.read_bytes() == b"novo" and list(tmp_path.iterdir()) == [target]
    assert len(set(tries)) == len(tries) == taken + 1


def test_file_of_someone_else_with_the_temporary_name_is_never_written(tmp_path, monkeypatch):
    monkeypatch.setattr(atomic_file.secrets, "token_hex", lambda size: "fixo")
    other = tmp_path / ".fixo.tmp"
    other.write_bytes(b"de outro programa")
    with pytest.raises(FileExistsError):
        atomic_file.write_atomic(tmp_path / "relatorio.zip", b"x")
    assert other.read_bytes() == b"de outro programa" and [p.name for p in tmp_path.iterdir()] == [".fixo.tmp"]


def test_bytes_are_written_as_they_are(tmp_path):
    data = b"linha\nlinha\r\n\x1afim" * 100
    atomic_file.write_atomic(tmp_path / "x.zip", data)
    assert (tmp_path / "x.zip").read_bytes() == data
