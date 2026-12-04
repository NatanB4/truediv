"""Longer read extending the best read with the same leading glyphs (truediv/stack_choice.py)."""
import numpy as np

from truediv.stack_choice import MAX_EXTENSION_DROP, extend_reading
from truediv.stack_glyphs import Glyph


def _g(x: int, w: int = 6) -> Glyph:
    pixels = np.full((10, w), 200, np.uint8)
    return Glyph(x, 5, pixels, pixels > 0)


def test_longer_reading_with_the_same_leading_glyph_wins_within_the_drop():
    # Exalted Orb "20": "2" alone is nearly perfect (0.999); "20" with the same leading 2 scores 0.984
    two = [_g(6, 5)]
    twenty = [_g(6, 5), _g(13, 8)]
    readings = [(2, 0.999, two), (20, 0.984, twenty)]
    assert extend_reading(2, 0.999, two, readings) == (20, 0.984, twenty)


def test_extension_needs_the_same_leading_glyph_and_a_small_drop():
    two = [_g(6, 5)]
    elsewhere = [_g(12, 5), _g(19, 8)]  # starts elsewhere
    weak = [_g(6, 5), _g(13, 8)]
    readings = [(2, 0.95, two), (20, 0.94, elsewhere), (21, 0.95 - MAX_EXTENSION_DROP - 0.01, weak)]
    assert extend_reading(2, 0.95, two, readings) == (2, 0.95, two)
