"""Experimental offline stash reads using the inventory's catalog and matchers."""

from dataclasses import dataclass, field, replace
from functools import partial
from time import perf_counter
from typing import Callable

import cv2
import numpy as np

from .cell_tint import TintDivider
from .contracts import DetectedItem, GridRect, SnapshotResult
from .footprint import NAME_MIN, RIVAL_GAP, UNIQUE_MIN, Piece, identify
from .grid_shapes import Edge
from .money_reader import Art, MoneyHit, cell_region
from .segmenter import ART_BONUS, PRUNE, Footprint, _cells, _inner, _other, merge_candidates, solve
from .stack_counter import STRONG_COUNTER, contrast_counter, counter_crops
from .stacking import stacks
from .stash_identity import StashIdentity
from .stash_layout import TAB_SIZES, StashLayoutError, locate_stash
from .unique_money import PREFIX, money_key
from .unique_reader import UniqueReader
from .vision import ImageInput, InventoryReader, _STRONG_CORRELATION, _grid_edges, _load_bgr_image

_REFERENCE_CELL = 52.5


@dataclass
class StashSnapshot(SnapshotResult):
    source: str = field(default="stash", init=False)
    footprints: list[Footprint] = field(default_factory=list)
    rect: GridRect | None = None


class StashUniqueReader(UniqueReader):
    """Use only the installed, local recognition assets."""

    def _watch_catalog(self) -> None:
        """Freeze the set of classes to the installed head."""

    def close(self) -> None:
        self.prototypes.join()
        self.warmed.join()
        self._pool.shutdown(wait=True, cancel_futures=True)


def _positive(value: float | None) -> float | None:
    return value if value is not None and value > 0 else None


def _with_positive_quotes(item: DetectedItem) -> DetectedItem:
    return replace(item, value_divine_unit=_positive(item.value_divine_unit),
                   value_divine_total=_positive(item.value_divine_total),
                   value_exalted_total=_positive(item.value_exalted_total))


def _pending(row: int, col: int, score: float = 0.0) -> DetectedItem:
    return DetectedItem(row, col, None, None, None, max(0.0, score), None, None, None)


def _open_outlines(pieces: list[Footprint], logits: dict[Edge, float]) -> set[Footprint]:
    """Find outlines that cut through likely shared art or span a likely divider."""
    owners = {rc: f for f in pieces for rc in _cells(f)}
    unresolved = {f for f in pieces if any(logits.get(edge, 0.0) < PRUNE for edge in _inner(f))}
    for edge, score in logits.items():
        if score < 0:
            continue
        first, second = owners.get(edge[1:]), owners.get(_other(edge))
        if first is not None and second is not None and first != second:
            unresolved.update((first, second))
    return unresolved


class StashReader:
    """Read a full screenshot or a grid crop. Each instance is for one tab type."""

    def __init__(self, coins: InventoryReader, uniques: StashUniqueReader | None = None, *,
                 tab: str = "normal") -> None:
        if tab not in TAB_SIZES:
            raise StashLayoutError(f"Unknown stash tab: {tab}")
        self.tab = tab
        size = TAB_SIZES[tab]
        self.shape = size, size
        if uniques is not None and uniques.grid_shape != self.shape:
            raise ValueError(f"The unique reader must use shape={self.shape} for a {tab} tab.")
        self.coins = coins
        self.uniques = uniques
        self.divider = uniques.divider if uniques is not None else TintDivider.load()
        self._identity = StashIdentity(coins, uniques.money if uniques is not None else None)

    def read(self, image: ImageInput, *, rect: GridRect | None = None) -> StashSnapshot:
        """Accept an explicit grid rectangle when the caller already has one."""
        started = perf_counter()
        frame = _load_bgr_image(image)
        rect = locate_stash(frame, tab=self.tab) if rect is None else rect
        if (rect.rows, rect.cols) != self.shape or min(rect.height, rect.width) < 8 * self.shape[0]:
            raise StashLayoutError(f"Invalid grid rectangle for a {self.tab} tab.")
        raw = _load_bgr_image(frame, rect)
        native = replace(rect, left=0, top=0)
        xs = _grid_edges(0, rect.width, rect.cols)
        ys = _grid_edges(0, rect.height, rect.rows)
        small_quad = self.tab == "quad" and min(rect.width, rect.height) < rect.cols * round(_REFERENCE_CELL)
        span = round(_REFERENCE_CELL * rect.cols)
        interpolation = cv2.INTER_AREA if max(raw.shape[:2]) >= span else cv2.INTER_LINEAR
        reference = cv2.resize(raw, (span, span), interpolation=interpolation)
        busy, logits = self.divider.predict(reference, self.shape)
        coins = self.coins.read(raw, native)
        originals = {(i.row, i.col): i for i in coins.items}
        for rc in originals:
            busy[rc] = True
        found = solve(busy, logits)
        if self.uniques is not None:
            candidates = merge_candidates(logits, found, shape=self.shape)
            if candidates:
                scores = self.uniques.art.scores(reference, candidates)
                bonus = {f: ART_BONUS for f, score in zip(candidates, scores, strict=True) if score >= UNIQUE_MIN}
                if bonus:
                    found = solve(busy, logits, bonus)

        open_outlines = _open_outlines(found, logits)
        singles = {(f.row, f.col) for f in found if f.width * f.height == 1 and f not in open_outlines}
        accepted = {rc: item for rc, item in originals.items() if rc in singles and item.art_read}
        remaining = [f for f in found if f not in open_outlines and (f.row, f.col) not in accepted]

        def cell_at(row: int, col: int) -> np.ndarray:
            return raw[ys[row]:ys[row + 1], xs[col]:xs[col + 1]]

        def quantity(row: int, col: int, name: str) -> int | None:
            # Below the inventory reference scale, a missing or clipped counter can read as one.
            return None if small_quad else self._corroborated_quantity(cell_at(row, col), name)

        def verify_name(row: int, col: int, name: str) -> bool:
            return self._small_quad_name(cell_at(row, col), name)

        name_check = verify_name if small_quad else None
        items = self._confirm_coins(reference, list(accepted.values()), quantity, name_check)
        items.extend(_pending(f.row, f.col) for f in open_outlines)
        if self.uniques is None:
            items.extend(_pending(f.row, f.col) for f in remaining)
        elif remaining:
            pieces = identify(reference, remaining, self.uniques.art)
            items.extend(self._classified(piece, unique, hit, quantity, name_check)
                         for piece, unique, hit in self.uniques._decide(reference, pieces))
        items = [self._verify_identity(item, cell_at(item.row, item.col), reference) for item in items]
        occupied = sum(f.width * f.height for f in found)
        return StashSnapshot(
            items=sorted(items, key=lambda i: (i.row, i.col)),
            footprints=found,
            rect=rect,
            occupied_cells=occupied,
            empty_cells=rect.rows * rect.cols - occupied,
            unrecognized_cells=sum(i.item_id is None for i in items),
            total_divine=sum(i.value_divine_total or 0.0 for i in items),
            total_exalted=sum(i.value_exalted_total or 0.0 for i in items),
            elapsed_ms=(perf_counter() - started) * 1000,
        )

    def _verify_identity(self, item: DetectedItem, cell: np.ndarray, reference: np.ndarray) -> DetectedItem:
        if item.name is None or not (item.item_id or item.pending_item_id):
            return item

        def region() -> np.ndarray:
            return cell_region(reference, item.row, item.col, self.shape)

        if self._identity.confirms(item.name, cell, region):
            return item
        return replace(_pending(item.row, item.col, item.confidence), suggested_name=item.name)

    def _corroborated_quantity(self, cell: np.ndarray, name: str) -> int | None:
        first = self.coins.read_quantity(cell, exalted=name == "Exalted Orb")
        if first is None or first <= 1:
            # The inventory fallback also returns one when a stack's counter is too faint to read.
            return None
        # The first read may come from the full-cell cache. Read isolated ink directly
        # with the strict glyph check, on different pixels and outside that cache.
        read = partial(self.coins._read_stack, retry=True, min_score=self.coins.config.quantity_min_score,
                       scored=True, counter_check="verified")
        evidence, conflicting_ink = contrast_counter(cell, first, read)
        if conflicting_ink is not None:
            return None
        if evidence is None or evidence.score < STRONG_COUNTER:
            _, evidence = counter_crops(cell, read)
        if evidence is not None and evidence.confirmed and evidence.score >= STRONG_COUNTER and evidence.count == first:
            return first
        return None

    def _confirm_catalog_only(self, item: DetectedItem, quantity: Callable[[int, int, str], int | None]) -> DetectedItem:
        key = item.item_id or item.pending_item_id
        catalog_item = self.coins.catalog.get(key)
        if catalog_item is not None:
            art = Art(catalog_item.name, True, catalog_item.category, catalog_item.icon_path, key)
            if not stacks(art):
                footprint = Footprint(item.col, item.row, 1, 1)
                return self._priced(footprint, key, item.name, 1, item.confidence, catalog_item.value_divine)
        if item.quantity is not None and quantity(item.row, item.col, item.name) == item.quantity:
            return _with_positive_quotes(item)
        return replace(_pending(item.row, item.col, item.confidence), name=item.name, pending_item_id=key)

    def _small_quad_name(self, cell: np.ndarray, name: str) -> bool:
        """Require a clear native art match and defer identities that depend on tiny tier marks."""
        variants = self.uniques.money.variants
        if variants is not None and name in variants.family:
            return False  # The normal readers can both fall back to the same base tier.
        native, score, ranked = self.coins._match_ranked(cell, linear=True)
        return (native is not None and native.name == name and native.id not in self.coins._tier_family
                and score >= _STRONG_CORRELATION
                and all(self.coins._tmpl_items[i].name == name for i in ranked[1:]))

    def _confirm_coins(self, reference: np.ndarray, items: list[DetectedItem],
                       quantity: Callable[[int, int, str], int | None],
                       verify_name: Callable[[int, int, str], bool] | None = None) -> list[DetectedItem]:
        reader = self.uniques
        if reader is None or reader.money is None:
            if verify_name is not None:
                return [replace(_pending(item.row, item.col, item.confidence), suggested_name=item.name)
                        for item in items]
            return [self._confirm_catalog_only(item, quantity) for item in items]

        footprints = [Footprint(item.col, item.row, 1, 1) for item in items]
        hits = reader._money_many(reference, footprints)
        confirmed = []
        for item, hit in zip(items, hits, strict=True):
            pending = _pending(item.row, item.col, item.confidence)
            if (not self._agrees(reference, item, hit)
                    or verify_name is not None and not verify_name(item.row, item.col, item.name)):
                confirmed.append(replace(pending, suggested_name=item.name))
                continue
            stackable = stacks(hit.art)
            if stackable and (item.quantity is None or quantity(item.row, item.col, item.name) != item.quantity):
                confirmed.append(replace(pending, name=item.name, pending_item_id=item.item_id or item.pending_item_id))
                continue
            if verify_name is not None and not stackable:
                key = item.item_id or item.pending_item_id
                catalog_item = self.coins.catalog.get(key)
                found = Footprint(item.col, item.row, 1, 1)
                confirmed.append(self._priced(found, key, item.name, 1, item.confidence,
                                              catalog_item.value_divine if catalog_item else None))
                continue
            confirmed.append(_with_positive_quotes(item))
        return confirmed

    def _agrees(self, reference: np.ndarray, item: DetectedItem, hit: MoneyHit | None) -> bool:
        reader = self.uniques
        if (hit is None or hit.identity_pending or hit.level_pending or item.name != hit.art.name
                or not reader.money.is_money_hit(hit)):
            return False
        region = cell_region(reference, item.row, item.col, self.shape)
        return not any(check is not None and check.confirm(region, item.name) is not None
                       for check in (reader.twins, reader.liquids))

    def _classified(self, piece: Piece, unique: bool, hit: MoneyHit | None,
                    quantity: Callable[[int, int, str], int | None],
                    verify_name: Callable[[int, int, str], bool] | None = None) -> DetectedItem:
        reader = self.uniques
        f = piece.footprint
        if unique:
            if len(piece.names) != 1 or piece.score < NAME_MIN or piece.score - piece.rival < RIVAL_GAP:
                return replace(_pending(f.row, f.col, piece.score), suggested_name=piece.name)
            return self._priced(f, PREFIX + piece.name, piece.name, 1, piece.score, reader.prices.value(piece))
        if hit is not None and hit.identity_pending:
            return replace(_pending(f.row, f.col, hit.score), suggested_name=hit.art.name)
        if reader.money is not None and reader.money.is_money_hit(hit):
            if hit.score < NAME_MIN or (verify_name is not None and not verify_name(f.row, f.col, hit.art.name)):
                return replace(_pending(f.row, f.col, hit.score), suggested_name=hit.art.name)
            key = money_key(hit.art)
            if hit.level_pending:
                return replace(_pending(f.row, f.col, hit.score), name=hit.art.name)
            count = quantity(f.row, f.col, hit.art.name) if stacks(hit.art) else 1
            if count is None:
                return replace(_pending(f.row, f.col, hit.score), name=hit.art.name, pending_item_id=key)
            value = reader.currency_value(key) if hit.art.item_id else None
            quote = reader.money_prices.quote(hit.art) if value is None else value
            return self._priced(f, key, hit.art.name, count, hit.score, quote)
        return _pending(f.row, f.col, piece.score)

    def _priced(self, f: Footprint, key: str, name: str, quantity: int, score: float,
                quote: float | None) -> DetectedItem:
        unit = _positive(quote)
        total = None if unit is None else quantity * unit
        rate = self.coins.catalog.snapshot().exalted_per_divine
        exalted = None if total is None or rate <= 0 else total * rate
        return DetectedItem(f.row, f.col, key, name, quantity, score, unit, total, exalted)
