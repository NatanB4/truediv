"""Break ties between twin catalog icons (truediv/currency_twins.py)."""

import cv2
import numpy as np

from truediv.currency_twins import TwinResolver
from truediv.vision import InventoryReader

BACKGROUND = np.array([29, 1, 1], np.float32)


def _icon(detail: str | None = None, corner: bool = False) -> np.ndarray:
    """64x64 RGBA icon: textured disk. `detail` adds a colored glyph in the center."""
    rng = np.random.default_rng(3)
    rgba = np.zeros((64, 64, 4), np.uint8)
    cv2.circle(rgba, (32, 34), 26, (120, 110, 100, 255), -1)
    noise = rng.integers(0, 60, (64, 64, 3), dtype=np.uint8)
    rgba[:, :, :3] = np.where(rgba[:, :, 3:] > 0, rgba[:, :, :3] + noise, 0)
    if detail == "bar":
        cv2.line(rgba, (20, 30), (44, 46), (40, 120, 255, 255), 4)
    elif detail == "cross":
        cv2.line(rgba, (20, 46), (44, 30), (40, 120, 255, 255), 4)
    if corner:  # only in the stack corner (top left)
        rgba[2:16, 2:24] = (255, 255, 255, 255)
    return rgba


def _cell(rgba: np.ndarray, size: int = 52) -> np.ndarray:
    small = cv2.resize(rgba, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32)
    alpha = small[:, :, 3:] / 255
    bgr = small[:, :, 2::-1] * alpha + BACKGROUND * (1 - alpha)
    return np.clip(bgr, 0, 255).astype(np.uint8)


def test_detail_picks_the_twin_that_matches_the_cell() -> None:
    twins = TwinResolver([_icon("bar"), _icon("cross")], BACKGROUND)
    assert twins.resolve(_cell(_icon("cross")), [0, 1]) == 1
    assert twins.resolve(_cell(_icon("bar")), [0, 1]) == 0
    assert twins.resolve(_cell(_icon("bar")), [1, 0]) == 0


def test_text_corners_are_ignored() -> None:
    # Icons that differ only in the stack corner have the same artwork: the tie-break does not switch.
    twins = TwinResolver([_icon("bar"), _icon("bar", corner=True)], BACKGROUND)
    assert twins.resolve(_cell(_icon("bar", corner=True)), [0, 1]) == 0
    assert twins.resolve(_cell(_icon("bar")), [1, 0]) == 1


class _EmptyCatalog:
    def items(self):
        return []


def test_twins_never_create_a_reading_in_a_rejected_cell() -> None:
    reader = InventoryReader(_EmptyCatalog())

    def rejected(cell, multicell):
        return None, 0.5, 1, [0, 1]  # there were close twins, but the cell was rejected

    def resolve(cell, ranked):
        raise AssertionError("o desempate não pode rodar numa célula rejeitada")

    reader._accept_cell = rejected
    reader._twins.resolve = resolve
    assert reader._read_occupied_cell(np.zeros((52, 52, 3), np.uint8), False) == (None, 0.5, 1)


def _rune(name: str):
    from pathlib import Path

    from truediv.contracts import CatalogItem

    return CatalogItem(name.lower(), name, "Runes", Path(f"{name}.png"), 0.0, 0.0)


def _reader_with(linear_pick: int, similarity: dict[tuple[int, int], float]) -> InventoryReader:
    """Reader with mocked matching: silhouette selects 0 (0.86, no stack), and linear matching selects `linear_pick`."""
    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind"), _rune("Omen")]

    def match(cell, linear=False, dimmed_tier=False):
        if linear:
            return reader._tmpl_items[linear_pick], 0.95, []
        return reader._tmpl_items[0], 0.86, [0, 1, 2]

    reader._match_ranked = match
    reader._read_stack = lambda cell, **kw: (1, False, 0.0) if kw.get("scored") else (1, False)
    reader._icon_details.silhouette_similarity = lambda a, b: similarity.get((a, b), 0.0)
    reader._twins.resolve = lambda cell, ranked: ranked[0]
    return reader


def test_disagreeing_only_between_true_twins_still_accepts_the_cell() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    reader = _reader_with(1, {(0, 1): 0.99, (0, 2): 0.80})
    assert reader._read_occupied_cell(cell, False)[0].name == "Body"


def test_disagreeing_with_a_merely_similar_icon_rejects_the_cell() -> None:
    # Silhouette below 0.95 (essence × omen) is no twin: disagreement still causes rejection.
    cell = np.full((52, 52, 3), 200, np.uint8)
    reader = _reader_with(2, {(0, 1): 0.99, (0, 2): 0.80})
    assert reader._read_occupied_cell(cell, False)[0] is None


def test_twin_ranking_belongs_to_the_cell_even_with_two_threads_reading_at_once() -> None:
    """The currency reader runs on two threads (UniqueReader._read_coins_split). Each cell must use its own list
    of twins. The barrier forces both threads to match before either breaks a tie (the order that swapped
    the lists when they were stored on the reader)."""
    import threading

    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind"), _rune("Soul"), _rune("Omen")]
    ranked_of = {10: [0, 1], 200: [2, 3]}  # dark cell (10): Body x Mind; bright (200): Soul x Omen
    barrier = threading.Barrier(2, timeout=5)

    def match(cell, linear=False, dimmed_tier=False):
        ranked = ranked_of[int(cell[0, 0, 0])]
        reader._twin_ranked = ranked  # what the old reader stored on the instance
        barrier.wait()  # both threads match before either breaks a tie
        return reader._tmpl_items[ranked[0]], 0.97, ranked

    seen = {}

    def resolve(cell, ranked):
        seen[int(cell[0, 0, 0])] = list(ranked)
        return ranked[0]

    reader._match_ranked = match
    reader._match_cell = lambda cell, linear=False, dimmed_tier=False: match(cell, linear, dimmed_tier)[:2]
    reader._read_stack = lambda cell, **kw: (5, True, 0.9) if kw.get("scored") else (5, True)  # stack read: no second match (linear)
    reader._twins.resolve = resolve
    cells = [np.full((52, 52, 3), v, np.uint8) for v in ranked_of]
    out = [None, None]
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, reader._read_occupied_cell(cells[i], False)))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert seen == ranked_of  # each cell broke the tie with its own twins
    assert [o[0].name for o in out] == ["Body", "Soul"]


def _reader_with_weak_one(weak: float, wide: bool, narrowed: float) -> tuple[InventoryReader, list]:
    """Item recognized (0.97, independently of the stack). The normal stack read gives "1" with score `weak`.
    Reading the wide font would give 4 with score `narrowed`. `wide`: is there a wide glyph in the corner?"""
    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind")]
    reader._match_ranked = lambda cell, linear=False, dimmed_tier=False: (reader._tmpl_items[0], 0.97, [0, 1])
    reader._twins.resolve = lambda cell, ranked: ranked[0]
    calls = []

    def read_stack(cell, **kw):
        quantity, score = 1, weak
        if kw.get("narrow"):
            calls.append(kw)
            quantity, score = 4, narrowed
        confirmed = score > kw.get("min_score", 0.0)
        return (quantity, confirmed, score) if kw.get("scored") else (quantity, confirmed)

    reader._read_stack = read_stack
    reader._has_wide_glyph = lambda cell: wide
    return reader, calls


def test_weak_one_on_a_recognised_item_becomes_the_wide_font_number() -> None:
    """Wide font: the wide-font "4" came out as 1 because the stem was read alone (0.586, below the phantom
    digit floor). With the item already decided, a weak "1" triggers a wide-font read."""
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=True, narrowed=0.82)
    item, _, quantity = reader._read_occupied_cell(cell, False)
    assert item.name == "Body" and quantity == 4
    assert len(calls) == 1 and calls[0]["min_score"] == floor  # the narrowed read uses the same floor


def test_weak_one_without_a_wide_glyph_stays_pending_without_retry() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=False, narrowed=0.82)
    assert reader._read_occupied_cell(cell, False)[2] is None and calls == []  # the cheap filter prevents the reread from even running


def test_narrowed_reading_below_the_phantom_floor_stays_pending() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=True, narrowed=floor - 0.01)
    item, _, quantity = reader._read_occupied_cell(cell, False)
    assert item.name == "Body" and quantity is None and len(calls) == 1  # reread, but the score does not clear the floor


def test_confident_one_never_tries_the_wide_font() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor + 0.01, wide=True, narrowed=0.95)
    assert reader._read_occupied_cell(cell, False)[2] == 1 and calls == []  # genuine "1": leave it as is
