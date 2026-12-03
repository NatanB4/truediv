"""Um lote do Client.txt precisa sobreviver à próxima abertura do banco."""

from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
from time import monotonic
from types import SimpleNamespace

import pytest

from test_late_read import IN_HIDEOUT, IN_MAP
from truediv import engine as engine_module


@pytest.mark.parametrize(("back", "locked"), [(False, False), (True, False), (True, True)],
                         ids=["in_map", "in_hideout", "locked_until_capture"])
def test_all_maps_from_one_log_poll_survive_on_disk(tmp_path, monkeypatch, back, locked):
    client = tmp_path / "Client.txt"
    client.touch()
    db = tmp_path / "maps.sqlite3"
    engine = engine_module.Engine(client, tmp_path / "cache", tmp_path / "live", db, lambda _: None, offline=True)
    seeds = (101, 102, 103)
    start = datetime.now().astimezone() - timedelta(minutes=30)
    lines = []
    for index, seed in enumerate(seeds):
        entered = start + timedelta(minutes=10 * index)
        lines.extend((entered, line.replace("240446755", str(seed))) for line in IN_MAP)
        if seed != seeds[-1] or back:
            lines.extend((entered + timedelta(minutes=5), line) for line in IN_HIDEOUT)
    client.write_text("".join(f"{at:%Y/%m/%d %H:%M:%S} 123794375 2caa22f9 [DEBUG Client 34116] {line}\n"
                              for at, line in lines), encoding="utf-8")

    def saved_maps():
        with closing(sqlite3.connect(db)) as reader:
            return reader.execute("SELECT seed, session_id, missing_segments FROM runs ORDER BY started_at").fetchall()

    before_capture = []

    def unfocused(_pid):
        before_capture[:] = saved_maps()
        lock.rollback()
        return False

    # Stop after one poll. The game window is absent, so no frame or key is needed.
    monkeypatch.setattr(engine_module, "time", SimpleNamespace(
        monotonic=monotonic, sleep=lambda _: engine.commands.put({"cmd": "quit"})))
    try:
        with closing(sqlite3.connect(db)) as lock:
            if locked:
                lock.execute("BEGIN IMMEDIATE")
            engine.run(SimpleNamespace(focused_window=unfocused))
        assert tuple(run.seed for run in engine.tracker.runs) == seeds
    finally:
        engine.store.close()

    assert saved_maps() == [(seed, engine.session_id, 1) for seed in seeds]
    if back:
        expected = [(101, engine.session_id, 1), (102, engine.session_id, 1), (103, engine.session_id, 0)]
        assert before_capture == ([] if locked else expected)
