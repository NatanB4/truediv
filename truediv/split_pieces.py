"""A column of 1x1 currency cells joined into one outline is reread cell by cell.

The outline solver sometimes joins two or three neighboring 1x1 cells (usually a column:
Scroll of Wisdom + Omen or stacked waystones) into one 1x2/1x3 piece. It is NOT_UNIQUE,
and because it spans more than one cell neither the currency reader nor MoneyReader used to read it. Currency
disappeared (18 of the 27 missed valuables in the measurement sample).

Only linear NOT_UNIQUE pieces of 2 or 3 cells are reread here. Each cell qualifies on its own and only with
a confident reading: currency catalog confidence >= COIN_MIN, or, if it cannot read the cell, MoneyReader
score >= MONEY_MIN and lead >= MONEY_LEAD over the best non-currency art. After splitting the piece,
occupied cells without identification stay for review. Pieces without any accepted cells remain as they were.

Waystones in a column follow the same per-cell rule. If a panel covers the art and leaves the numeral,
the occupied cell goes to review.

Thresholds from multi-cell NOT_UNIQUE pieces in a development sample checked by eye: all 111 catalog readings were real currency
(the lowest confidence was 0.87). All MoneyReader false matches were Splinter of Esh on equipment or an empty
cell, scoring 0.65–0.69. Actual matches scored >= 0.75 with a lead >= 0.245.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from .contracts import DetectedItem, SnapshotResult
from .footprint import Piece, Verdict
from .money_reader import MoneyHit
from .segmenter import Footprint
from .unique_money import common_gear

COIN_MIN = 0.85
MONEY_MIN = 0.75
MONEY_LEAD = 0.20
# Piece covered by text or a tooltip box (same mask the unique reader already uses). The box hides the boundary, so
# the outline joins cells without evidence. A cell showing an occupied-cell background in a corner qualifies
# at MoneyReader's usual score (0.60 instead of MONEY_MIN), with the same lead. Among cells from such pieces
# (measurement samples), all three new readings are correct, with leads of 0.21, 0.26, and 0.38
# (Exalted Orb under "ALT Inspect", Orb of Transmutation under a box, Artificer's Shard). Below
# MONEY_LEAD are 5 false or ambiguous readings (0.06–0.13: tapestry tip, equipment fragments, an orb read
# as another) and 2 likely correct ones (0.17 and 0.19). Requiring background in a corner excludes an empty cell
# under tooltip keys that matched Chaos Shard (0.62, lead 0.21).


def confident_coin(item: DetectedItem) -> bool:
    return item.art_read and item.confidence >= COIN_MIN


def reread(pieces: list[Piece], read_coins: Callable, read_money: Callable, is_money_hit: Callable,
           twins: Callable | None = None, covered: Callable | None = None,
           *, overlay_leftover: Callable | None = None):
    """Rereads candidate pieces: `read_coins(cells)` -> currency reader SnapshotResult.
    `read_money(footprints 1x1)` -> MoneyReader readings. `twins(items)` -> {(row, column): MoneyHit}
    for confirmed out-of-catalog twins (money_twins), applied to catalog readings as in the
    normal path. `covered(footprint)` returns cells in a piece covered by text or a tooltip that
    show an occupied-cell background. They use the normal minimum and MONEY_LEAD. `overlay_leftover` excludes
    cells explained by the tooltip panel from review.
    Same return as split()."""
    cells = merged_cells(pieces)
    if not cells:
        return pieces, SnapshotResult(), {}
    coins = read_coins(cells)
    confirmed = twins(coins.items) if twins is not None else {}
    if confirmed:  # Confirmed out-of-catalog twin: replace the catalog's cell result with the MoneyReader result.
        coins = replace(coins, items=[i for i in coins.items if (i.row, i.col) not in confirmed])
    read = {(i.row, i.col) for i in coins.items if confident_coin(i)}
    todo = [rc for rc in cells if rc not in read and rc not in confirmed]
    hits = dict(zip(todo, read_money([Footprint(c, r, 1, 1) for r, c in todo]))) if todo else {}
    hits.update(confirmed)
    loose = {rc for p in pieces if covered is not None and is_candidate(p) for rc in covered(p.footprint)}
    return split(pieces, coins, hits, is_money_hit, trusted=set(confirmed), loose=loose,
                 overlay_leftover=overlay_leftover)


def merged_cells(pieces: list[Piece]) -> list[tuple[int, int]]:
    """(row, column) of cells from NOT_UNIQUE pieces spanning more than one cell."""
    return [(r, c) for p in pieces if is_candidate(p) for r, c in footprint_cells(p.footprint)]


def split(pieces: list[Piece], coins: SnapshotResult, hits: dict[tuple[int, int], MoneyHit | None],
          is_money_hit: Callable[[MoneyHit | None], bool], trusted: set[tuple[int, int]] = frozenset(),
          loose: set[tuple[int, int]] = frozenset(), *, overlay_leftover: Callable | None = None):
    """Pieces reread cell by cell. `coins`: currency reader runs on merged_cells cells. `hits`: MoneyReader runs
    on cells rejected by the catalog (`trusted`: hits from money_twins). Returns (new pieces, accepted catalog
    readings and cells for review, accepted MoneyReader readings by 1x1 Footprint).
    `loose`: occupied cells of pieces covered by text or a tooltip."""
    occupied = {(i.row, i.col): i for i in coins.items}
    accepted = {rc: i for rc, i in occupied.items() if confident_coin(i)}
    # `trusted`: out-of-catalog twins already confirmed by money_twins (its rule applies, as in the normal path).
    money = {rc: h for rc, h in hits.items() if rc not in accepted and h is not None
             and (h.identity_pending or (is_money_hit(h) and (
                 rc in trusted or (h.score >= MONEY_MIN and h.score - h.other >= MONEY_LEAD)
                 or (rc in loose and h.score - h.other >= MONEY_LEAD))))}
    for rc in money.keys() & occupied.keys():
        original, hit = occupied[rc], money[rc]
        if original.art_read and original.name != hit.art.name and rc not in trusted:
            money[rc] = replace(hit, identity_pending=True)
    out, ready, unread = [], {}, {}
    for p in pieces:
        cells = footprint_cells(p.footprint) if is_candidate(p) else []
        if not any(rc in accepted or rc in money for rc in cells):
            out.append(p)
            continue
        for rc in cells:
            r, c = rc
            piece = Piece(Footprint(c, r, 1, 1), (), -1.0)
            if rc in money:
                out.append(piece)
                ready[piece.footprint] = money[rc]
            elif (rc in occupied and rc not in accepted and not common_gear(piece, hits.get(rc))
                  and (overlay_leftover is None or not overlay_leftover(rc))):
                # Keeps the crop for review without reapplying the usual currency reader threshold.
                unread[rc] = replace(occupied[rc], item_id=None, name=None, value_divine_unit=None,
                                     value_divine_total=None, value_exalted_total=None)
    items = accepted | unread
    priced = [i for i in accepted.values() if i.confirmed]
    kept = replace(coins, items=[items[rc] for rc in sorted(items)], empty_cells=0,
                   unrecognized_cells=len(items) - len(priced),
                   total_divine=sum(i.value_divine_total for i in priced),
                   total_exalted=sum(i.value_exalted_total for i in priced))
    return out, kept, ready


def is_candidate(p: Piece) -> bool:
    """Linear piece of 2 or 3 cells, classified as non-unique."""
    return in_line(p.footprint) and p.verdict is Verdict.NOT_UNIQUE


def in_line(f: Footprint) -> bool:
    """Linear shape of 2 or 3 cells (1x2, 1x3, 2x1, 3x1). In measurement samples, all accepted
    readings came from these shapes. 2x2, 2x3, 2x4, and 1x4 (3,376 of 4,486 reread cells, mostly
    equipment) yielded none and only cost time."""
    return min(f.width, f.height) == 1 and max(f.width, f.height) in (2, 3)


def footprint_cells(f: Footprint) -> list[tuple[int, int]]:
    """(row, column) of a piece's cells, row by row."""
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]
