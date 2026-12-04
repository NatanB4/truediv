"""Stack reading choice: the longest reading that extends the best one with the same leading glyphs.

A reading's score rewards each extra digit only slightly (0.075). When the 0 touches the art (Exalted Orb "20"),
the reading of just "2" is nearly perfect and beats "20", which has a less clean glyph. If a reading with
more digits starts with the same glyphs in the same positions as the best reading and loses at most MAX_EXTENSION_DROP
in score, keep it because the extra glyph has already passed digit matching.

Threshold basis (measurement sample batches 02/03, Exalted "20" read as 2): "20" readings scored 0.010 to 0.015 below
"2" alone. Cutoff at 0.05. In the parity run of 439 inventories (12 native + 427 web), no correct reading
changed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from truediv.stack_glyphs import Glyph

MAX_EXTENSION_DROP = 0.05
_SAME_EDGE_PX = 2  # Same position: left and right edges within 2 px.


def _same_place(a: Glyph, b: Glyph) -> bool:
    return abs(a.x - b.x) <= _SAME_EDGE_PX and abs(a.right - b.right) <= _SAME_EDGE_PX


def extend_reading(
    quantity: int, score: float, glyphs: list[Glyph], readings: list[tuple[int, float, list[Glyph]]],
) -> tuple[int, float, list[Glyph]]:
    """(quantity, score, glyphs) for the chosen reading: the best one, or its highest-scoring extension."""
    size = len(str(quantity))
    longer = [
        (other, value, other_glyphs)
        for value, other, other_glyphs in readings
        if len(str(value)) > size and other >= score - MAX_EXTENSION_DROP and len(other_glyphs) > size
        and all(_same_place(a, b) for a, b in zip(glyphs[:size], other_glyphs[:size]))
    ]
    if not longer:
        return quantity, score, glyphs
    other, value, other_glyphs = max(longer, key=lambda r: r[0])
    return value, other, other_glyphs
