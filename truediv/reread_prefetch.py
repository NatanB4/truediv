"""Prefetches cell-by-cell rereads (split_pieces) in a worker in parallel with NCC.

`split_pieces.reread` runs at the end of the engine pipeline on the main thread, reading cells of linear
NOT_UNIQUE pieces (1x2, 1x3) in the currency reader, then passing rejected cells to MoneyReader (~22 ms per
native capture). This module performs the same readings early in a pool worker while the main thread
identifies pieces. Linear pieces the CNN already rejects as common (margin below SKIP_MARGIN, so NCC
does not run and the piece becomes NOT_UNIQUE) go in immediately after shortlisting. The rest go in once NCC decides
them (the `on_piece` hook in identify). These only fill the pixel caches reread already checks (currency reader,
twins, liquids, and MoneyReader), so rereading gives the exact same result. When it runs, the readings
come from the cache. If the second segmentation step rebuilds pieces, unused readings only cost worker time.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import Future

from .footprint import SKIP_MARGIN, Piece
from .segmenter import Footprint
from .split_pieces import confident_coin, footprint_cells, in_line, is_candidate


def common_cells(footprints: list[Footprint], shortlists: Callable, margin: Callable) -> list[tuple[int, int]]:
    """Cells of linear pieces the CNN already rejects (no candidate of the right size or margin below
    SKIP_MARGIN). identify returns NOT_UNIQUE without NCC. `shortlists(footprints)` and `margin(f)` come from
    UniqueArt. This only predicts what to prefetch. A wrong prediction costs time without changing results."""
    line = [f for f in footprints if in_line(f)]
    if not line:
        return []
    return [rc for f, r in zip(line, shortlists(line)) if not r or margin(f) < SKIP_MARGIN
            for rc in footprint_cells(f)]


def candidate_cells(piece: Piece) -> list[tuple[int, int]]:
    """(row, column) for cells of the piece if reread will read it again (linear NOT_UNIQUE of 2 or 3 cells). Otherwise []."""
    return footprint_cells(piece.footprint) if is_candidate(piece) else []


def warm(cells: list[tuple[int, int]], read_coins: Callable, read_money: Callable,
         twins: Callable | None = None) -> None:
    """Reread results in those cells, in the same order (currency catalog, twins, and liquids, then
    MoneyReader for those the catalog rejected), only to populate the caches."""
    if not cells:
        return
    coins = read_coins(cells)
    confirmed = twins(coins.items) if twins is not None else {}
    read = {(i.row, i.col) for i in coins.items if confident_coin(i)}
    todo = [rc for rc in cells if rc not in read and rc not in confirmed]
    if todo:
        read_money([Footprint(c, r, 1, 1) for r, c in todo])


def settle(jobs: Iterable[Future]) -> None:
    """Before reread, cancel queued prefetch work that has not started (reread does the work itself). Wait for started
    work to finish to avoid reading twice. A prefetch error changes nothing because reread tries again."""
    running = [job for job in jobs if not job.cancel()]  # First cancel all queued work that has not started.
    for job in running:
        job.exception()
