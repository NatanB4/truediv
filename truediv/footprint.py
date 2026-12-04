"""Experiment: determine which grid crops are uniques, their identity, and their value.

1. Shortlist and pixel evidence (NCC aligned to each candidate's icon): `unique_art.UniqueArt`,
   re-exported here with its constants.
2. Decide by the best candidate's absolute NCC: >= UNIQUE_MIN is unique,
   >= UNIQUE_MIN − AMBIGUOUS_BAND is ambiguous, and lower scores are non-unique. Common items score
   much lower because the shortlist contains only unique-item art, and unique art is exclusive.
3. Candidate names: art with NCC within SAME_ART_GAP of the best (unique tablets differ
   only in the center design). Use the lowest price among them.
4. Reliable name (Piece.named): a unique stays unique but has no name or price ("unidentified
   unique") when its art match is weak (NCC < NAME_MIN) and art with a DIFFERENT name is closer than
   RIVAL_GAP. The shared portion matched (the stone on unique tablets), rather than the design.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

import cv2
import numpy as np

from .quote_age import AgedPrices
from .segmenter import COLS, ROWS, DividerModel, Footprint
from .unique_art import (  # noqa: F401  (re-exports from unique_art.py, which owns shortlisting and NCC)
    CASCADE_MARGIN, CASCADE_MIN_CELLS, ENSEMBLE_CASCADE, ENSEMBLE_CASCADE_MIN, FEATURE_CACHE_SIZE, FILL_RADIUS,
    FUSED_CACHE_SIZE, OPEN_BELOW, RECALL_BLOCKED, SCORED_CACHE_SIZE, SKIP_MARGIN, TOOLTIP_COVER, TOOLTIP_MARGIN, TOP,
    WIDE, UniqueArt)
from .unique_match import Calibration

__all__ = ["Footprint", "Piece", "UniqueArt", "UniquePrices", "Verdict", "draw", "identify", "segment"]

UNIQUE_MIN = Calibration.load().unique_min  # Absolute NCC, calibrated against ground truth (unique_calibration.json).
AMBIGUOUS_BAND = 0.05  # With the currency veto, 0.05 shows fewer ambiguous results without losing uniques.
SAME_ART_GAP = 0.02
# Unreliable name requires both conditions. Measured on the 599 pieces with a unique verdict from the development
# sets and the 439 parity inventories (2026-11-27). The 6 appearances of the unique tablet whose art is outside the
# catalog (spiral with three red dots, one confirmed unique by the user in native inv11) have NCC
# 0.747–0.774 and a rival within 0.000–0.032, and were returned as Wraeclast Besieged, Cruel Hegemony, or The Grand Project.
# Correct uniques with close rivals have strong art: Cruel Hegemony 0.842 (rival 0.049 away) and Guiding Palm of the Heart
# 0.898 ("Guiding Palm" rival 0.033 away). The rival rule alone, without NCC, rejected both (r3 attempt).
NAME_MIN = 0.80  # Strong art: same value as hypotheses.STRONG_MIN.
RIVAL_GAP = 0.05
SUGGESTIONS = 4  # Suggested names for the unidentified unique.


class Verdict(Enum):
    UNIQUE = "único"
    AMBIGUOUS = "ambíguo"
    NOT_UNIQUE = "não é único"


@dataclass(frozen=True)
class Piece:
    footprint: Footprint
    names: tuple[str, ...]  # Candidate unique names (near-tied art), closest first.
    score: float  # Aligned NCC of the best unique art (−1 if no candidate).
    rival: float = -1.0  # NCC of the best unique art with another name (−1 if none).
    suggestions: tuple[str, ...] = ()  # Names of evaluated art, closest first (for unidentified uniques).

    @property
    def named(self) -> bool:
        """The best art's name is reliable (see NAME_MIN and RIVAL_GAP). Only meaningful with a unique verdict."""
        return self.score >= NAME_MIN or self.score - self.rival >= RIVAL_GAP

    @property
    def verdict(self) -> Verdict:
        if not self.names or self.score < UNIQUE_MIN - AMBIGUOUS_BAND:
            return Verdict.NOT_UNIQUE
        return Verdict.UNIQUE if self.score >= UNIQUE_MIN else Verdict.AMBIGUOUS

    @property
    def name(self) -> str:
        return self.names[0] if self.names else ""


def identify(grid: np.ndarray, found: list[Footprint], art: UniqueArt, on_piece=None) -> list[Piece]:
    """`on_piece(piece)`: called as soon as each piece is decided (the reader launches the second
    evidence check for unique candidates in parallel with NCC for subsequent pieces)."""
    art.shortlists(grid, found)  # One CNN call for all pieces.
    pieces = []
    for f in found:
        scored = art.best(grid, f)
        if not scored:
            pieces.append(Piece(f, (), -1.0))
            continue
        top = scored[0][0]
        near = [k for v, k in scored if v >= top - SAME_ART_GAP]
        names = tuple(dict.fromkeys(n for k in near for n in art.head.names[k]))
        best_names = set(art.head.names[scored[0][1]])
        rival = max((v for v, k in scored[1:] if not best_names & set(art.head.names[k])), default=-1.0)
        suggestions = tuple(dict.fromkeys(n for _, k in scored for n in art.head.names[k]))[:SUGGESTIONS]
        pieces.append(Piece(f, names, top, rival, suggestions))
        if on_piece is not None:
            on_piece(pieces[-1])
    return pieces


def segment(grid: np.ndarray, art: UniqueArt, divider: DividerModel | None = None,
            skip: frozenset = frozenset()) -> list[Piece]:
    """Segmentation (using art to fix split items) and identification. 1x1 cells in
    `skip` (already recognized by the currency reader) skip the unique test."""
    divider = divider or DividerModel.load()

    def tested(found: list[Footprint]) -> list[Footprint]:
        return [f for f in found if not (f.width * f.height == 1 and (f.row, f.col) in skip)]

    found = divider.segment(grid, art=lambda cands, pieces: art.scores(grid, cands, also=tested(pieces)),
                            art_min=UNIQUE_MIN)
    return identify(grid, tested(found), art)


class UniquePrices:
    """Feed quote for each unique name (lowest price across bases and variants with
    the same name, excluding corrupted items and stale quotes, `quote_age`)."""

    def __init__(self, payload: dict, unique_names: dict[str, str], now: datetime | None = None,
                 moment: Callable[[], datetime | None] | None = None) -> None:
        self._prices = AgedPrices(now, moment)
        for row in payload.get("quotes", {}).values():
            name = unique_names.get(row.get("item_id", ""))
            if name and not row.get("corrupted"):
                self._prices.add(name, row.get("value_divine"), row.get("fetched_at"))

    @property
    def by_name(self) -> dict[str, float]:
        """Currently valid quotes."""
        return self._prices.all_valid()

    def value(self, piece: Piece) -> float | None:
        """Lowest quote among a confirmed unique's candidates. None if there is no quote or the cheapest candidate's quote
        has expired (a more expensive candidate's price does not stand in for it)."""
        if piece.verdict is not Verdict.UNIQUE or not piece.named:
            return None  # Without a reliable name there is no quote. An unidentified unique has no value.
        quotes = {n: self._prices.valid(n) for n in piece.names}
        best = min((v for v in quotes.values() if v is not None), default=None)
        expired = (self._prices.last(n) for n, v in quotes.items() if v is None)
        return None if best is None or any(v is not None and v < best for v in expired) else best


def draw(grid: np.ndarray, pieces: list[Piece]) -> np.ndarray:
    """Review image: magenta = unique, orange = ambiguous, green = other large
    item, yellow = 1x1. Each item is numbered in `pieces` order."""
    colors = {Verdict.UNIQUE: (255, 0, 255), Verdict.AMBIGUOUS: (0, 140, 255)}
    out = grid.copy()
    h, w = grid.shape[:2]
    cw, ch = w / COLS, h / ROWS
    for n, p in enumerate(pieces, 1):
        f = p.footprint
        color = colors.get(p.verdict, (60, 255, 60) if f.width * f.height > 1 else (0, 220, 255))
        p0 = (round(f.col * cw) + 1, round(f.row * ch) + 1)
        p1 = (round((f.col + f.width) * cw) - 1, round((f.row + f.height) * ch) - 1)
        cv2.rectangle(out, p0, p1, color, 2)
        scale = max(0.4, ch / 80)
        org = (p0[0] + 4, p0[1] + round(22 * scale / 0.6))
        cv2.putText(out, str(n), org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 4)  # Black outline stays legible over any art.
        cv2.putText(out, str(n), org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2)
    return out
