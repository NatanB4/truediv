from contextlib import closing
import os
import sqlite3

from test_db_recovery import _good_db_with_backup, _run_engine_main
from truediv import db_recovery


def test_startup_cleans_only_stale_restore_stages_whose_owner_exited(tmp_path, monkeypatch, capsys):
    db, backup = _good_db_with_backup(tmp_path)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 999")
    ended = 31415
    prefix = f"truediv-20261208-140000-pre_restore-{ended}-{'a' * 32}"
    stale = f"{prefix}.staged.partial"
    legacy = "truediv-20261208-140000-pre_restore.staged.partial"
    keep = {
        f"{prefix}.staged.partial-journal",
        f"{prefix}.staged.partial.bak",
        f"truediv-20261208-140000-pre_restore-{os.getpid()}-{'a' * 32}.staged.partial",
        "user-notes.staged.partial",
        legacy,
    }
    for name in keep | {stale}:
        path = backup.parent / name
        path.write_bytes(b"fixture")
        os.utime(path, (1, 1))
    fresh = backup.parent / stale.replace("a" * 32, "b" * 32)
    fresh.touch()

    from truediv import restore_stage
    monkeypatch.setattr(restore_stage, "_owner_dead", lambda pid: pid == ended)
    for expected in (1, 0):
        code, lines = _run_engine_main(tmp_path, db, monkeypatch, capsys)
        assert code == db_recovery.DB_PROBLEM_EXIT
        assert sum(line["type"] == "restore_interrupted" for line in lines) == expected
        assert {p.name for p in backup.parent.iterdir()} == keep | {fresh.name, backup.name}
