"""Marker for a carried-over piece. The reading with the tooltip covering it (truediv/covered_read.py) carries the value
from the previous reading forward, and the reader returns only a plain `float`. The marker identifies the piece. An equal value read now has no marker."""


class Official(float):
    """Official value. `own` means it came from the item's own quote instead of a candidate with the same art."""

    def __new__(cls, value: float, own: bool = False) -> "Official":
        found = super().__new__(cls, value)
        found.own = own
        return found


class Used(float):
    """Unit value for a previously valued stack, with the official value it came from and the league (`era`) in which it applied."""

    def __new__(cls, value: float, official: float = 0.0, era: object = None) -> "Used":
        found = super().__new__(cls, value)
        found.official, found.era = official, era
        return found
