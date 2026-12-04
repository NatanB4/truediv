"""Quote validity: one rule across the app, from the cached catalog to community pricing.

Only quotes with readable dates no older than `MAX_QUOTE_AGE` and no later than the clock enter sums. Otherwise,
the item is **unquoted** and stays out of the sum instead of counting as 0. Age is checked at time of use,
so quotes expire even if the engine has been open for days.

**Image recognition** does not use this rule. The price used to break ties between members with the same artwork
(truediv/level_families.py) is frozen at catalog open or snapshot switch (`FeedCatalog.get`,
`MoneyPrices.tie`). Inventory contents do not change just because the clock advanced.

The Divine Orb is the unit. It is worth 1 div with or without a quote, in any league.

PC clock: a quote more than `FUTURE_SLACK` ahead of it has no verifiable age
(clock behind or source date wrong) and is invalid. Standard library only because the price server
imports this module via `catalog.py`.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

MAX_QUOTE_AGE = timedelta(days=7)
# Community pricing: vote lifetime on the server (community_prices.VOTE_TTL_SECONDS). Known limit: one timestamp
# (`updated_at`) per league, from its newest vote, rather than per item. Any new item vote keeps the other items active.
MAX_COMMUNITY_AGE = timedelta(days=14)
FUTURE_SLACK = timedelta(days=1)  # PC clock has the wrong time zone or is hours ahead or behind.
UNIT_IDS = frozenset({"divine", "exchange:divine"})  # Unit of account.
MAX_UNIT_DIVINE = 100_000.0  # No item is worth more. Above this is malformed data (the limit in costs.py and community.py).
MIN_RATE, MAX_RATE = 0.01, 1_000_000.0  # Exalted per divine. Outside these bounds the data is invalid, so convert nothing.


def now() -> datetime:
    """Now, in UTC. One source so the fake clock in tests applies across the app."""
    return datetime.now(UTC)


def parse(value: object) -> datetime | None:
    """Timestamp with a time zone, in UTC. None if missing, unreadable, or without a time zone, since its age cannot be checked."""
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
        return date.astimezone(UTC) if date.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def price(value: object) -> float | None:
    """Usable price in divine: number from 0 through the upper limit. Booleans, text, NaN, and infinity do not qualify."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= MAX_UNIT_DIVINE else None


def rate(value: object) -> float:
    """Usable exalted per divine rate. 0.0 = no rate."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if MIN_RATE <= value <= MAX_RATE else 0.0


def counts(at: datetime | None, moment: datetime | None, max_age: timedelta = MAX_QUOTE_AGE) -> bool:
    """Is the quote from `at` valid at `moment`? `moment` None means the clock cannot measure any age."""
    return at is not None and moment is not None and moment - max_age <= at <= moment + FUTURE_SLACK


def ahead(at: datetime | None, moment: datetime | None) -> bool:
    """The date is ahead of the clock by more than the tolerance, or the clock cannot be used. Age is unknown."""
    return at is not None and (moment is None or at > moment + FUTURE_SLACK)


class AgedPrices:
    """Quotes by key, each with its date: the lowest still-valid quote and the lowest known quote.

    `at`: fixed time (tests and measurements). `moment`: supplies a time on each lookup (`FeedCatalog.moment`, the
    same clock as for currencies. None means it cannot be used). Without either, use the PC clock."""

    def __init__(self, at: datetime | None = None, moment: Callable[[], datetime | None] | None = None) -> None:
        self._moment = (lambda: at) if at is not None else moment or (lambda: now())
        self._rows: dict[str, list[tuple[float, datetime | None]]] = {}

    def add(self, key: str, value: object, fetched_at: object) -> None:
        number = price(value)
        if number is not None:
            self._rows.setdefault(key, []).append((number, parse(fetched_at)))

    def valid(self, key: str) -> float | None:
        moment = self._moment()
        return min((value for value, at in self._rows.get(key, ()) if counts(at, moment)), default=None)

    def last(self, key: str) -> float | None:
        return min((value for value, _ in self._rows.get(key, ())), default=None)

    def since(self, cutoff: datetime) -> dict[str, float]:
        """The lowest quote for each key among quotes from `cutoff` onward."""
        found = {key: min((value for value, at in rows if at is not None and at >= cutoff), default=None)
                 for key, rows in self._rows.items()}
        return {key: value for key, value in found.items() if value is not None}

    def all_valid(self) -> dict[str, float]:
        found = {key: self.valid(key) for key in self._rows}
        return {key: value for key, value in found.items() if value is not None}
