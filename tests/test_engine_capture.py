"""Passive Hideout read after return capture (bug 5 of the 2026-11-25 QA)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from test_capture import ARRIVAL as CAPTURE_ARRIVAL
from test_capture import CLOSED, Clock, FULL, Game
from truediv import engine_capture
from truediv.capture import Capture, Outcome, capture_grid
from truediv.engine_capture import CaptureMixin, _Passive
from truediv.engine_health import InventoryKeyMixin
from truediv.layout import inventory_is_open
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack

T0 = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
HIDEOUT = "HideoutRemidusMonastery_"
INVENTORIES = {10: {"chaos": Stack(10, 0.1)}, 200: {"chaos": Stack(20, 0.1)}}  # "screen" color -> grid
QUALITY: dict[int, Quality] = {}  # "screen" color -> read quality (default: complete)
READY = SimpleNamespace(ready=True, missing=())  # art_report: icons ready
A = np.full((50, 120, 3), 10, np.uint8)
B = np.full((50, 120, 3), 200, np.uint8)


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


class _Desktop:
    def __init__(self):
        self.frame = A

    def focused_window(self, pid):
        return 1

    def grab_grid(self, window):
        return self.frame


class _Watcher:
    pid = 42


class _Tail:
    watcher = _Watcher()

    def poll(self):
        return None


class FakeEngine(CaptureMixin, InventoryKeyMixin):
    """Only the parts of `Engine` capture uses. The grid read comes from the screen color."""

    def __init__(self):
        self.tracker = RunTracker()
        self.tail = _Tail()
        self._passive = _Passive()
        self.reader = self.out = None
        self.reads = 0
        self.logs = []

    def log(self, message, *, show=True):
        if show:
            self.logs.append(message)

    def _read_grid(self, frame):
        self.reads += 1
        return None, INVENTORIES[int(frame[0, 0, 0])], 1.0

    def _snapshot(self, result, source, extras, ms, frame=None, quality=None, capture=None):
        self.tracker.snapshot(extras, T0, complete=quality is None or quality.complete)

    def _assess(self, frame, result):
        quality = QUALITY.get(int(frame[0, 0, 0]), Quality.COMPLETE)
        return Assessment(quality, blank=int(quality is Quality.PARTIAL))  # partial: cells without artwork

    def publish(self, *, force=False):
        pass


@pytest.fixture
def engine(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: True)
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: READY)
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    fake = FakeEngine()
    fake.clock, fake.desktop = clock, _Desktop()
    return fake


def passive(engine, frame):
    """User with inventory open in the Hideout: two checks with a still image."""
    engine.desktop.frame = frame
    for _ in range(2):
        engine.clock.now += 2.0
        engine._passive_check(engine.desktop)


def map_and_back(engine, monkeypatch, seed, frame, outcome=Outcome.CAPTURED_OPEN):
    at = T0 + timedelta(minutes=10 * seed)
    engine._leave_hideout()  # like Engine._feed_log before AreaGenerated
    engine.tracker.feed(AreaGenerated(at, "MapIceCave", seed))
    engine.tracker.feed(AreaLoaded(at, "MapIceCave", seed))
    engine.tracker.feed(AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1))
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(outcome, frame))
    engine.desktop.frame = frame
    engine._on_arrival(HideoutArrival(42, "MapIceCave", seed), engine.desktop)


def test_hideout_back_to_last_passive_grid_is_read_again(engine, monkeypatch):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, B)
    passive(engine, A)  # stashed the loot: inventory matches the last passive read
    assert engine.tracker.last_inventory == INVENTORIES[10]
    map_and_back(engine, monkeypatch, 2, B)
    second = engine.tracker.runs[-1]
    assert second.loot == {"chaos": Stack(10, 0.1)}
    assert second.missing_segments == 0 and second.stale_baseline_entries == []


def test_passive_read_after_same_hideout_reload_restores_base_for_next_map(engine, monkeypatch):
    engine.tracker.feed(AreaGenerated(T0, HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(T0, HIDEOUT, 1))
    passive(engine, A)
    engine._leave_hideout()
    engine.tracker.feed(AreaGenerated(T0, HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(T0, HIDEOUT, 1))
    assert not engine.tracker.last_inventory_fresh
    passive(engine, A)  # Same visible grid as before the reload.
    assert engine.reads == 2 and engine.tracker.last_inventory_fresh
    map_and_back(engine, monkeypatch, 1, B)
    assert engine.tracker.current.loot == {"chaos": Stack(10, 0.1)}
    assert engine.tracker.current.missing_segments == 0


@pytest.mark.parametrize(("recovery", "grab_error"), [("passive", False), ("settings", False), ("passive", True)])
def test_four_unconfirmed_returns_send_two_keys_then_resume_after_recovery(engine, monkeypatch, recovery, grab_error):
    clock = engine.clock = Clock()
    frame = FULL.copy()
    frame[0, 0, 0] = 200
    game = engine.desktop = Game(clock, loading=((0.0, CLOSED),))
    blind = grab_error
    grab = game.grab_grid

    def grab_grid(window):
        frame = grab(window)
        if blind and game.open:
            raise OSError("Synthetic capture failure after opening")
        return frame

    game.grab_grid = grab_grid
    engine.tail.watcher = SimpleNamespace(pid=CAPTURE_ARRIVAL.pid)
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", inventory_is_open)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: capture_grid(*args, clock=clock, sleep=clock.sleep))

    def back(seed):
        at = T0 + timedelta(minutes=seed)
        engine.tracker.feed(AreaGenerated(at, "MapIceCave", seed))
        engine.tracker.feed(AreaLoaded(at, "MapIceCave", seed))
        engine.tracker.feed(AreaGenerated(at, HIDEOUT, 1))
        engine.tracker.feed(AreaLoaded(at, HIDEOUT, 1))
        arrival = HideoutArrival(CAPTURE_ARRIVAL.pid, "MapIceCave", seed)
        engine.tail.poll = lambda: arrival
        engine._on_arrival(arrival, game)

    engine.tracker.snapshot(INVENTORIES[10], T0)
    for seed in range(1, 5):
        back(seed)
        assert game.open is (seed <= 2)
        game.open = False  # Player closes the inventory that the frozen capture could not see.
    assert [opened for _, opened in game.keys] == [False, False]
    assert not game.open
    assert engine._inventory_key_paused
    [notice] = [message for message in engine.logs if "pausou" in message]
    assert "Refúgio" in notice and "Configurações" in notice

    blind = False
    game.loading = ((0.0, frame),)
    if recovery == "passive":
        game.open, game.opened_at = True, clock()
        for _ in range(2):
            clock.sleep(0.2)
            engine._passive_check(game)
        assert game.open and len(game.keys) == 2
        game.open = False
    else:
        engine.store = SimpleNamespace(set_setting=lambda *_: None)
        engine.health = SimpleNamespace(inventory_key="I")
        engine._desktop = game
        engine.set_inventory_key("I", True)

    assert not engine._inventory_key_paused
    back(5)
    assert [opened for _, opened in game.keys] == [False, False, False, True]
    assert not game.open


def test_same_grid_without_drop_is_zero_loot_with_fresh_base(engine, monkeypatch):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, A)  # nothing dropped
    passive(engine, A)  # inventory remains open and unchanged: read in the Hideout after the return
    map_and_back(engine, monkeypatch, 2, A)
    second = engine.tracker.runs[-1]
    assert second.loot == {}
    assert second.missing_segments == 0 and second.stale_baseline_entries == []


def test_complete_return_capture_is_the_base_of_the_next_map(engine, monkeypatch):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, A, Outcome.CAPTURED)  # TrueDiv opened and closed it
    engine.desktop.frame = A
    map_and_back(engine, monkeypatch, 2, A, Outcome.CAPTURED)  # no Hideout read between maps
    second = engine.tracker.runs[-1]
    # The full return capture is fresh: inventory did not change in view of passive capture.
    assert second.loot == {} and second.missing_segments == 0 and second.stale_baseline_entries == []


def test_single_cell_and_stack_count_changes_trigger_passive_read(engine):
    base = np.full((262, 630, 3), 10, np.uint8)
    one_item = base.copy()
    one_item[4:48, 56:100] = 180  # 1 cell out of 60: grid mean changes by < 3.0
    stack_changed = one_item.copy()
    stack_changed[4:18, 56:72] = 240  # only the stack corner changed in the same cell

    passive(engine, base)
    assert engine.reads == 1
    passive(engine, one_item)
    assert engine.reads == 2
    passive(engine, stack_changed)
    assert engine.reads == 3
    passive(engine, stack_changed)
    assert engine.reads == 3


def test_failed_return_capture_clears_passive_signature_so_manual_open_recovers(engine, monkeypatch):
    passive(engine, A)
    assert engine.reads == 1
    map_and_back(engine, monkeypatch, 1, None, Outcome.GRID_TIMEOUT)  # the grid never appeared
    passive(engine, A)  # opening the same grid manually in the Hideout recovers the return
    assert engine.reads == 2
    assert engine.tracker.runs[-1].missing_segments == 0


def test_new_and_switched_session_reset_passive_so_same_bag_becomes_baseline(tmp_path, monkeypatch):
    import queue
    from truediv.engine_commands import CommandsMixin
    from truediv.engine_sessions import SessionsMixin
    from truediv.stats import StatsDesk
    from truediv.store import RunStore

    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: True)
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: READY)

    class _SessionCaptureEngine(CommandsMixin, CaptureMixin, SessionsMixin):
        def __init__(self):
            self.store = RunStore(tmp_path / "truediv.db")
            self.log_path = tmp_path / "truediv.log"
            self.tracker = RunTracker()
            self.costs = type("C", (), {"active_cost": staticmethod(lambda: None), "entry_cost": staticmethod(lambda: None)})()
            self.stats = StatsDesk(self.store)
            self.commands = queue.Queue()
            self.tail = _Tail()
            self._passive = _Passive()
            self.reads = 0
            self.clock = clock
            self.desktop = _Desktop()
            self._open_sessions()

        def emit(self, message):
            pass

        def _persist(self):
            for run in self.tracker.runs[-2:]:
                self.store.save(run, self.session_id)

        def log(self, message, *, show=True):
            pass

        def publish(self, *, force=False):
            pass

        def _read_grid(self, frame):
            self.reads += 1
            return None, INVENTORIES[int(frame[0, 0, 0])], 1.0

        def _snapshot(self, result, source, extras, ms, frame=None, quality=None, capture=None):
            self.tracker.snapshot(extras, T0)

        def _assess(self, frame, result):
            return Assessment(Quality.COMPLETE)

    eng = _SessionCaptureEngine()
    first_session = eng.session_id
    passive(eng, A)
    assert eng.tracker.last_inventory == INVENTORIES[10] and eng.reads == 1

    eng.commands.put({"cmd": "session_new", "name": "Nova"})
    eng._handle_commands()
    assert eng.tracker.last_inventory is None
    passive(eng, A)  # same grid with no changes: it must become the new session's baseline
    assert eng.tracker.last_inventory == INVENTORIES[10] and eng.reads == 2

    eng.commands.put({"cmd": "session_activate", "id": first_session})
    eng._handle_commands()
    assert eng.tracker.last_inventory is None
    passive(eng, A)
    assert eng.tracker.last_inventory == INVENTORIES[10] and eng.reads == 3
    eng.store.close()


# Quality badge, fresh baseline, and state.capture (workstream B, 2026-11-26).
P = np.full((50, 120, 3), 120, np.uint8)  # return with icons missing artwork: partially read
P[20:30, 50:60] = (60, 20, 15)  # occupied cell without artwork: icon still loading
B_ARRIVED = B.copy()  # the same grid with that cell's icon now drawn (B's read)
B_ARRIVED[20:30, 50:60] = (60, 20, 15)
B_ARRIVED[23:27, 53:57] = 240
C = np.full((50, 120, 3), 60, np.uint8)  # chaos 10 + divine 10 taken from the stash


@pytest.fixture
def qualities():
    INVENTORIES.update({120: {}, 60: {"chaos": Stack(10, 0.1), "divine": Stack(10, 1.0)}})
    QUALITY[120] = Quality.PARTIAL
    yield
    for key in (120, 60):
        INVENTORIES.pop(key, None)
    QUALITY.clear()


def test_player_grid_timeout_then_new_cell_leaves_return_missing(engine, monkeypatch, qualities):
    passive(engine, A)
    engine.tracker.feed(AreaGenerated(T0, "MapPit", CAPTURE_ARRIVAL.map_seed))
    engine.tracker.feed(AreaLoaded(T0, "MapPit", CAPTURE_ARRIVAL.map_seed))
    engine.tracker.feed(AreaGenerated(T0 + timedelta(minutes=1), HIDEOUT, 1))
    engine.tracker.feed(AreaLoaded(T0 + timedelta(minutes=1), HIDEOUT, 1))
    engine.tail.poll = lambda: CAPTURE_ARRIVAL

    clock = Clock()
    before = FULL.copy()
    before[14:38, 14:38] = (45, 16, 10)  # An empty cell on the player's grid.
    moving = before.copy()
    moving[14:38, 66:90] = 230  # A different cell keeps the grid unstable.
    frames = tuple((i * 0.2, moving if i % 2 else before) for i in range(15))
    game = Game(clock, is_open=True, loading=frames)

    def capture(desktop, arrival, still, ours):
        assert not ours
        return capture_grid(desktop, arrival, still, ours, clock=clock, sleep=clock.sleep)

    monkeypatch.setattr(engine_capture, "capture_grid", capture)
    engine._capture_return(CAPTURE_ARRIVAL, game, ours=False)
    assert engine.capture_status["reason"] == "grid_timeout"
    assert game.open and not game.keys

    after = FULL.copy()  # The cell is now occupied by currency taken from the stash.
    after[0, 0, 0] = 60  # The synthetic reader reports the new Divine Orb stack.
    passive(engine, after)
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1
    assert run.loot == {}
    assert engine.tracker.last_inventory == INVENTORIES[60]


def test_inventory_changed_in_hideout_is_read_as_the_new_base(engine, monkeypatch, qualities):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, A, Outcome.CAPTURED)  # full return: fresh baseline (A)
    passive(engine, C)  # took items from the stash: still grid, read immediately
    map_and_back(engine, monkeypatch, 2, C, Outcome.CAPTURED)  # no drops: C was already in the inventory
    second = engine.tracker.runs[-1]
    assert second.loot == {}, "itens do baú não são loot"
    assert second.missing_segments == 0


def test_partial_return_waits_for_the_passive_read(engine, monkeypatch, qualities):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, P)  # partial return: nothing actually read
    assert engine.tracker.runs[-1].loot == {}
    passive(engine, B)  # user opens inventory in the Hideout
    run = engine.tracker.runs[-1]
    assert run.loot == {"chaos": Stack(10, 0.1)} and run.missing_segments == 0


class _StatusEngine(FakeEngine):
    """Use the real `_snapshot`: reveal, state.capture, and message order."""

    def __init__(self):
        super().__init__()
        from types import SimpleNamespace
        self.community = SimpleNamespace(pricing=SimpleNamespace(reprice=lambda inventory: inventory))
        self.store = SimpleNamespace(loot_revelation_reference=lambda run: 0.0)
        self.payloads = SimpleNamespace(revelation=lambda run, loot, ref, median: {"type": "loot_revelation",
                                                                                   "loot": loot})
        self.messages = []
        self.read_ids = 0

    def _read_grid(self, frame):
        from truediv.contracts import SnapshotResult
        self.reads += 1
        return SnapshotResult(), INVENTORIES[int(frame[0, 0, 0])], 1.0

    _snapshot = CaptureMixin._snapshot

    def _record_read(self, frame, result, inventory, source, at, skip=frozenset(), *, quantities=None):
        self.read_ids += 1
        return self.read_ids

    def _after_read(self, read_id, *, reconstruction=None):
        pass

    def _persist(self):
        pass

    def emit(self, message):
        self.messages.append(message)

    def publish(self, *, force=False):
        self.messages.append({"type": "state", "capture": dict(self.capture_status or {})})


def test_failed_return_then_partial_then_complete_passive_with_capture_state(monkeypatch, qualities):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: True)
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: READY)
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    eng = _StatusEngine()
    eng.clock, eng.desktop = clock, _Desktop()
    passive(eng, A)
    assert eng.capture_status["phase"] == "base" and eng.capture_status["items"] == 1

    seen = []

    def failing_capture(*args):
        seen.append(eng.capture_status["phase"])  # the overlay already knows the return is being read
        return Capture(Outcome.GRID_TIMEOUT)  # the grid did not appear: passive capture can still recover it

    at = T0 + timedelta(minutes=10)
    for event in (AreaGenerated(at, "MapIceCave", 1), AreaLoaded(at, "MapIceCave", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", failing_capture)
    eng._on_arrival(HideoutArrival(42, "MapIceCave", 1), eng.desktop)
    assert seen == ["reading"]
    assert eng.capture_status["phase"] == "failed" and eng.capture_status["reason"] == "grid_timeout"
    assert eng.tracker.pending

    passive(eng, P)  # passive capture got a partial grid: still pending
    assert eng.capture_status["phase"] == "pending" and eng.capture_status["reason"] == "blank_cells"
    assert eng.tracker.pending and eng.tracker.runs[-1].loot == {}

    passive(eng, B_ARRIVED)  # full Hideout read before the next map: counts as the return
    status = eng.capture_status
    assert status["phase"] == "done" and status["gained"] == 1 and status["uncertain"] == 0
    assert isinstance(status["items"], int) and status["base_at"] is not None
    assert eng.tracker.runs[-1].loot == {"chaos": Stack(10, 0.1)}
    kinds = [m["type"] for m in eng.messages]
    last_reveal = len(kinds) - 1 - kinds[::-1].index("loot_revelation")
    assert eng.messages[last_reveal + 1]["capture"]["phase"] == "done", "state depois da revelação"


def test_inventory_moved_while_return_is_pending_never_resolves_it(engine, monkeypatch, qualities):
    passive(engine, A)
    map_and_back(engine, monkeypatch, 1, None, Outcome.GRID_TIMEOUT)  # return unread: pending
    QUALITY[10] = Quality.PARTIAL  # passive capture reads still grid A, but only partially: still pending
    passive(engine, A)
    assert engine.tracker.pending
    passive(engine, C)  # take divine and chaos from the stash: another still grid, same cells without artwork
    run = engine.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1, "inventário mexido não é a volta"
    assert not engine.tracker.pending and engine.tracker.last_inventory == INVENTORIES[60]
    assert engine.tracker.last_inventory_fresh  # the read becomes the next map's baseline


class _UncertainEngine(FakeEngine):
    """Real badge: the grid contains a 1x1 piece the reader did not classify."""

    _assess = CaptureMixin._assess

    def _read_grid(self, frame):
        from truediv.contracts import SnapshotResult
        from truediv.segmenter import Footprint
        self.reads += 1
        self._last_others, self._last_values = ((Footprint(0, 0, 1, 1), False),), ()
        return SnapshotResult(), INVENTORIES[int(frame[0, 0, 0])], 1.0


def test_partial_passive_by_new_uncertain_item_rereads_the_same_still_grid(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: True)
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: READY)
    eng = _UncertainEngine()
    eng.clock, eng.desktop = clock, _Desktop()
    passive(eng, A)  # first read: new uncertain piece, partial
    assert eng.reads == 1 and not eng.tracker.last_inventory_fresh
    for _ in range(3):  # nothing changes on screen and the user does nothing
        clock.now += 2.0
        eng._passive_check(eng.desktop)
    assert eng.reads == 2, "relê a mesma grade uma vez e para"
    assert eng.tracker.last_inventory_fresh and eng.tracker.last_inventory == INVENTORIES[10]
