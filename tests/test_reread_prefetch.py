"""Rereads prefetched by a worker (truediv/reread_prefetch.py): only fill caches."""
import threading
from concurrent.futures import ThreadPoolExecutor

from truediv import reread_prefetch, split_pieces
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.footprint import SKIP_MARGIN, Piece
from truediv.segmenter import Footprint

COLUMN = Footprint(3, 1, 1, 2)  # column 3, rows 1 and 2


def _coin(row, col, conf):
    return DetectedItem(row, col, "wisdom", "Scroll of Wisdom", 1, conf, 1.0, 1.0, 0.0)


def test_candidate_cells_are_only_those_the_reread_would_read():
    assert reread_prefetch.candidate_cells(Piece(COLUMN, (), -1.0)) == [(1, 3), (2, 3)]
    assert reread_prefetch.candidate_cells(Piece(COLUMN, ("Some Flask",), 0.99)) == []  # unique: do not reread
    assert reread_prefetch.candidate_cells(Piece(Footprint(0, 0, 2, 2), (), -1.0)) == []  # 2x2: excluded
    for piece in (Piece(COLUMN, (), -1.0), Piece(Footprint(0, 0, 3, 1), (), -1.0)):
        assert reread_prefetch.candidate_cells(piece) == split_pieces.merged_cells([piece])


def test_common_cells_predict_pieces_the_cnn_already_dismissed():
    dismissed, open_, block = Footprint(0, 0, 1, 3), Footprint(5, 0, 1, 2), Footprint(8, 0, 2, 2)
    ranked = {dismissed: [7], open_: [9], block: []}
    margins = {dismissed: SKIP_MARGIN - 0.1, open_: SKIP_MARGIN + 0.1}
    asked = []

    def shortlists(fs):
        asked.append(fs)
        return [ranked[f] for f in fs]

    assert reread_prefetch.common_cells([dismissed, open_, block], shortlists, margins.get) == [(0, 0), (1, 0), (2, 0)]
    assert asked == [[dismissed, open_]]  # only pieces in a line ask for the shortlist
    assert reread_prefetch.common_cells([block], shortlists, margins.get) == [] and len(asked) == 1
    assert reread_prefetch.common_cells([Footprint(0, 0, 1, 2)], lambda fs: [[]], margins.get) == [(0, 0), (1, 0)]


def test_warm_does_the_reread_reads_in_the_same_order():
    calls = []

    def read_coins(cells):
        calls.append(("moedas", sorted(cells)))
        return SnapshotResult([_coin(1, 3, 0.96), _coin(2, 3, split_pieces.COIN_MIN - 0.01)])

    def twins(items):
        calls.append(("gêmeos", [(i.row, i.col) for i in items]))
        return {}

    def read_money(fs):
        calls.append(("monetário", [(f.row, f.col) for f in fs]))
        return [None] * len(fs)

    reread_prefetch.warm([(1, 3), (2, 3)], read_coins, read_money, twins)
    # catalog-accepted cell skips MoneyReader; low-confidence cell goes to it
    assert calls == [("moedas", [(1, 3), (2, 3)]), ("gêmeos", [(1, 3), (2, 3)]), ("monetário", [(2, 3)])]
    calls.clear()
    reread_prefetch.warm([], read_coins, read_money, twins)
    assert calls == []


def test_settle_drops_queued_work_and_waits_for_running_work():
    pool = ThreadPoolExecutor(max_workers=1)
    started, release, done = threading.Event(), threading.Event(), []

    def running():
        started.set()
        release.wait(5)
        done.append("running")

    def failing():
        raise RuntimeError("erro no adiantamento")

    first = pool.submit(running)
    started.wait(5)
    queued = pool.submit(done.append, "queued")
    threading.Timer(0.05, release.set).start()
    reread_prefetch.settle([first, queued])
    assert done == ["running"] and queued.cancelled()  # queued task was removed; the running one finished first
    reread_prefetch.settle([pool.submit(failing)])  # prefetch error does not propagate: reread reads again
    pool.shutdown()
