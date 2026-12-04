"""Map played without a selected league: one dependency-free rule shared by badges, rates, and the database."""

from datetime import UTC, datetime

# Since when maps have been saved without a selected league (new PC). A map without a league from before that time
# predates league recording (W7). Its status is unknown, so no flag is invented.
SETTING_OPEN_SINCE = "league_open_since"


def instant(value: object) -> datetime | None:
    """Stored date with time zone (defaults to PC time zone if missing). None if absent or unreadable."""
    try:
        at = datetime.fromisoformat(value)
        return (at if at.tzinfo else at.astimezone()).astimezone(UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def made_without_league(league: object, started_at: str, open_since: object, recorded: bool) -> bool:
    """`open_since`: date saved in `SETTING_OPEN_SINCE` (text) or already parsed. `recorded`: all stored loot for the map, including
    items marked "not a drop", has complete provenance (`quotes.fully_recorded`). This proof is enough without any date."""
    if league:
        return False
    since = open_since if isinstance(open_since, datetime) else instant(open_since)
    started = instant(started_at)
    return recorded or (since is not None and started is not None and started >= since)
