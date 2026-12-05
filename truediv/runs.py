"""Turns log events and inventory grids into runs with profit and time.

A run is a map (area + seed). Returning to the same seed after the Hideout reenters
the same run. A different seed closes the run and opens a new one.

Without passing through the Hideout, the entry continues in the map instance, in a subarea opened from inside
(Abyss, Delirium, Incursion: `log_watcher.is_subarea`), on return from it, or on reloading the map after death.
Loot for that entry spans the pre-map baseline through the return to the Hideout. A town is not a subarea (stash
and vendor), so it still invalidates the return like any other area.

A map closed with the session (app closed using X) and seen again in the same instance (same area and seed)
within `REENTRY_WINDOW` continues the run without charging the strategy again or using another tablet use.
Entries Client.txt shows while the app was closed are left unread (`replayed`).

Loot per entry = return grid − baseline grid before entry. The baseline is the last complete reading
in the Hideout, so stashing items between maps neither counts as a loss nor hides loot.

Only a complete reading (status in `truediv/read_quality.py`) becomes a baseline. It must be
fresh: read after leaving the last map (return capture qualifies), with no visit to another area
and no observed, unread inventory change since the reading. An entry without a fresh baseline has no
loot and is flagged in `missing_segments` (profit "?"). Never diff against a grid from before a different map.

A partial or failed return reading leaves the entry pending. If capture contains a tooltip, the readable part
counts immediately and the segment is flagged until covered cells are reviewed. The next complete Hideout reading before
the next map qualifies as the return only if the engine saw everything that happened to the inventory
(`inventory_moved` and engine_proof.py). If the player enters the next map or closes the session
without that reading, the flag and the loot already read remain.

`stale_baseline_entries` comes from runs saved before this rule. New runs do not use it.
"""

from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Callable

from truediv import consumption_review, coverage, return_view as view
from truediv.costs import RunCost
from truediv.league_return import without_quotes
from truediv.log_watcher import AreaGenerated, AreaLoaded, Death, GameExited, LogEvent, is_hideout, is_map, stays_inside
# Inventory calculations live in loot_diff.py and Stack and Inventory live in quotes.py. Import from here or there.
from truediv.loot_diff import Spot, counted, gained, held, inventory_from, lost, merge, value_of  # noqa: F401
from truediv.quotes import Inventory, Stack, combined, resized  # noqa: F401
from truediv.run_level import LiveLevels
from truediv.run_model import ReturnRead, Run  # noqa: F401 - Run data lives in run_model.py.


# A map that closes with the engine (app closed or crashed) and is seen again within this window stays open
# because its instance still exists. Also applies to a map left open by a crash (engine_quality.OPEN_RUN_KEPT).
REENTRY_WINDOW = timedelta(minutes=30)


class Location(Enum):
    UNKNOWN = "unknown"
    LOADING = "loading"
    MAP = "map"
    HIDEOUT = "hideout"
    OTHER = "other"


class RunTracker:
    def __init__(self, pricing: Callable[[], RunCost | None] | None = None,
                 league: Callable[[], tuple[str | None, bool]] | None = None) -> None:
        self.pricing = pricing or (lambda: None)
        self.league = league or (lambda: (None, False))  # (current league, confirmed?) on map entry.
        self.runs: list[Run] = []
        self.location = Location.UNKNOWN
        self.area: str | None = None
        self.since: datetime | None = None
        self.session_started: datetime | None = None
        self.last_inventory: Inventory | None = None
        self._baseline: Inventory | None = None
        self._entry_baseline: Inventory | None = None
        # Is the last complete reading still a fresh baseline? Same for the frozen baseline.
        self.last_inventory_fresh = False
        self.last_inventory_at: datetime | None = None
        # First grid read this session (loot baseline). The mascot announces it once.
        # No location filter because the log may not have identified the Hideout at startup.
        self.first_inventory_at: datetime | None = None
        # Free cells in the last reading (nearly-full inventory notice) and when it happened.
        self.free_cells: int | None = None
        self.free_cells_at: datetime | None = None
        self.baseline_fresh = False
        self.baseline_at: datetime | None = None
        self._awaiting_return = False  # Entry that left the map and has not had its return read.
        self._return_clean = True  # No other area visit or visible inventory change since leaving the map.
        self._partial_loot: Inventory | None = None  # Visible loot from a return already flagged in missing_segments.
        self.last_failure: tuple[datetime, str] | None = None  # Last unread return and the reason.
        self.carried: Run | None = None  # Map without a league whose return carried over from the first choice (league_return.py).
        # Reference grid for consumption: the previous map's return grid.
        self._consumption_ref: Inventory | None = None
        self._consumption_read_ref: object | None = None
        self._pending_consumed: Inventory = {}
        self._pending_reviews: tuple[consumption_review.QuantityReview, ...] = ()
        # Opaque reference (e.g. stored reading ID) for the last grid and the frozen baseline.
        self._last_ref: object | None = None
        self._baseline_ref: object | None = None
        self._entry_baseline_ref: object | None = None
        self.entry_base_at: datetime | None = None  # When the current entry's baseline was read.
        self.last_return: ReturnRead | None = None  # Only after the reading that closed an entry.
        self._entered_at: datetime | None = None
        self._pending_level: int | None = None  # Level of the map that is loading.
        self._died = False  # Death on the map since the last load. The next load counts as a death load.
        self._heading: tuple[str, int] | None = None  # Area (and seed) of the latest load to begin.
        self._instance_loading = False  # Loading inside the map instance (subarea, return from it, or respawn).
        # Uniques with outlines (loot_diff.Spot) from the last grid, frozen baseline, entry baseline, and
        # consumption reference. They match the same piece read under another key. Empty = no outlines (key-only matching).
        self._last_spots: tuple[Spot, ...] = ()
        self._baseline_spots: tuple[Spot, ...] = ()
        self._entry_spots: tuple[Spot, ...] = ()
        self._last_pieces: tuple[view.Piece, ...] | None = None
        self._baseline_pieces: tuple[view.Piece, ...] | None = None
        self._entry_pieces: tuple[view.Piece, ...] | None = None
        self._consumption_spots: tuple[Spot, ...] = ()
        self._last_pending_quantities: dict[str, str] = {}
        self._baseline_pending_quantities: dict[str, str] = {}
        self._entry_pending_quantities: dict[str, str] = {}
        self._consumption_pending_quantities: dict[str, str] = {}
        self._last_pending_cells: consumption_review.PendingCells = {}
        self._consumption_pending_cells: consumption_review.PendingCells = {}
        # With the app closed, Client.txt saw this many entries in the last map (None if another map followed).
        # Also records whether the history read on startup reaches the closing time (`replayed`).
        self._closed_entries: int | None = 0
        self._closed_known = False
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

    def feed(self, event: LogEvent) -> None:
        if isinstance(event, GameExited):
            at = max(self.since or event.at, event.at)
            self.close_session(at + self.clock_shift)
            self.lost_track()
            self.area, self.since = None, at
            self._heading, self._died = None, False
            self._closed_entries, self._closed_known = None, False
            return
        if isinstance(event, AreaGenerated):
            inside = self._inside(event.area, event.seed)
            self._leave(event.at, inside)
            self._heading, self._pending_level = (event.area, event.seed), event.level if is_map(event.area) else None
            if is_map(event.area) and not inside:
                self._abandon_pending()
                # Freeze the baseline upon leaving the Hideout for a map, using only a complete, fresh reading.
                fresh = self.last_inventory_fresh and self.last_inventory is not None
                self._baseline = self.last_inventory if fresh else None
                self.baseline_fresh, self.baseline_at = fresh, self.last_inventory_at if fresh else None
                self._baseline_ref = self._last_ref if fresh else None
                self._baseline_spots = self._last_spots if fresh else ()
                self._baseline_pieces = self._last_pieces if fresh else None
                self._baseline_pending_quantities = self._last_pending_quantities if fresh else {}
                ref, now = self._consumption_ref, self._baseline
                pending = self._consumption_pending_quantities.keys() | self._baseline_pending_quantities.keys()
                self._pending_consumed, self._pending_reviews = {}, ()
                # Without another reading between reference and entry, the grid is the same on both sides.
                same_read = ref is now and self._consumption_read_ref is self._baseline_ref and (
                    self._consumption_pending_quantities == self._baseline_pending_quantities)
                if ref is not None and now is not None and not same_read:
                    before, after = held(ref, self._consumption_spots, now, self._baseline_spots)
                    self._pending_consumed = lost(before, after, pending=pending)
                    self._pending_reviews = consumption_review.reviews(
                        before, after, self._consumption_pending_quantities, self._baseline_pending_quantities,
                        self._consumption_read_ref, self._baseline_ref,
                        self._consumption_pending_cells, self._last_pending_cells)
                self._consumption_ref = None
        elif isinstance(event, AreaLoaded):
            self._enter(event)
        elif isinstance(event, Death) and self.location is Location.MAP and self.current:
            self.current.deaths += 1
            self._died = True
        else:
            return
        self.version += 1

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
        self._instance_loading = self._in_map and inside
        self.location, self.since = Location.LOADING, at

    def _abandon_pending(self) -> None:
        """When moving to the next map or leaving the session, keep the flag and loot already read."""
        if self._awaiting_return and self.current and self._partial_loot is None:
            self.current.missing_segments += 1
        self._partial_loot = None
        self._awaiting_return = False

    def _enter(self, event: AreaLoaded) -> None:
        self.area, self.since = event.area, event.at
        # Loading counts within the open run's window (until the next map loads).
        owner, died, self._died = self.current, self._died, False
        if owner and event.loading_seconds and owner.loading_seconds is not None:
            owner.loading_seconds += event.loading_seconds
            if died:
                owner.death_seconds = (owner.death_seconds or 0.0) + event.loading_seconds
        if self._instance_loading:  # Subarea, return from it, or reloaded map. The same entry continues.
            self._instance_loading = False
            self.location = Location.MAP
        elif is_map(event.area):
            self.location = Location.MAP
            run = self.current
            self._awaiting_return = False  # Pending issue already resolved in AreaGenerated.
            if run and (run.area, run.seed) == (event.area, event.seed):
                run.entries += 1
            elif run is None and (closed := self._closed_map(event.area, event.seed, event.at)) is not None:
                run = self._reopen(closed)  # App closed and reopened between reentries. Same map.
                run.entries += 1
            else:
                if run:
                    run.ended_at = event.at
                league, confirmed = self.league()
                run = Run(len(self.runs) + 1, event.area, event.seed, event.at, cost=self.pricing(),
                          area_level=self._pending_level, league=league, league_confirmed=confirmed)
                self.runs.append(run)
                self.session_started = self.session_started or event.at
            run.consumed = merge(run.consumed, self._pending_consumed)
            if self._pending_reviews:
                run.consumption_pending = True
                run.consumption_reviews[run.entries] = self._pending_reviews
            self._pending_consumed = {}
            self._pending_reviews = ()
            self._entry_baseline, self._entry_baseline_ref = self._baseline, self._baseline_ref
            self._entry_pending_quantities = self._baseline_pending_quantities
            self._entry_pieces = self._baseline_pieces
            self.entry_base_at, self._entry_spots = self.baseline_at, self._baseline_spots
            self._entered_at = event.at
        elif is_hideout(event.area):
            self.location = Location.HIDEOUT
        else:
            # Town or another area: inventory can change without TrueDiv seeing it (purchase or trade).
            self.location = Location.OTHER
            self.last_inventory_fresh, self._return_clean = False, False

    def credit_visible_return(self, inventory: Inventory, pieces: list[view.Piece],
                              covered: view.Cells, spots: tuple[Spot, ...]) -> Inventory | None:
        """Saves the diff for readable cells. A complete reading can still correct the same entry."""
        run = self.current
        if not self._awaiting_return or run is None or self._partial_loot is not None:
            return None
        loot = {}
        if self._return_clean and self._entry_baseline is not None and self._entry_pieces is not None:
            covered = view.expand_cover(covered, self._entry_pieces, pieces)
            before = view.without_covered(self._entry_baseline, self._entry_pieces, covered)
            after = view.without_covered(inventory, pieces, covered)
            before_spots = tuple(spot for spot in self._entry_spots if not spot.cells & covered)
            after_spots = tuple(spot for spot in spots if not spot.cells & covered)
            pending_before = view.pending_quantities(piece for piece in self._entry_pieces if not piece.cells & covered)
            pending_after = view.pending_quantities(piece for piece in pieces if not piece.cells & covered)
            pending = pending_before | pending_after
            loot = gained(*held(before, before_spots, after, after_spots), pending=pending)
        self._partial_loot = without_quotes(loot) if run is self.carried else loot
        run.add_loot(self._partial_loot)
        run.missing_segments += 1
        run.tooltip_partial_segments += int(bool(self._partial_loot))
        self.version += 1
        return self._partial_loot

    def snapshot(self, inventory: Inventory, at: datetime | None = None, ref: object | None = None,
                 complete: bool = True, return_view: Inventory | None = None,
                 return_lost: bool = False, spots: tuple[Spot, ...] = (),
                 return_spots: tuple[Spot, ...] = (), *, pending_quantities: dict[str, str] | None = None,
                 return_quantities: dict[str, str] | None = None,
                 pending_cells: consumption_review.PendingCells | None = None,
                 return_pending_cells: consumption_review.PendingCells | None = None,
                 pieces: tuple[view.Piece, ...] | None = None) -> Inventory | None:
        """Grid read in the Hideout (return capture or inventory opened by the player).

        `complete=False` (partial reading): does not become a baseline. The entry
        waiting for return stays pending, and the current baseline becomes invalid because the visible
        inventory differs from the last complete reading.

        Pending partial return: use `return_view` (truediv/return_view.py) in place of `inventory`
        for loot. `return_lost` flags the entry as unread.

        `spots`: uniques from `inventory` with outlines (`return_spots` is the equivalent for `return_view`). A unique
        in the same spot on baseline and return is the same piece even if read under another key (`loot_diff.held`)."""
        self.last_return = None
        if not complete:
            self.last_inventory_fresh = False
            self.version += 1
            return None
        loot = entry_loot = None
        quantities = pending_quantities or {}
        if self._awaiting_return and self.current:
            run = self.current
            base = self._entry_baseline if self._return_clean and not return_lost else None
            seen, seen_spots = (return_view, return_spots) if return_view is not None else (inventory, spots)
            seen_quantities = (return_quantities or {}) if return_view is not None else quantities
            pending = {}
            if base is None:
                if self._partial_loot is None:
                    run.missing_segments += 1
            else:
                pending = self._entry_pending_quantities | seen_quantities
                loot = gained(*held(base, self._entry_spots, seen, seen_spots), pending=pending)
                if pending and ref is None:  # No reading that can be saved to retain review.
                    run.missing_segments += 1
                loot = without_quotes(loot) if run is self.carried else loot
                if self._partial_loot is None:
                    run.add_loot(loot)
                    entry_loot = loot
                else:
                    run.loot, entry_loot, loot = view.reconcile_loot(run.loot, self._partial_loot, loot)
                    run.missing_segments -= 1
                    run.tooltip_partial_segments -= int(bool(self._partial_loot))
            self.last_return = ReturnRead(run, run.entries, self._entry_baseline_ref if base is not None else None,
                                          base is not None, entry_loot or {}, self._entered_at,
                                          self.entry_base_at if base is not None else None, pending)
            self._consumption_ref = seen if self._return_clean and not return_lost else None
            self._consumption_spots = seen_spots
            self._consumption_pending_quantities = seen_quantities
            self._consumption_pending_cells = (return_pending_cells if return_view is not None else pending_cells) or {}
            self._consumption_read_ref = ref if return_view is None else None
        elif self._consumption_ref is None and not self.runs:
            self._consumption_ref, self._consumption_spots = inventory, spots  # First grid in the session.
            self._consumption_pending_quantities = quantities
            self._consumption_pending_cells = pending_cells or {}
            self._consumption_read_ref = ref
        self._awaiting_return = False
        self._partial_loot = None
        self.last_failure = None
        self.last_inventory, self._last_ref, self._last_spots = inventory, ref, spots
        self._last_pending_quantities = quantities
        self._last_pieces = pieces
        self._last_pending_cells = pending_cells or {}
        self.last_inventory_fresh, self.last_inventory_at = True, at
        if self.first_inventory_at is None:
            self.first_inventory_at = at or datetime.now(UTC)
        self.version += 1
        if self.last_return is not None and self.last_return.run is self.carried:  # After reading the return, close the map without a league.
            self.carried = None
            self.close_session(at or datetime.now(UTC))
        return loot

    def return_failed(self, at: datetime, reason: str) -> None:
        """Return capture failed. The entry stays pending until a complete Hideout reading."""
        self.last_failure = (at, reason)
        self.version += 1

    def inventory_changed(self) -> None:
        """Passive reading saw an inventory different from the last reading and did not read it. The baseline is no longer valid."""
        if self.last_inventory_fresh:
            self.last_inventory_fresh = False
            self.version += 1

    def inventory_moved(self) -> None:
        """Grid changed while visible (or stayed visible without a complete reading). The baseline is invalid and the pending
        return can no longer be resolved. It remains flagged."""
        if self._awaiting_return:
            self._return_clean = False
        self.inventory_changed()
        self.version += 1

    @property
    def entry_base_ref(self) -> object | None:
        """Baseline `ref` of the current or pending entry. None if it has no baseline."""
        return self._entry_baseline_ref

    @property
    def pending(self) -> bool:
        """An entry left the map and still awaits a return reading."""
        return self._awaiting_return and self.current is not None

    @property
    def return_provable(self) -> bool:
        """A complete Hideout reading can still close the pending return with loot."""
        return self.pending and self._return_clean

    @property
    def return_has_visible_loot(self) -> bool:
        return self.pending and bool(self._partial_loot)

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
        """The session's last map, if it closed with the app (or during a session switch) and the same `area`/`seed`
        instance is seen again within `REENTRY_WINDOW` of closing, without another map in between. The deadline starts
        at closure, so time with the app closed that counts in the map window is bounded by it."""
        run = self.runs[-1] if self.runs and self.current is None else None
        if run is None or run.ended_at is None or (run.area, run.seed) != (area, seed) or self._closed_entries is None:
            return None
        if run.league is not None and run.league != self.league()[0]:  # League switched. Another character means a new map.
            return None
        return run if timedelta(0) <= at - run.ended_at <= REENTRY_WINDOW else None

    def _reopen(self, run: Run) -> Run:
        """The closed map becomes the open one again, with cost already charged. Entries made while the app was closed
        are marked unread (their loot ended up in the baseline on reopening)."""
        run.ended_at = None
        run.entries += self._closed_entries or 0
        run.missing_segments += self._closed_entries or 0
        self._closed_entries, self._closed_known = 0, False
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
        self.location, self._instance_loading = Location.UNKNOWN, False
        self._awaiting_return, self._return_clean = False, False
        self._partial_loot = None
        self.last_inventory_fresh = self.baseline_fresh = False
        self._baseline = self._entry_baseline = self._baseline_ref = self._entry_baseline_ref = None
        self.baseline_at = self.entry_base_at = self._entered_at = None
        self._baseline_spots = self._entry_spots = ()
        self._consumption_ref, self._consumption_spots, self._pending_consumed = None, (), {}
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
