"""Data for a run (one map) and the reading that closed an entry. RunTracker (runs.py) assembles it.

Split out from runs.py, which re-exports `Run` and `ReturnRead` (import from either place)."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from truediv.consumption_review import PendingCells, QuantityReview
from truediv.costs import RunCost
from truediv.loot_diff import counted, merge, value_of
from truediv.quotes import Inventory


class Location(Enum):
    UNKNOWN = "unknown"
    LOADING = "loading"
    MAP = "map"
    HIDEOUT = "hideout"
    OTHER = "other"


@dataclass
class Run:
    number: int
    area: str
    seed: int
    started_at: datetime
    ended_at: datetime | None = None
    entries: int = 1
    deaths: int = 0
    map_seconds: float = 0.0
    loot: Inventory = field(default_factory=dict)
    # Entries missing a baseline or return grid, making profit incomplete.
    missing_segments: int = 0
    # Cost frozen on entry (active profile) and what disappeared from inventory.
    cost: RunCost | None = None
    consumed: Inventory = field(default_factory=dict)
    # Numbers (1, 2, ...) of entries whose baseline did not come from a Hideout reading
    # taken after the previous return.
    stale_baseline_entries: list[int] = field(default_factory=list)
    # Idle time in the Hideout while this run was open (between reentries and
    # until the next map). Hideout pause subtracts this from real elapsed time.
    hideout_seconds: float = 0.0
    # Items the player marked "not a drop" (trade, purchase, stash). They stay
    # saved in `loot`, but neither they nor anything derived from them in later reads count.
    excluded: list[str] = field(default_factory=list)
    # Map area level (from "Generating level N"). None in runs recorded before it was tracked.
    area_level: int | None = None
    # Loading screens in the run window (through the next map), with their durations from the log.
    # None = run recorded before measurement, distinct from zero.
    loading_seconds: float | None = 0.0
    # Loading immediately after a map death (proxy for time lost).
    death_seconds: float | None = 0.0
    # League in use when the map started and whether the player had selected or confirmed it.
    # None = run recorded before league recording ("unrecorded").
    league: str | None = None
    league_confirmed: bool = False
    # Unreadable secondary database field read as neutral (truediv/run_check.py). The badge is at least "~".
    damaged: bool = False
    # Map recovered by correcting an old record, with no current entry.
    historical_open: bool = field(default=False, repr=False, compare=False)
    consumption_pending: bool = False  # A consumption quantity difference was excluded.
    consumption_reviews: dict[int, tuple[QuantityReview, ...]] = field(default_factory=dict, repr=False, compare=False)
    tooltip_partial_segments: int = 0  # Of the entries counted in missing_segments, those that already have visible loot.
    estimated_counts: bool = False  # At least one grid used in the count was read at an unvalidated size.

    @property
    def counted_loot(self) -> Inventory:
        return counted(self.loot, self.excluded)

    @property
    def loot_divine(self) -> float:
        return value_of(self.counted_loot)

    @property
    def cost_divine(self) -> float:
        return self.cost.total if self.cost else 0.0

    @property
    def profit_divine(self) -> float:
        return self.loot_divine - self.cost_divine

    def add_loot(self, extra: Inventory) -> None:
        self.loot = merge(self.loot, extra)


@dataclass(frozen=True)
class ReturnRead:
    """The reading that closed a map entry, with its baseline and loot for later review."""

    run: Run
    entry: int
    base_ref: object | None  # `ref` of the reading used as baseline. None if there was no baseline.
    base_fresh: bool
    loot: Inventory
    entered_at: datetime | None  # Map entry. Possible baselines are readings from before it.
    base_at: datetime | None = None  # When the baseline used was read.
    pending: dict[str, str] = field(default_factory=dict)  # Difference to confirm, by key and name.
    base_pending_cells: PendingCells = field(default_factory=dict)
    return_stacks: dict[str, tuple[int, tuple[tuple[int, int], ...]]] | None = None
    return_counts_estimated: bool = False
