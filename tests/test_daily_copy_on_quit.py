"""The daily backup waiting for a return read survives an earlier app close. It runs at shutdown with everything
saved, within a deadline, and never leaves a partial backup."""

from datetime import datetime, timedelta
import os
import sqlite3
import sys
import time

import pytest

from test_db_locked import Lock, watched
from test_engine_capture import HIDEOUT
from test_late_read import IN_HIDEOUT, IN_MAP, open_engine
from truediv import db_backup, engine_loop
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import Location, Stack

TZ = datetime.now().astimezone().tzinfo
PIT = 240446755


class Player:
    """The real engine with Client.txt controlled by the test and the Windows clock simulated (including backup time)."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.at = folder, datetime(2026, 11, 19, 20)
        player = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return player.at.replace(tzinfo=TZ).astimezone(tz) if tz else player.at

        for name, module in list(sys.modules.items()):
            if name.startswith("truediv.") and getattr(module, "datetime", None) is datetime:
                monkeypatch.setattr(module, "datetime", Clock)
        self.open(IN_HIDEOUT)
        self.area(HIDEOUT, 1)

    def open(self, lines):
        """Open the app with the game where Client.txt says it is."""
        self.engine = watched(open_engine(self.folder, *lines))

    def area(self, area, seed):
        at = self.at.replace(tzinfo=TZ)
        self.engine.tail.events = [AreaGenerated(at, area, seed), AreaLoaded(at, area, seed)]
        self.engine._feed_log()

    def read(self, count):
        self.engine.tracker.snapshot({"chaos": Stack(count, 0.1)}, self.at.replace(tzinfo=TZ))

    def to(self, day, hour, minute=0):
        self.at = datetime(2026, 11, day, hour, minute)

    def play(self, minutes):
        """`minutes` loop iterations, one per minute, using the same calculation as `Engine.run`."""
        engine = self.engine
        for _ in range(minutes):
            self.at += timedelta(minutes=1)
            engine.now += 60
            engine._backup_job.next_check = 0.0
            engine._daily_backup(engine.tracker.location in {Location.MAP, Location.LOADING} or engine._return_first())

    def quit(self):
        self.engine.commands.put({"cmd": "quit"})
        assert self.engine._handle_commands() is True
        self.engine.store.close()

    def copies(self, day):
        return sorted((self.folder / "backups").glob(f"truediv-202611{day}-*-daily.db"))

    def leftovers(self):
        return sorted((self.folder / "backups").glob("*.partial*"))

    def log(self):
        return (self.folder / "truediv.log").read_text(encoding="utf-8")


@pytest.fixture
def player(tmp_path, monkeypatch):
    player = Player(tmp_path, monkeypatch)
    player.read(10)
    player.play(1)
    assert len(player.copies(19)) == 1
    player.area("MapPit", PIT)
    return player


def after_midnight(player):
    """Cross midnight in the map, return, and spend 5 min in the Hideout without a return read."""
    player.to(19, 23, 50)
    player.play(20)
    player.area(HIDEOUT, 1)
    player.play(5)
    assert player.engine.tracker.pending and player.copies(20) == []  # the loop keeps waiting for the return


def rows(path):
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return db.execute("SELECT seed, ended_at FROM runs ORDER BY started_at").fetchall()
    finally:
        db.close()


def closed_map(player):
    seed, ended_at = rows(player.folder / "truediv.db")[0]
    return seed == PIT and ended_at is not None


def test_map_across_midnight_and_closed_five_minutes_after_the_return(player):
    after_midnight(player)
    player.quit()
    assert len(player.copies(20)) == 1 and len(player.copies(19)) == 1 and player.leftovers() == []
    assert rows(player.copies(20)[0]) == rows(player.folder / "truediv.db") and closed_map(player)


def test_session_that_opens_in_the_map_returns_and_closes(player):
    player.play(5)
    player.engine._persist()
    player.engine.store.close()  # crashed in the map
    player.to(20, 9)
    player.open(IN_MAP)
    assert player.engine.tracker.location is Location.MAP
    player.play(20)
    player.area(HIDEOUT, 1)
    player.play(5)
    assert player.engine.tracker.pending and player.copies(20) == []
    player.quit()
    assert len(player.copies(20)) == 1


def test_copy_of_the_day_is_not_made_twice(player):
    after_midnight(player)
    player.read(14)
    player.play(1)
    made = player.copies(20)
    player.area("MapPit", 2)
    player.area(HIDEOUT, 1)
    player.play(2)
    player.quit()
    assert len(made) == 1 and player.copies(20) == made and len(player.copies(19)) == 1  # the same backup, with no replacement


def test_return_read_before_the_next_check_and_closed(player):
    """The return was read and the app closed within the minute between checks."""
    after_midnight(player)
    player.read(14)
    assert player.engine._return_first() is False
    player.quit()
    assert len(player.copies(20)) == 1


def test_next_map_before_the_read_still_leaves_a_copy(player):
    """If the return is never read and the player leaves again in under 10 min, the wait restarts on each return."""
    after_midnight(player)
    player.area("MapPit", 2)
    player.play(20)
    assert player.copies(20) == []
    player.quit()
    assert len(player.copies(20)) == 1


def test_close_that_owed_no_copy_does_not_make_one(player):
    """Closing in a map does not take longer if the backup was not waiting for a return."""
    player.to(19, 23, 50)
    player.play(20)
    player.quit()
    assert player.copies(20) == []


@pytest.mark.parametrize("kind", ["EXCLUSIVE", "IMMEDIATE", "READER"])
def test_locked_database_is_not_copied_and_the_close_does_not_wait(player, kind, monkeypatch):
    after_midnight(player)
    tried = []
    monkeypatch.setattr(db_backup, "daily", lambda *args, **kwargs: tried.append(args))
    player.area("MapPit", 2)
    lock = Lock(player.folder, kind)
    player.quit()
    lock.release()
    assert tried == [] and "não feita ao fechar" in player.log()


def test_slow_write_leaves_no_time_for_the_copy(player, monkeypatch):
    after_midnight(player)
    late, persist, monotonic = [], player.engine._persist, time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: monotonic() + sum(late))

    def slow():
        persist()
        late.append(engine_loop.QUIT_COPY_SECONDS)

    player.engine._persist = slow
    player.quit()
    assert player.copies(20) == [] and "não feita ao fechar" in player.log()


@pytest.mark.parametrize("phase", ["copy", "check"])
def test_copy_that_does_not_fit_is_dropped_whole(player, monkeypatch, phase):
    """The deadline expires during copying or verification. Give up with no backup or leftovers and close the app."""
    db = player.engine.store.db
    db.execute("CREATE TABLE filler (data TEXT)")
    db.executemany("INSERT INTO filler VALUES (?)", [(f"{n:0500}",) for n in range(8000)])
    db.commit()
    after_midnight(player)
    late, steps, monotonic = [], [], time.monotonic
    check, copy = db_backup._check, db_backup.copy_database
    monkeypatch.setattr(time, "monotonic", lambda: monotonic() + sum(late))

    def checking(path, *limit):
        if phase == "check":
            late.append(60.0)
        return check(path, *limit)

    def copying(source, target, *args, **limit):
        class Source:
            def backup(self, target, *, progress, **how):
                def step(*state):
                    steps.append(state[1])
                    if phase == "copy" and len(steps) == 2:
                        late.append(60.0)
                    progress(*state)
                source.backup(target, progress=step, **how)
        return copy(Source(), target, *args, **limit)

    monkeypatch.setattr(db_backup, "_check", checking)
    monkeypatch.setattr(db_backup, "copy_database", copying)
    player.quit()
    assert player.copies(20) == [] and player.leftovers() == [] and db_backup.NO_TIME in player.log()
    assert steps[0] > 0 and (steps[-1] > 0) is (phase == "copy")  # gave up with pages still to copy
    assert closed_map(player)


def test_death_in_the_middle_leaves_no_copy_and_the_next_one_cleans_up(player, monkeypatch):
    after_midnight(player)

    class Died(BaseException):
        pass

    def dies(*args):
        raise Died

    with monkeypatch.context() as patch:
        patch.setattr(db_backup, "_check", dies)  # the file has already been written, and the process dies before the rename
        with pytest.raises(Died):
            player.quit()
    player.engine.store.close()
    assert len(player.leftovers()) == 1 and player.copies(20) == []
    left = player.leftovers()[0]
    left.with_name(left.name + "-journal").write_bytes(b"x")
    stale = time.time() - db_backup.LEFTOVER_SECONDS - 60  # remove leftovers only when old: a new one could belong to another process
    for path in (left, left.with_name(left.name + "-journal")):
        os.utime(path, (stale, stale))
    assert closed_map(player)  # the map was saved before backup started
    player.to(20, 9)
    player.open(IN_HIDEOUT)
    player.read(14)
    player.play(1)
    assert len(player.copies(20)) == 1 and player.leftovers() == []


def test_failed_copy_at_the_close_is_logged_and_the_maps_are_already_saved(player, monkeypatch):
    after_midnight(player)
    saved = []

    def full(*args):
        saved.append(closed_map(player))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(db_backup.os, "fsync", full)
    player.quit()
    assert saved == [True] and "Cópia diária do banco não feita: cópia não feita" in player.log()
    assert player.copies(20) == [] and player.leftovers() == []


def test_unexpected_error_in_the_copy_does_not_stop_the_close(player, monkeypatch):
    after_midnight(player)

    def broken(*args, **kwargs):
        raise RuntimeError("não previsto")

    monkeypatch.setattr(db_backup, "daily", broken)
    player.quit()
    assert closed_map(player) and "RuntimeError" in player.log()
