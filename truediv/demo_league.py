"""League and provenance in demo mode (W7): the same `state.league`, per-category dates, and stacks
with price, source, date, and rate that the engine records, using simulated data.

Displays the current unconfirmed league (until the player confirms in the header), a category with
stale prices, an item without a quote, and older maps for which no league was recorded.
"""

from datetime import datetime, timedelta

from truediv.messages import say
from truediv.contracts import Catalog
from truediv.demo_sessions import EMPTY_PERIOD
from truediv.league import LIST_OK, UNKNOWN
from truediv.quote_age import MAX_QUOTE_AGE, UNIT_IDS
from truediv.quotes import SOURCE_NINJA, SOURCE_NONE, Inventory, Stack, stamped, total
from truediv.runs import Location

OTHER_LEAGUE = "Forbidden Rites"
_CATEGORIES = (("Currency", 35), ("Fragments", 35), ("Runes", 60 * 30))


class DemoLeague:
    def __init__(self, catalog: Catalog, now: datetime) -> None:
        self.catalog = catalog
        self.now = now
        snapshot = catalog.snapshot()
        self.id, self.rate = snapshot.league, snapshot.exalted_per_divine
        self.home = self.id  # League of the simulated maps and stats. Switching leagues does not change theirs.
        self.chosen_at: str | None = None  # None: in use without confirmation.
        self.quoted_at = (now - timedelta(minutes=35)).isoformat()
        # A rune from the catalog represents an item with no quote in this league (excluded from the sum, not counted as 0).
        self.unquoted = next((item.id for item in catalog.items() if item.category == "Runes"), None)

    def tag(self) -> tuple[str, bool]:
        return self.id, self.chosen_at is not None

    def stack(self, key: str, quantity: int) -> Stack:
        """Stack read now, with the catalog quote and provenance, as with the engine's `Pricing.reprice`."""
        item = self.catalog.get(key)
        unit = item.value_divine if item and key != self.unquoted else 0.0
        if not unit:
            return stamped(quantity, None, SOURCE_NONE, None, self.rate)
        # Example wide range for Chaos Orb. Shows the low–medium–high bar and the "~" price.
        band = {"low": unit * 0.8, "high": unit * 1.35, "range_source": "ninja_confidence"} if key == "chaos" else {}
        return stamped(quantity, unit, SOURCE_NINJA, self.quoted_at, self.rate, **band)

    def rune(self, quantity: int) -> Inventory:
        """The demo's unquoted item, to add to a reading."""
        return {self.unquoted: self.stack(self.unquoted, quantity)} if self.unquoted else {}

    def reprice(self, inventory: Inventory) -> Inventory:
        return {key: self.stack(key, stack.quantity) if self.catalog.get(key) else stack
                for key, stack in inventory.items()}

    def handle(self, message: dict, tracker) -> dict:
        league = message.get("league")
        if league not in (self.id, OTHER_LEAGUE):
            return {"type": "error", **say("engine.league.choose")}
        changed = league != self.id
        now = datetime.now().astimezone()
        self.id, self.chosen_at = league, now.isoformat()
        if changed:  # As in the engine, close the open map because it belongs to the old league. The tracker restarts outside the map.
            tracker.close_session(now)
            tracker.location, tracker.area, tracker.since = Location.UNKNOWN, None, None
            tracker.version += 1
            return {"type": "notice", **say("engine.league.demo_active", league=league)}
        for run in tracker.runs:  # As in the engine, applies to the open map and, if requested by the player, to maps in the session.
            if run.league == league and (run.ended_at is None or message.get("include_session") is True):
                run.league_confirmed = True
        tracker.version += 1
        return {"type": "notice", **say("engine.league.confirmed", league=league)}

    def state(self, runs: list) -> dict:
        counts: dict[str | None, int] = {}
        for run in runs:
            counts[run.league] = counts.get(run.league, 0) + 1
        available = [{"id": name, "name": name, "fetched_at": self.quoted_at} for name in dict.fromkeys((self.id, OTHER_LEAGUE))]
        earlier = sum(1 for run in runs if run.league == self.id and not run.league_confirmed and run.ended_at)
        return {"id": self.id, "name": self.id, "confirmed": self.chosen_at is not None,
                "chosen_by": "player" if self.chosen_at else None, "chosen_at": self.chosen_at, "listed": True, "retired": False,
                "available": available, "available_at": self.quoted_at, "unconfirmed_maps": earlier,
                "list": LIST_OK, "can_confirm": self.chosen_at is None, "latest_app": None,
                "session": [{"league": league, "maps": maps} for league, maps in counts.items()]}

    def buckets(self) -> list[dict]:
        """Demo `stats.leagues`: recent maps in the launch league and older maps without a recorded league.
        After a switch, the new league appears with no maps (the dashboard adds its tab)."""
        return [{"league": league, "runs": 6, "left_out": 0} for league in (self.home, None)]

    def periods(self, asked: object, periods: dict) -> dict:
        """Statistics for the requested league (current league if none requested). Only the simulated maps' league and
        the "unrecorded" league have data. Another league has no maps yet."""
        shown = asked or self.id
        return periods if shown in (self.home, UNKNOWN) else {key: EMPTY_PERIOD for key in periods}

    def prices(self) -> dict:
        """Demo `state.prices`: one category (Runes) went stale, which the overall date would hide."""
        categories = [{"category": category, "quotes": 40,
                       "fetched_at": (self.now - timedelta(minutes=minutes)).isoformat()}
                      for category, minutes in _CATEGORIES]
        total = sum(1 for item in self.catalog.items() if item.id not in UNIT_IDS)
        missing = int(self.unquoted is not None)  # The demo's unquoted rune.
        quotes = {"state": "partial" if missing else "ok", "total": total, "valid": total - missing, "expired": 0,
                  "missing": missing, "unverified": 0, "expired_since": None, "newest_at": self.quoted_at,
                  "max_age_days": MAX_QUOTE_AGE.days, "rate": "ok", "rate_at": self.quoted_at}
        return {"quotes": quotes, "community_expired": False, "league": self.id, "loaded": True, "categories": categories,
                "ninja_at": self.quoted_at,
                "ninja_cached": False, "community_at": None, "community_cached": True, "enabled": False,
                "updates": {"ninja": None, "community": None},
                "refreshing": False, "refresh_wait": 0}

    @staticmethod
    def session_loot(runs: list, describe) -> list[dict]:
        """Session loot by item, one batch per quote (as in `LeagueMixin._session_loot`)."""
        return describe(total((key, stack) for run in runs for key, stack in run.counted_loot.items()))
