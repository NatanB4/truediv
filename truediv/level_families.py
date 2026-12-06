"""Item families with identical icons whose names differ only in "(Level N)": Thaumaturgic Flux and Uncut gems.

The icon is the same at every level. Correlation tied and picked an arbitrary level, which could change based on
position in the inventory (B1 from the reader review, 28/11/2026. Flux value can vary by up to 144× across levels). Determine the member
from the Roman numeral in the corner (`roman.read_level`):
- Read level present in the family: use that member.
- Read level absent from the family: the currency catalog reader returns none (leave the cell to the currency reader, which has
  levels from the official catalog). In that reader, which already has all levels, use the rule below.
- No reliable reading: Uncut gems stay pending. For other families, use the cheapest member with a quote.
  If no quotes exist, or on a tie, use the lowest level.
"""
import re
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
LEVEL = re.compile(r"\s*\(Level (\d+)\)$")
UNCUT_GEMS = frozenset({"Uncut Skill Gem", "Uncut Support Gem", "Uncut Spirit Gem"})


def is_uncut_gem(name: str) -> bool:
    return LEVEL.sub("", name) in UNCUT_GEMS


def level_of(name: str) -> int | None:
    """N from a name "... (Level N)". None if the name has no level."""
    found = LEVEL.search(name)
    return int(found.group(1)) if found else None


def cheapest(members: dict[int, T], price: Callable[[T], float | None]) -> T:
    """Lowest quoted price first. With no price, use level order only."""
    def order(pair: tuple[int, T]) -> tuple[float, int]:
        value = price(pair[1])
        return (float("inf") if value is None else value, pair[0])

    return min(members.items(), key=order)[1]


def pick(members: dict[int, T], level: int | None, price: Callable[[T], float | None]) -> T | None:
    """Member from the level read by the currency catalog reader: the member for the level, None if the family lacks it, or the
    cheapest member if the Roman numeral could not be read."""
    if level is None:
        return cheapest(members, price)
    return members.get(level)
