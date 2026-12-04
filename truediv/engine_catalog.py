"""The part of `Engine` that opens the item catalog. Without it, the engine starts in degraded mode and warns the player (M1 from engine QA).

Previously, a missing or corrupt `catalog.json` prevented the engine from starting and the cause appeared nowhere.
Now it starts with an empty catalog. Time, deaths, and maps still count, and **no reading counts**
(all become partial). Without icons, a full inventory could be read as empty and become a baseline or zero loot.

A file that cannot be read as a catalog is set aside (renamed with the date) and never deleted. On the next launch,
the package or repository seed recreates it. A file that just failed to open this time (permissions, antivirus) stays in place.
"""

from datetime import datetime
from enum import StrEnum
import os
from pathlib import Path

from truediv.messages import EMPTY_MESSAGE, message_text
from truediv.catalog import LocalCatalog
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.engine_guard import stack

_set_aside: set[Path] = set()  # Catalogs set aside in this process. If startup is retried, report the same reason.
CATALOG_OFF = "catálogo de itens fora do ar"  # Reason for a partial reading.


class CatalogProblem(StrEnum):
    MISSING = "missing"
    BROKEN = "broken"
    UNAVAILABLE = "unavailable"


PROBLEMS = {
    CatalogProblem.MISSING: message_text("engine.catalog.missing"),
    CatalogProblem.BROKEN: message_text("engine.catalog.broken"),
    CatalogProblem.UNAVAILABLE: message_text("engine.catalog.unavailable"),
}


class EmptyCatalog:
    """Catalog without items, with the same contract as `LocalCatalog`. Rate 0 already represents a league without quotes."""

    def items(self) -> list[CatalogItem]:
        return []

    def get(self, item_id: str) -> CatalogItem | None:
        return None

    def snapshot(self) -> PriceSnapshot:
        return PriceSnapshot("", "", 0.0, "")

    def stored_snapshot(self) -> PriceSnapshot:
        return self.snapshot()

    def price_at(self, item_id: str) -> str | None:
        return None

    def last_quote(self, item_id: str) -> tuple[float | None, str | None]:
        return None, None

    def last_value(self, item_id: str) -> float | None:
        return None


def set_aside(path: Path, now: datetime | None = None) -> Path | None:
    """`catalog.json` → `catalog-broken-<data>.json`, without deleting or overwriting anything. `None` if it failed."""
    now = now or datetime.now()
    target = path.with_name(f"{path.stem}-broken-{now:%Y%m%d-%H%M%S-%f}{path.suffix}")
    try:
        if target.exists():
            return None
        os.rename(path, target)
    except OSError:
        return None
    return target


def open_local(engine, cache: Path) -> LocalCatalog | EmptyCatalog:
    """The cached catalog or an empty one if it cannot be opened. The reason stays in `engine.catalog_problem` and the traceback in the log."""
    path = cache / "catalog.json"
    try:
        catalog = LocalCatalog(cache)
        if catalog.items():
            return catalog
        error: Exception = ValueError("catálogo sem itens")
    except Exception as problem:  # noqa: BLE001 - Log the stack trace for truncated JSON, missing keys, or incorrect types.
        error = problem
    if isinstance(error, FileNotFoundError):
        kind = CatalogProblem.BROKEN if path in _set_aside else CatalogProblem.MISSING
    elif isinstance(error, (OSError, MemoryError, RecursionError)):  # The file is not the problem. Leave it in place.
        kind = CatalogProblem.UNAVAILABLE
    else:
        kind = CatalogProblem.BROKEN
    aside = set_aside(path) if kind is CatalogProblem.BROKEN and path.exists() else None
    if aside:
        _set_aside.add(path)
    engine.catalog_problem = kind
    kept = f", guardado como {aside.name}" if aside else ""
    engine.log(f"Catálogo de itens fora do ar ({kind.value}): {type(error).__name__}{kept}.\n{stack(error)}", show=False)
    return EmptyCatalog()


class CatalogMixin:
    """Uses `log` from `Engine`."""

    catalog_problem: CatalogProblem | None = None

    def _warn_catalog(self) -> None:
        """Notifies the player when the engine loop starts, after startup messages."""
        if self.catalog_problem is not None:
            self.log(PROBLEMS[self.catalog_problem])

    def _catalog_state(self) -> dict:
        problem = self.catalog_problem
        return {"ok": problem is None, "problem": problem.value if problem else None,
                **(PROBLEMS[problem].fields if problem else EMPTY_MESSAGE)}
