"""Grace period for leagues temporarily missing from a successful source list."""

from datetime import datetime

from . import quote_age

DEFAULT_GRACE_SECONDS = 24 * 3600


def retained_rows(index: dict, listed: list[dict], collecting: list[dict],
                  now: datetime, grace_seconds: int) -> list[dict]:
    """Keep the published rows and their snapshots, recording the first confirmed absence on disk."""
    previous = index.get("leagues", [])
    listed_ids = {row["id"] for row in listed}
    collecting_ids = {row["id"] for row in collecting}
    plausible = any(row["id"] in listed_ids for row in previous)
    retained = []
    for row in previous:
        if row["id"] in collecting_ids:
            continue
        if row["id"] in listed_ids:
            # A source order change may move a league beyond the collection cap.
            retained.append({key: value for key, value in row.items() if key != "missing_since"})
        elif not plausible:
            retained.append(row)  # A complete turnover is not evidence that the old leagues disappeared.
        else:
            missing_since = quote_age.parse(row.get("missing_since")) or now
            if (now - missing_since).total_seconds() < grace_seconds:
                retained.append({**row, "missing_since": missing_since.isoformat()})
    return retained
