"""The published league index and grace period for leagues missing from the source."""

from datetime import datetime
from hashlib import sha256
import json
import logging
from pathlib import Path

from . import quote_age
from .price_storage import read_json, write_json

DEFAULT_GRACE_SECONDS = 24 * 3600
MAX_LISTED_IDS = 50
_LOG = logging.getLogger(__name__)


def league_key(league: str) -> str:
    return sha256(league.encode()).hexdigest()


def valid_league(league: object) -> bool:
    return (isinstance(league, str) and 0 < len(league) <= 100
            and league == league.strip() and league.isprintable() and league != "auto")


def read_index(directory: Path, *, require_file: bool = False) -> dict:
    return read_index_health(directory, require_file=require_file)[0]


def read_index_health(directory: Path, *, require_file: bool = False) -> tuple[dict, bool]:
    """Read the index and report whether any part of the file was malformed."""
    try:
        index = json.loads((directory / "leagues.json").read_bytes())
        if not isinstance(index, dict) or not isinstance(index.get("leagues"), list):
            raise ValueError("formato inválido")
    except FileNotFoundError:
        if require_file:
            raise
        return {"leagues": []}, False
    except (ValueError, RecursionError) as error:
        _LOG.warning("Ignorando leagues.json inválido (%s)", type(error).__name__)
        return {"leagues": []}, True
    rows = [row for row in index["leagues"] if isinstance(row, dict) and valid_league(row.get("id"))]
    malformed = len(rows) != len(index["leagues"])
    if malformed:
        _LOG.warning("Ignorando linhas sem id válido em leagues.json")
    return {**index, "leagues": rows}, malformed


def retained_rows(previous: list[dict], listed: list[dict],
                  now: datetime, grace_seconds: int) -> list[dict]:
    """Keep the published rows and their snapshots, recording the first confirmed absence on disk."""
    listed_ids = {row["id"] for row in listed}
    plausible = any(row["id"] in listed_ids for row in previous)
    retained = []
    for row in previous:
        if row["id"] in listed_ids:
            continue
        if not plausible:
            retained.append(row)  # A complete turnover is not evidence that the old leagues disappeared.
        else:
            missing_since = quote_age.parse(row.get("missing_since")) or now
            if (now - missing_since).total_seconds() < grace_seconds:
                retained.append({**row, "missing_since": missing_since.isoformat()})
    return retained


def write_index(directory: Path, leagues: list[dict], waiting: set[str], pending: list[str],
                retained: list[dict], *, listed: list[dict] | None) -> None:
    """Publish requested leagues in source order, followed by any leagues in grace."""
    rows = []
    for league in leagues:
        league_id = league["id"]
        snapshot = read_json(directory / "leagues" / f"{league_key(league_id)}.json", {})
        row = {"id": league_id, "name": league["name"], "fetched_at": snapshot.get("fetched_at"),
               "quotes": len(snapshot.get("quotes") or {})}
        if snapshot.get("status") in {"ok", "partial"}:
            row["status"] = snapshot["status"]
        elif not row["quotes"] and league_id in waiting:
            row.update(status="waiting_for_data", pending_categories=pending)
        rows.append(row)
    index = {"schema_version": 1, "source": "poe.ninja", "leagues": rows + retained}
    if listed is not None:
        # A reorder at the collection cap should not look like a new league to the probe.
        index["listed_ids"] = [row["id"] for row in listed[:MAX_LISTED_IDS]]
    write_json(directory / "leagues.json", index)
