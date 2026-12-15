"""Turns log events and inventory grids into runs with profit and time.

A run tracks one map instance (area and seed). Reentry within `REENTRY_WINDOW` of closing the app or game
continues the run with one strategy charge. Entries replayed from while the app was closed stay unread.
A fresh entry baseline survives game exit if the same instance loads directly with unchanged money art.
The entry spans the pre-map baseline through its Hideout return, including subareas and death loads.
Passing through a town or another area that is outside the map instance invalidates the return.
"""

from datetime import datetime, timedelta
from typing import Callable

from truediv import coverage
from truediv.area_classification import AreaKind, classify_area
from truediv.costs import RunCost
from truediv.log_watcher import (
    AreaGenerated, AreaLoaded, Death, GameExited, LogEvent, LoginConnected, is_hideout, is_map, is_subarea, stays_inside,
)
# Inventory calculations live in loot_diff.py and Stack and Inventory live in quotes.py. Import from here or there.
from truediv.loot_diff import Spot, counted, gained, held, inventory_from, lost, merge, value_of  # noqa: F401
from truediv.quotes import Inventory, Stack, combined, resized  # noqa: F401
from truediv.run_inventory import EntryBase, RelogReturn, RunInventoryMixin
from truediv.run_level import LiveLevels
from truediv.run_model import Location, ReturnRead, Run  # noqa: F401 - Run data lives in run_model.py.

# A map closed by the engine or a game exit can continue if its instance is seen again within this window.
REENTRY_WINDOW = timedelta(minutes=30)


class RunTracker(RunInventoryMixin):
    def __init__(self, pricing: Callable[[], RunCost | None] | None = None,
                 league: Callable[[], tuple[str | None, bool]] | None = None) -> None:
        super().__init__()
        self.pricing = pricing or (lambda: None)
        self.league = league or (lambda: (None, False))  # (current league, confirmed?) on map entry.
        self.runs: list[Run] = []
        self.location = Location.UNKNOWN
        self.area: str | None = None
        self.since: datetime | None = None
        self.session_started: datetime | None = None
        self._entered_at: datetime | None = None
        self._pending_level: int | None = None  # Level of the map that is loading.
        self._died = False  # Death on the map since the last load. The next load counts as a death load.
        self._heading: tuple[str, int] | None = None  # Area (and seed) of the latest load to begin.
        self._loaded_subarea: tuple[str, int] | None = None
        self._hideout_reload = False
        self._instance_loading = False  # Loading inside the map instance (subarea, return from it, or respawn).
        self._leaving_map = False
        # With the app closed, Client.txt saw this many entries in the last map (None if another map followed).
        # Also records whether the history read on startup reaches the closing time (`replayed`).
        self._closed_entries: int | None = 0
        self._closed_known = False
        self._closed_for_restart = False
        self._closed_entry_base: EntryBase | None = None
        self.entry_base_restored = False  # Set by feed only on the event that restored the base.
        # Profit level for each map ("firm", "~", or "?"), for rates. The engine links cells to review.
        self.levels = LiveLevels()
        self.unreadable = 0  # Recorded session maps that cannot be summed and never reached `runs`.
        self.version = 0  # Changes on every visible update.
        self.clock_shift = timedelta(0)  # Clock jump with the map open (log_clock.py). The `now` values are Windows time.

    @property
    def current(self) -> Run | None:
        last = self.runs[-1] if self.runs else None
        return last if last is not None and last.ended_at is None and not last.historical_open else None

    def restore_record(self, run: Run) -> None:
        """Restores a missing map to the sums without assuming its instance continued."""
        current = self.current
        previous_last = self.runs[-1] if self.runs else None
        run.historical_open = run.ended_at is None
        index = next((i for i, item in enumerate(self.runs)
                      if item is current or (item.started_at, item.seed) > (run.started_at, run.seed)), len(self.runs))
        self.runs.insert(index, run)
        self._renumber_records(previous_last)

    def forget_record(self, run: Run) -> None:
        """The record was already deleted. Drop references before another reading saves it again."""
        previous_last = self.runs[-1]
        if run is self.current:
            self.lost_track()
        if run is self.carried:
            self.carried = None
        if self.last_return is not None and self.last_return.run is run:
            self.last_return = None
        self.runs.remove(run)
        self._renumber_records(previous_last)

    def _renumber_records(self, previous_last: Run | None) -> None:
        for number, run in enumerate(self.runs, start=1):
            run.number = number
        self.session_started = self.runs[0].started_at if self.runs else None
        if not self.runs or self.runs[-1] is not previous_last:
            self._closed_entries, self._closed_known = None, False
            self._closed_for_restart = False
            self._closed_entry_base = None

    def discard_closed_entry_base(self) -> None:
        self._closed_entry_base = None

    def feed(self, event: LogEvent) -> RelogReturn | None:
        self.entry_base_restored = False
        if isinstance(event, GameExited):
            at = max(self.since or event.at, event.at)
            saved_base = self._closed_entry_base
            # The OS can report the same exit before the log shows the new PID. Keep the first close time.
            if self.current is not None:
                self._closed_for_restart = True
                saved_base = self._save_entry_base() if self._in_map else None
            self.close_session(at + self.clock_shift)
            self.lost_track()
            self._closed_entry_base = saved_base
            self.area, self.since = None, at
            self._heading, self._died = None, False
            self._closed_entries, self._closed_known = (0 if self._closed_for_restart else None), False
            return None
        resolved = None
        if isinstance(event, AreaGenerated):
            if self._closed_entry_base is not None:
                closed = self.runs[-1]
                if (event.area, event.seed) != (closed.area, closed.seed):
                    self._closed_entry_base = None
            inside = self._inside(event.area, event.seed)
            kind = classify_area(event.area)
            self._hideout_reload = self.location is Location.HIDEOUT and kind is AreaKind.HIDEOUT
            self._leave(event.at, inside)
            self._heading, self._pending_level = (event.area, event.seed), event.level if kind is AreaKind.MAP else None
            if kind is AreaKind.MAP and not inside and not self.awaiting_character:
                self._abandon_pending()
                self._freeze_baseline()
        elif isinstance(event, AreaLoaded):
            resolved = self._enter(event)
        elif isinstance(event, LoginConnected):
            if not self._login_connected(event):
                return None
        elif isinstance(event, Death) and self.location is Location.MAP and self.current:
            self.current.deaths += 1
            self._died = True
        else:
            return None
        self.version += 1
        return resolved

    def _login_connected(self, event: LoginConnected) -> bool:
        if self.awaiting_character and self.relog_can_confirm is not None:
            # A further login breaks the link between that grid and the character entering the next map.
            self._clear_relog()
            self._held_read_clean = False
            self.last_inventory_fresh = self._return_clean = False
        elif not self.current or not (self._in_map or self._leaving_map) or self.relog_at is not None:
            return False
        else:
            self._relog_subarea = self._loaded_subarea
        self.relog_at = event.at
        self.relog_logged_at = event.logged_at or event.at
        return True

    @property
    def _in_map(self) -> bool:
        """Inside the map instance: in the map, a subarea, or the loading screen between them."""
        return self.location is Location.MAP or self._instance_loading

    def _inside(self, area: str, seed: int) -> bool:
        """Moving to `area` continues the current entry (subarea of the open map, return from it, or respawn)."""
        run = self.current
        return self._in_map and run is not None and stays_inside((run.area, run.seed), area, seed)

    def _leave(self, at: datetime, inside: bool = False) -> None:
        run = self.current
        if self.location is Location.MAP and run and self.since:
            run.map_seconds += max(0.0, (at - self.since).total_seconds())
        if self.location is Location.HIDEOUT and run and self.since:
            run.hideout_seconds += max(0.0, (at - self.since).total_seconds())
        if self._in_map and not inside:  # Left the map instance. The entry waits for the return.
            self._awaiting_return, self._return_clean = True, True
            self.last_inventory_fresh = False  # Readings from before the map are now stale.
        self._leaving_map = not inside and (self._in_map or self.location is Location.LOADING and self._leaving_map)
        self._instance_loading = self._in_map and inside
        self.location, self.since = Location.LOADING, at

    def _enter(self, event: AreaLoaded) -> RelogReturn | None:
        saved_base, self._closed_entry_base = self._closed_entry_base, None
        self.area, self.since = event.area, event.at
        kind = classify_area(event.area)
        instance = event.area, event.seed
        self._loaded_subarea = instance if self._instance_loading and kind is AreaKind.SUBAREA else None
        self._leaving_map = False
        resolved = None
        # Loading counts within the open run's window (until the next map loads).
        owner, died, self._died = self.current, self._died, False
        if owner and event.loading_seconds and owner.loading_seconds is not None:
            owner.loading_seconds += event.loading_seconds
            if died:
                owner.death_seconds = (owner.death_seconds or 0.0) + event.loading_seconds
        if self._instance_loading:  # Subarea, return from it, or reloaded map. The same entry continues.
            self._instance_loading = False
            self.location = Location.MAP
            if owner and instance in ((owner.area, owner.seed), self._relog_subarea):
                self._clear_relog()
        elif kind is AreaKind.MAP:
            self.location = Location.MAP
            run = self.current
            restored_base = None
            if self.awaiting_character:
                resolved = self._resolve_relog((run.area, run.seed) == (event.area, event.seed))
                self._freeze_baseline()
            self._awaiting_return = False  # Pending issue already resolved in AreaGenerated.
            if run and (run.area, run.seed) == (event.area, event.seed):
                run.entries += 1
            elif run is None and (closed := self._closed_map(event.area, event.seed, event.at)) is not None:
                run = self._reopen(closed)
                run.entries += 1
                restored_base = saved_base
            else:
                self._closed_for_restart = False
                if run:
                    run.ended_at = event.at
                league, confirmed = self.league()
                run = Run(len(self.runs) + 1, event.area, event.seed, event.at, cost=self.pricing(),
                          area_level=self._pending_level, league=league, league_confirmed=confirmed)
                self.runs.append(run)
                self.session_started = self.session_started or event.at
            self._apply_entry_inventory(run)
            if restored_base is not None:
                self._restore_entry_base(restored_base)
                run.missing_segments -= 1  # The return can still cover the entry marked unread on exit.
                self.entry_base_restored = True
            self._entered_at = event.at
        elif kind is AreaKind.HIDEOUT:
            self.location = Location.HIDEOUT
            if self._hideout_reload:
                self.last_inventory_fresh, self._return_clean = False, False
                self.discard_consumption_reference()
            self._hideout_reload = False
        else:
            # A completed visit can change the inventory out of view. An interrupted load cannot.
            self.location = Location.OTHER
            self.last_inventory_fresh = False
            if not self.relog_town:
                self._return_clean = False
            if kind is AreaKind.UNKNOWN and self.pending:
                self.unclassified_transition = (event.at, event.area)
        return resolved

    @property
    def relog_town(self) -> bool:
        """A town read after a map relog can be held and can seed the next entry."""
        return self.awaiting_character and self.location is Location.OTHER and classify_area(self.area) is AreaKind.TOWN

    @property
    def waiting(self) -> bool:
        """The current entry of the open map has not had its return read yet. The player is in the map, loading
        back into it (reentry), or has a pending return."""
        run, there = self.current, self._in_map or (self._awaiting_return and not self.return_has_visible_loot)
        return run is not None and (there or self.location is Location.LOADING and self._heading == (run.area, run.seed))

    def replayed(self, entries, since: datetime | None) -> None:
        """Map entries (time, area, seed) from Client.txt read on startup (`AreaWatcher.entries`), reaching back to
        `since`. Entries into the session's last map after it closed with the app remain unread
        if it reopens. Entering another map prevents reopening."""
        run = self.runs[-1] if self.runs and self.current is None else None
        if run is None or run.ended_at is None:
            return
        after = [(area, seed) for at, area, seed in entries if at > run.ended_at]
        mine = after.count((run.area, run.seed))
        self._closed_entries = mine if mine == len(after) else None
        self._closed_known = since is not None and since <= run.ended_at

    def _closed_map(self, area: str, seed: int, at: datetime) -> Run | None:
        """The session's last map, if it closed with the app, on game exit or during a session switch and the same `area`/`seed`
        instance is seen again within `REENTRY_WINDOW` of closing, without another map in between. The deadline starts
        at closure, so time with the app closed that counts in the map window is bounded by it."""
        run = self.runs[-1] if self.runs and self.current is None else None
        if run is None or run.ended_at is None or (run.area, run.seed) != (area, seed) or self._closed_entries is None:
            return None
        if (self._closed_for_restart or run.league is not None) and run.league != self.league()[0]:
            return None
        return run if timedelta(0) <= at - run.ended_at <= REENTRY_WINDOW else None

    def _reopen(self, run: Run) -> Run:
        """The closed map becomes the open one again, with cost already charged. Entries made while the app was closed
        are marked unread (their loot ended up in the baseline on reopening)."""
        run.ended_at = None
        run.entries += self._closed_entries or 0
        run.missing_segments += self._closed_entries or 0
        self._closed_entries, self._closed_known = 0, False
        self._closed_for_restart = False
        return run

    def _replayed_at(self, run: Run | None, at: datetime) -> datetime:
        return at if run is not None and at == run.started_at else at - self.clock_shift

    def _replayed_since(self, run: Run, at: datetime, loaded_at: datetime | None) -> datetime:
        """Arrival at the current segment separates time in progress from already recorded segments."""
        if loaded_at is not None:
            loaded = self._replayed_at(run, loaded_at)
            recorded = run.map_seconds + run.hideout_seconds
            if loaded <= at and (loaded - run.started_at).total_seconds() >= recorded:
                return loaded
        return at

    def finish_replayed_map(self, now: datetime, last_at: datetime, instance: tuple[str, int] | None,
                            loaded_at: datetime | None) -> None:
        """Closes the entry for the exited process using only the segment observed in log history."""
        run = self.current
        at = min(now, self._replayed_at(run, last_at))
        if run:
            at = max(run.started_at, at)
            if instance == (run.area, run.seed):
                self.location = Location.MAP
                self.since = self._replayed_since(run, at, loaded_at)
        self.feed(GameExited(at))

    @property
    def entry_resumed(self) -> bool:
        """The game was already in this entry at startup, including while its return awaits reading."""
        return (self._in_map or self.pending) and self._entered_at is None

    def resume(self, area: str, seed: int, at: datetime, instance: tuple[str, int] | None = None,
               *, loaded_at: datetime | None = None) -> None:
        """Engine restarted with the player already in an area. On the open run's map or its subarea (`instance` is the map),
        the entry continues without a baseline and is flagged on return. If the player is in the map that closed with the app, it
        continues. The pre-closure entry (flagged at closing) stays the same, and the entry made while the app
        was closed is the current one."""
        self.area, self.since = area, at
        here = instance or ((area, seed) if is_map(area) else None)
        run = self.current
        if run and here == (run.area, run.seed):
            self.since = self._replayed_since(run, at, loaded_at)
        if run is None and here is not None and (closed := self._closed_map(*here, at)) is not None:
            known, run = self._closed_known or bool(self._closed_entries), self._reopen(closed)
            if known:  # Remove the current entry flag now and restore it when the entry closes without a baseline.
                run.missing_segments = max(0, run.missing_segments - 1)
            else:  # No closure history. Count it as a new entry.
                run.entries += 1
        if run and here == (run.area, run.seed):
            self.location = Location.MAP
            self._loaded_subarea = (area, seed) if is_subarea(area) else None
            self._entry_baseline = self._entry_baseline_ref = self.entry_base_at = None
            self._entered_at, self._entry_spots = None, ()
        else:
            self.location = Location.HIDEOUT if is_hideout(area) else Location.OTHER
        self._instance_loading = False
        self.version += 1

    def lost_track(self) -> None:
        """A log event failed partway through (F8), so state may be only partially updated (e.g. location changed without freezing
        the baseline). As on close or crash, take the conservative path. Mark the current or return-pending entry as
        unread once and discard the baseline, the entry baseline, and the pending return. The
        location stays unknown until the next event so return will not flag it again. The
        next complete Hideout reading becomes the baseline. No loot comes from a grid predating the error."""
        run = self.current
        if run is not None and self.waiting and self._partial_loot is None:
            run.missing_segments += 1
        self._closed_entry_base, self.entry_base_restored = None, False
        self.location, self._instance_loading = Location.UNKNOWN, False
        self._loaded_subarea = None
        self._leaving_map = False
        self._hideout_reload = False
        self._awaiting_return, self._return_clean = False, False
        self._partial_loot = None
        self._clear_relog()
        self.unclassified_transition = None
        self.last_inventory_fresh = self.baseline_fresh = False
        self._baseline = self._entry_baseline = self._baseline_ref = self._entry_baseline_ref = None
        self.baseline_at = self.entry_base_at = self._entered_at = None
        self._baseline_spots = self._entry_spots = ()
        self.discard_consumption_reference()
        self._consumption_spots, self._pending_consumed = (), {}
        self._pending_consumption_estimated = False
        self._consumption_read_ref, self._pending_reviews = None, ()
        self.version += 1

    def close_session(self, at: datetime) -> None:
        if self.current:
            self._abandon_pending()
            if self._in_map:  # Session closed mid-map. The entry will not have a return.
                self.current.missing_segments += 1
            # Save the current segment (map or Hideout) so the closed window matches the live one.
            self.current.map_seconds, hideout = self.map_seconds_now(at), self.hideout_stretch(at)
            self.current.hideout_seconds += hideout
            self.current.ended_at = at - self.clock_shift
            self.version += 1

    def map_seconds_now(self, now: datetime) -> float:
        run = self.current
        if run is None:
            return 0.0
        live = (now - self.clock_shift - self.since).total_seconds() if self.location is Location.MAP and self.since else 0.0
        return run.map_seconds + max(0.0, live)

    def hideout_stretch(self, now: datetime) -> float:
        """Current Hideout segment with an open map (not yet included in its `hideout_seconds`)."""
        if self.current and self.location is Location.HIDEOUT and self.since:
            return max(0.0, (now - self.clock_shift - self.since).total_seconds())
        return 0.0

    def session_stats(self, now: datetime) -> dict:
        """Session totals, rates, and coverage following the single rule in `truediv/coverage.py`."""
        return coverage.totals([*coverage.tracker_figures(self, now), *[coverage.UNREADABLE] * self.unreadable])
