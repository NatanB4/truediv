"""Classify internal Client.txt area IDs using rules bundled with the engine."""

from enum import StrEnum
import json
from pathlib import Path
import re


class AreaKind(StrEnum):
    MAP = "map"
    HIDEOUT = "hideout"
    TOWN = "town"
    CAMPAIGN = "campaign"
    SUBAREA = "subarea"
    OTHER = "other"
    UNKNOWN = "unknown"


def _load_rules():
    rules = json.loads(Path(__file__).with_name("area_rules.json").read_text(encoding="utf-8"))
    if rules["version"] != 1:
        raise ValueError("Unsupported area rules version")
    areas = {area: AreaKind(kind) for area, kind in rules["areas"].items()}
    configured = rules.get("prefixes")
    if not isinstance(configured, dict):
        raise ValueError("Area rules require map, hideout and subarea prefixes")
    prefixes = {}
    for kind in (AreaKind.MAP, AreaKind.HIDEOUT, AreaKind.SUBAREA):
        values = configured.get(kind.value)
        if not isinstance(values, list) or not values or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError(f"Area rules require nonempty {kind.value} prefixes")
        prefixes[kind] = tuple(values)
    return areas, prefixes, re.compile(rules["campaign_pattern"]), re.compile(rules["town_pattern"])


_AREAS, _PREFIXES, _CAMPAIGN, _TOWN = _load_rules()


def is_town(area: str) -> bool:
    """Town (e.g. G1_town, P1_Town, Delirium_Act1Town) can have a stash or vendor."""
    return _AREAS.get(area) is AreaKind.TOWN or _TOWN.fullmatch(area) is not None


def classify_area(area: str) -> AreaKind:
    exact = _AREAS.get(area)
    if exact is not None:
        return exact
    for kind in (AreaKind.MAP, AreaKind.HIDEOUT):
        if area.startswith(_PREFIXES[kind]):
            return kind
    if is_town(area):
        return AreaKind.TOWN
    # Subareas must be known detours from a map. A similar name alone cannot prove that the entry continued.
    if area.startswith(_PREFIXES[AreaKind.SUBAREA]):
        return AreaKind.SUBAREA
    if _CAMPAIGN.match(area):
        return AreaKind.CAMPAIGN
    return AreaKind.UNKNOWN
