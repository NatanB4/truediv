"""The `reset` command (old name for "Começar nova sessão") immediately publishes a clean new session."""

from datetime import datetime, timedelta, timezone
import queue

from truediv.engine_commands import CommandsMixin
from truediv.engine_sessions import SessionsMixin
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.runs import RunTracker, Stack
from truediv.stats import StatsDesk
from truediv.store import RunStore

T0 = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


class _Costs:
    @staticmethod
    def active_cost():
        return None

    entry_cost = active_cost


class FakeEngine(CommandsMixin, SessionsMixin):
    """Only what the session commands use from `Engine`, with real SQLite."""

    def __init__(self, tmp_path, tracker=None):
        self.store = RunStore(tmp_path / "truediv.db")
        self.log_path = tmp_path / "truediv.log"
        self.tracker = tracker or RunTracker()
        self.costs = _Costs()
        self.stats = StatsDesk(self.store)
        self.commands = queue.Queue()
        self.emitted = []
        self.published = []
        self._open_sessions()

    def emit(self, message):
        self.emitted.append(message)

    def _persist(self):
        for run in self.tracker.runs[-2:]:
            self.store.save(run, self.session_id)

    def log(self, message, *, show=True):
        pass

    def publish(self, *, force=False):
        self.published.append((force, self.tracker.session_stats(T0 + timedelta(hours=1))))

    def send(self, **message):
        self.commands.put(message)
        assert self._handle_commands() is False


def play_one_map(tracker, at=T0, seed=11):
    tracker.snapshot({"chaos": Stack(10, 0.1)})
    tracker.feed(AreaGenerated(at, "MapIceCave", seed))
    tracker.feed(AreaLoaded(at, "MapIceCave", seed))
    tracker.feed(AreaGenerated(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(at + timedelta(minutes=5), "HideoutRemidusMonastery_", 1))
    tracker.snapshot({"chaos": Stack(20, 0.1)})


def test_reset_publishes_an_empty_session_right_away(tmp_path):
    engine = FakeEngine(tmp_path)
    play_one_map(engine.tracker)
    engine._persist()
    first = engine.session_id
    engine.send(cmd="reset")
    assert engine.session_id != first
    assert engine.store.history(session_id=first), "a sessão antiga fica gravada"
    force, session = engine.published[-1]
    assert force is True
    assert session["runs"] == 0 and session["loot_divine"] == 0
    assert engine.tracker.last_inventory is None  # the new session does not inherit the previous grid
