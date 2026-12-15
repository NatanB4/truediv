"""Manage inventory baselines, consumption and return evidence for a map entry.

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

A return read after reconnecting from a map supplies the next baseline immediately. Its loot waits for the
same map instance to load, using the original reading and its evidence once the character is confirmed.

`stale_baseline_entries` comes from runs saved before this rule. New runs do not use it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial

from truediv import consumption_review, return_view as view
from truediv.league_return import without_quotes
from truediv.loot_diff import Spot, gained, held, lost, merge
from truediv.quotes import Inventory
from truediv.run_model import Location, ReturnRead, Run


@dataclass(frozen=True)
class RelogReturn:
    """An inventory read whose character was confirmed by loading the same instance."""

    back: ReturnRead | None
    loot: Inventory | None
    visible_loot: Inventory | None


@dataclass(frozen=True)
class EntryBase:
    inventory: Inventory
    ref: object | None
    at: datetime | None
    spots: tuple[Spot, ...]
    pieces: tuple[view.Piece, ...] | None
    pending_quantities: dict[str, str]


class RunInventoryMixin:
    """Uses the current map, location and timestamps maintained by RunTracker."""

    def __init__(self) -> None:
        self.last_inventory: Inventory | None = None
        self._baseline: Inventory | None = None
        self._entry_baseline: Inventory | None = None
        # Is the last complete reading still a fresh baseline? Same for the frozen baseline.
        self.last_inventory_fresh = False
        self._last_estimated_counts = self._baseline_estimated_counts = False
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
        self.relog_at: datetime | None = None
        self.relog_logged_at: datetime | None = None
        self._relog_subarea: tuple[str, int] | None = None
        self._held_read_clean: bool | None = None  # None until a return is held or invalidated by another login.
        self._held_read: Callable[[], Inventory | None] | None = None
        self.held_read_ref: object | None = None
        self._held_visible: tuple[Inventory, bool] | None = None
        self.last_failure: tuple[datetime, str] | None = None  # Last unread return and the reason.
        self.unclassified_transition: tuple[datetime, str] | None = None  # Time and area ID of the pending interruption.
        self.carried: Run | None = None  # Map without a league whose return carried over from the first choice (league_return.py).
        # Reference grid for consumption: the previous map's return grid.
        self._consumption_ref: Inventory | None = None
        self._consumption_estimated_counts = False
        self._consumption_read_ref: object | None = None
        self._pending_consumed: Inventory = {}
        self._pending_consumption_estimated = False
        self._pending_reviews: tuple[consumption_review.QuantityReview, ...] = ()
        # Opaque reference (e.g. stored reading ID) for the last grid and the frozen baseline.
        self._last_ref: object | None = None
        self._baseline_ref: object | None = None
        self._entry_baseline_ref: object | None = None
        self.entry_base_at: datetime | None = None  # When the current entry's baseline was read.
        self.last_return: ReturnRead | None = None  # Only after a reading linked to the map entry.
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

    def _freeze_baseline(self) -> None:
        # Freeze the baseline upon leaving the Hideout for a map, using only a complete, fresh reading.
        fresh = self.last_inventory_fresh and self.last_inventory is not None
        self._baseline = self.last_inventory if fresh else None
        self._baseline_estimated_counts = fresh and self._last_estimated_counts
        self.baseline_fresh, self.baseline_at = fresh, self.last_inventory_at if fresh else None
        self._baseline_ref = self._last_ref if fresh else None
        self._baseline_spots = self._last_spots if fresh else ()
        self._baseline_pieces = self._last_pieces if fresh else None
        self._baseline_pending_quantities = self._last_pending_quantities if fresh else {}
        ref, now = self._consumption_ref, self._baseline
        pending = self._consumption_pending_quantities.keys() | self._baseline_pending_quantities.keys()
        self._pending_consumed, self._pending_reviews = {}, ()
        self._pending_consumption_estimated = False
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
            self._pending_consumption_estimated = self._consumption_estimated_counts and bool(
                self._pending_consumed or self._pending_reviews)
        self.discard_consumption_reference()

    def unprice_pending_consumption(self) -> None:
        """The next map has no active league. Earlier readings still prove quantities."""
        self._pending_consumed = consumption_review.without_market_prices(self._pending_consumed)
        self._pending_reviews = tuple(review.quantities_only() for review in self._pending_reviews)

    def _apply_entry_inventory(self, run: Run) -> None:
        run.estimated_counts |= self._baseline_estimated_counts or self._pending_consumption_estimated
        run.consumed = merge(run.consumed, self._pending_consumed)
        if self._pending_reviews:
            run.consumption_pending = True
            run.consumption_reviews[run.entries] = self._pending_reviews
        self._pending_consumed = {}
        self._pending_reviews = ()
        self._pending_consumption_estimated = False
        self._entry_baseline, self._entry_baseline_ref = self._baseline, self._baseline_ref
        self._entry_pending_quantities = self._baseline_pending_quantities
        self._entry_pieces = self._baseline_pieces
        self.entry_base_at, self._entry_spots = self.baseline_at, self._baseline_spots

    def _save_entry_base(self) -> EntryBase | None:
        if self._entry_baseline is None:
            return None
        return EntryBase(self._entry_baseline, self._entry_baseline_ref, self.entry_base_at,
                         self._entry_spots, self._entry_pieces, self._entry_pending_quantities)

    def _restore_entry_base(self, base: EntryBase) -> None:
        self._entry_baseline, self._entry_baseline_ref = base.inventory, base.ref
        self.entry_base_at, self._entry_spots = base.at, base.spots
        self._entry_pieces, self._entry_pending_quantities = base.pieces, base.pending_quantities

    def _abandon_pending(self) -> None:
        """Close the entry as unread while preserving any loot already credited."""
        if self._awaiting_return and self.current and self._partial_loot is None:
            self.current.missing_segments += 1
        self._partial_loot = None
        self._awaiting_return = False
        self.unclassified_transition = None
        self._clear_relog()

    def _clear_relog(self) -> None:
        self.relog_at = self._held_read = self.held_read_ref = self._held_visible = None
        self.relog_logged_at = self._relog_subarea = self._held_read_clean = None

    def _resolve_relog(self, same_instance: bool) -> RelogReturn | None:
        """The next completed map load decides whether this read was from the character who left the map."""
        if not same_instance or not self.has_held_return:
            self._abandon_pending()
            return None
        run = self.current
        self.last_return = None
        visible = self._add_visible_return(run, *self._held_visible) if self._held_visible is not None else None
        loot = self._held_read() if self._held_read is not None else visible
        back = self.last_return
        self._awaiting_return, self._partial_loot = False, None
        self._clear_relog()
        return RelogReturn(back, loot, visible)

    def credit_visible_return(self, inventory: Inventory, pieces: list[view.Piece],
                              covered: view.Cells, spots: tuple[Spot, ...], *, estimated_counts: bool = False
                              ) -> Inventory | None:
        """Saves the diff for readable cells. A complete reading can still correct the same entry."""
        run = self.current
        if self.unclassified_transition is not None:
            return None
        if not self._awaiting_return or run is None or self._partial_loot is not None or self.has_held_return:
            return None
        loot = {}
        clean = self._return_clean and self._entry_baseline is not None
        if clean and self._entry_pieces is not None:
            covered = view.expand_cover(covered, self._entry_pieces, pieces)
            before = view.without_covered(self._entry_baseline, self._entry_pieces, covered)
            after = view.without_covered(inventory, pieces, covered)
            before_spots = tuple(spot for spot in self._entry_spots if not spot.cells & covered)
            after_spots = tuple(spot for spot in spots if not spot.cells & covered)
            pending_before = view.pending_quantities(piece for piece in self._entry_pieces if not piece.cells & covered)
            pending_after = view.pending_quantities(piece for piece in pieces if not piece.cells & covered)
            pending = pending_before | pending_after
            loot = gained(*held(before, before_spots, after, after_spots), pending=pending)
        if self.awaiting_character:
            self._held_visible = (loot, estimated_counts)
            self._held_read_clean = clean
            return None
        return self._add_visible_return(run, loot, estimated_counts)

    def _add_visible_return(self, run: Run, loot: Inventory, estimated_counts: bool) -> Inventory:
        self._partial_loot = without_quotes(loot) if run is self.carried else loot
        if loot:
            run.estimated_counts |= estimated_counts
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
                 pieces: tuple[view.Piece, ...] | None = None, estimated_counts: bool = False,
                 return_estimated_counts: bool = False) -> Inventory | None:
        """Grid read in the Hideout (return capture or inventory opened by the player).

        `complete=False` (partial reading): does not become a baseline. The entry
        waiting for return stays pending, and the current baseline becomes invalid because the visible
        inventory differs from the last complete reading.

        Pending partial return: use `return_view` (truediv/return_view.py) in place of `inventory`
        for loot. `return_lost` flags the entry as unread.

        `spots`: uniques from `inventory` with outlines (`return_spots` is the equivalent for `return_view`). A unique
        in the same spot on baseline and return is the same piece even if read under another key (`loot_diff.held`)."""
        self.last_return = None
        if self.unclassified_transition is not None and self.location is not Location.HIDEOUT:
            return None
        if not complete:
            self.last_inventory_fresh = False
            self.version += 1
            return None
        loot = None
        quantities = pending_quantities or {}
        run = self.current if self._awaiting_return else None
        if self.unclassified_transition is not None:
            # An observed grid after the detour can seed the next map, but cannot serve as return evidence.
            self._abandon_pending()
        elif run is not None:
            seen, seen_spots = (return_view, return_spots) if return_view is not None else (inventory, spots)
            seen_quantities = (return_quantities or {}) if return_view is not None else quantities
            cells = (return_pending_cells if return_view is not None else pending_cells) or {}
            clean = self._return_clean and not return_lost
            composite = return_view is not None
            estimated = estimated_counts or return_estimated_counts
            consumption_estimated = estimated_counts or (composite and return_estimated_counts)
            if not self.awaiting_character:
                loot = self._credit_return(run, ref, seen, seen_spots, seen_quantities, cells, clean,
                                           composite, estimated, consumption_estimated,
                                           return_lost, return_estimated_counts)
            elif self._held_read is None:
                # Further reads can update the baseline without changing this observation or its visual evidence.
                self._held_read = partial(self._credit_return, run, ref, seen, seen_spots, seen_quantities, cells,
                                          clean, composite, estimated, consumption_estimated,
                                          return_lost, return_estimated_counts)
                self.held_read_ref = ref
                self._held_read_clean = self._held_read_clean or (clean and self._entry_baseline is not None)
        elif self._consumption_ref is None and not self.runs:
            self._consumption_ref, self._consumption_spots = inventory, spots  # First grid in the session.
            self._consumption_estimated_counts = estimated_counts
            self._consumption_pending_quantities = quantities
            self._consumption_pending_cells = pending_cells or {}
            self._consumption_read_ref = ref
        if not self.awaiting_character:
            self._awaiting_return, self._partial_loot = False, None
        self.last_failure = None
        self.unclassified_transition = None
        self.last_inventory, self._last_ref, self._last_spots = inventory, ref, spots
        self._last_estimated_counts = estimated_counts
        self._last_pending_quantities = quantities
        self._last_pieces = pieces
        self._last_pending_cells = pending_cells or {}
        self.last_inventory_fresh, self.last_inventory_at = True, at
        if self.first_inventory_at is None:
            self.first_inventory_at = at or datetime.now(UTC)
        self.version += 1
        if run is not None and run is self.carried and not self.awaiting_character:
            self.carried = None
            self.close_session(at or datetime.now(UTC))
        return loot

    def _credit_return(self, run: Run, ref: object | None, seen: Inventory, seen_spots: tuple[Spot, ...],
                       quantities: dict[str, str], cells: consumption_review.PendingCells, clean: bool,
                       composite: bool, estimated_counts: bool, consumption_estimated: bool,
                       return_lost: bool, return_estimated_counts: bool) -> Inventory | None:
        """Use the same entry baseline and loot calculation for an immediate or confirmed return."""
        base = self._entry_baseline if clean else None
        loot = entry_loot = None
        pending, before_cells = {}, {}
        return_stacks = None if return_lost or quantities.keys() - cells.keys() else {
            key: (seen[key].quantity if key in seen else 0, cells.get(key, ()))
            for key in dict.fromkeys((*seen, *quantities))
        }
        if base is None:
            if self._partial_loot is None:
                run.missing_segments += 1
        else:
            run.estimated_counts |= estimated_counts
            pending = self._entry_pending_quantities | quantities
            before_cells = view.pending_cells(self._entry_pieces or ()) if pending else {}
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
                                      self.entry_base_at if base is not None else None, pending, before_cells,
                                      return_stacks, return_estimated_counts)
        self._consumption_ref = seen if clean else None
        self._consumption_estimated_counts = clean and consumption_estimated
        self._consumption_spots = seen_spots
        self._consumption_pending_quantities = quantities
        self._consumption_pending_cells = cells
        self._consumption_read_ref = None if composite else ref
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

    def discard_consumption_reference(self) -> None:
        """Drop the reference and its estimate marker together."""
        self._consumption_ref = None
        self._consumption_estimated_counts = False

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
    def awaiting_character(self) -> bool:
        return self.pending and self.relog_at is not None

    @property
    def has_held_return(self) -> bool:
        return self._held_read is not None or self._held_visible is not None

    @property
    def has_complete_held_return(self) -> bool:
        return self._held_read is not None

    @property
    def relog_can_confirm(self) -> bool | None:
        """Whether a held return can still be confirmed, or None while no grid has been read."""
        return self._held_read_clean

    @property
    def return_provable(self) -> bool:
        """The visual evidence still supports the return, independently of the relog check."""
        return self.pending and self._return_clean

    @property
    def return_has_visible_loot(self) -> bool:
        return self.pending and bool(self._partial_loot)
