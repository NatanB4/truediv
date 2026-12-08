"""Shared contracts for catalog, vision, log_watcher, and stats.

Changes here go through the tech lead because other parts depend on these types.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol


CRISIS_FRAGMENT_IDS = frozenset({
    "ancient-crisis-fragment",
    "faded-crisis-fragment",
    "weathered-crisis-fragment",
})


@dataclass(frozen=True)
class CatalogItem:
    """1x1 item with a cached icon and a quote."""

    id: str  # Stable source ID (e.g. "divine").
    name: str  # Official English name (e.g. "Divine Orb").
    category: str  # Source type (e.g. "Currency", "Runes", "Breach").
    icon_path: Path  # Locally cached PNG.
    value_divine: float  # Unit value in Divine Orbs.
    value_exalted: float  # Unit value in Exalted Orbs.


@dataclass(frozen=True)
class PriceSnapshot:
    """Metadata for the quote used (for reproducing calculations later)."""

    league: str
    fetched_at: str  # ISO 8601 in UTC.
    exalted_per_divine: float
    source: str  # E.g. "poe.ninja".


class Catalog(Protocol):
    """What vision.py needs from the catalog. Read-only, with no network access."""

    def items(self) -> list[CatalogItem]: ...

    def get(self, item_id: str) -> CatalogItem | None: ...

    def snapshot(self) -> PriceSnapshot: ...


@dataclass(frozen=True)
class GridRect:
    """Calibrated 12x5 inventory rectangle in screenshot pixels."""

    left: int
    top: int
    width: int
    height: int
    cols: int = 12
    rows: int = 5


@dataclass
class DetectedItem:
    row: int
    col: int
    item_id: str | None  # Confirmed identity, even if the quantity is pending.
    name: str | None
    quantity: int | None  # None = uncertain count, without value until verified.
    confidence: float  # 0..1, normalized correlation score.
    value_divine_unit: float | None
    value_divine_total: float | None
    value_exalted_total: float | None
    pending_item_id: str | None = None  # Also accepted from older quantity-pending readings.
    suggested_name: str | None = None  # An unconfirmed identity offered for review.

    @property
    def art_read(self) -> bool:
        """Identified art, including items still waiting for a quantity reading."""
        return self.item_id is not None or (self.quantity is None and self.name is not None)

    @property
    def confirmed(self) -> bool:
        """Both the identity and the quantity can contribute to inventory totals."""
        return self.item_id is not None and self.quantity is not None

    @property
    def pending_quantity_id(self) -> str | None:
        return (self.item_id or self.pending_item_id) if self.quantity is None else None


WAYSTONE_LEVEL_PENDING = "Waystone, nível a confirmar"


# A unique the reader recognizes as unique but cannot name (art outside the catalog, or a near tie between art
# for two different names). Enters the inventory with this key and no value. The player identifies it.
UNIDENTIFIED_UNIQUE_KEY = "unique_unidentified"
UNIDENTIFIED_UNIQUE_NAME = "Único a confirmar"


@dataclass(frozen=True)
class UnidentifiedUnique:
    """One "unidentified unique" from the latest reading: its location and what the reader suggests.

    The UI shows the outline (row, column, width, and height in 12x5 grid cells) and lets the player
    choose a name. `candidates` are suggestions only (names of the closest art matches, best first), and
    may all be wrong. There is no value, so `value_divine` is always None until the player identifies it."""

    row: int
    col: int
    width: int
    height: int
    candidates: tuple[str, ...]
    confidence: float  # NCC of the closest art match (0..1), distinct from the probability that a candidate is correct.
    kind: str = UNIDENTIFIED_UNIQUE_KEY
    value_divine: float | None = None


@dataclass
class SnapshotResult:
    items: list[DetectedItem] = field(default_factory=list)
    empty_cells: int = 0
    unrecognized_cells: int = 0
    total_divine: float = 0.0
    total_exalted: float = 0.0
    elapsed_ms: float = 0.0
    # Cells covered by pieces read (currency, other valuables, uniques, and large items) when the
    # reader segments the whole grid. None for the currency-only reader (where `empty_cells` applies).
    occupied_cells: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)
