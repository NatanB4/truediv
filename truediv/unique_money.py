"""Currency items in UniqueReader: MoneyReader readings cached by pixel, gem veto, out-of-catalog twins,
and inventory entries (uniques and currency items) with their respective keys and categories.

Split out from unique_reader.py, which keeps segmentation, the CNN, NCC, and execution order, without changing
the calculations. The same methods now live in a mixin inherited by UniqueReader.
"""
from dataclasses import replace
from typing import Callable

import numpy as np

from .contracts import DetectedItem, UNIDENTIFIED_UNIQUE_KEY, UNIDENTIFIED_UNIQUE_NAME, SnapshotResult, UnidentifiedUnique
from .footprint import Piece, Verdict
from .money_art_checks import requires_identity_review
from .money_reader import GEM_VETO, MONEY_EQUIPMENT_LEAD, MONEY_MIN, Art, MoneyHit, cell_region
from .pixel_cache import pixel_key
from .runs import Inventory, Stack
from .segmenter import COLS, ROWS, Footprint
from .stacking import stacks

PREFIX = "unique:"
CATEGORY = "Uniques"
# Currency items outside the app's currency catalog: tablets (feed price, lowest across
# rarities), waystones (no public price, displayed with value 0), and other 1x1 items from
# RePoE (poe.ninja quote by name, when available).
MONEY_PREFIXES = {"Tablet": ("tablet:", "Tablets"), "Waystone": ("waystone:", "Waystones")}
OTHER_MONEY = ("money:", "OtherMoney")
MONEY_CACHE_SIZE = 2048  # Currency readings and gem vetoes cached across captures.
_MISSING = object()  # A currency reading can be None (catalog has no currency items).


def common_gear(piece: Piece, hit: MoneyHit | None) -> bool:
    """Piece with no valuable item that is common equipment (non-unique, valueless), distinct from a missed valuable item.

    An ambiguous unique is never common. Currency, fragments, runes, and waystones are 1x1.
    A larger non-unique piece is equipment. A 1x1 piece is common if non-currency art
    (ring base, amulet, jewel, or gem) explains the crop with a clear lead over the best currency art."""
    if piece.verdict is Verdict.AMBIGUOUS:
        return False
    if piece.footprint.width * piece.footprint.height > 1:
        return True
    if hit is None:
        return False
    return hit.gem >= GEM_VETO or (hit.other >= MONEY_MIN and hit.other >= hit.score + MONEY_EQUIPMENT_LEAD)


def money_key(art: Art) -> str:
    if art.item_id:
        return art.item_id
    prefix = MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[0]
    return prefix + art.name


class MoneyCells:
    """UniqueReader mixin: uses self.money, self.twins, self._money_cache, self._money_arts, self.prices,
    self.money_prices, self.currency_value, and self.catalog."""

    twins = None  # OutsideTwins (money_twins). None without MoneyReader.
    liquids = None  # LiquidColor (liquid_color)
    last_recognized_cells: frozenset[tuple[int, int]] = frozenset()
    # Pieces not identified as valuable in the last reading: (outline, common equipment?).
    # Common equipment (non-unique, valueless) does not count as "unrecognized". Other pieces may be
    # missed valuables and make the reading partial.
    last_other_pieces: tuple[tuple[Footprint, bool], ...] = ()
    last_value_pieces: tuple[Footprint, ...] = ()  # Outlines of pieces identified as valuable.
    last_value_items: tuple[tuple[Footprint, str, int], ...] = ()  # (outline, key, quantity).
    last_unidentified: tuple[UnidentifiedUnique, ...] = ()  # Uniques without reliable names from the last reading.
    last_pending_items: tuple[DetectedItem, ...] = ()  # Artwork read, with level or quantity sent to review.
    currency_tie = None
    grid_shape = (ROWS, COLS)

    def _coin_checks(self, grid: np.ndarray, result: SnapshotResult):
        """Gem veto and currency catalog readings replaced by MoneyReader."""
        return self._gem_vetoes(grid, result), self._replaced_reads(grid, result.items)

    def _money_value(self, name: str) -> float | None:
        """Frozen quote for VariantResolver tie-breaking, from the currency catalog or feed."""
        art = self.money.by_name.get(name) if self.money is not None else None
        if art is None:
            return None
        lookup = self.currency_tie or self.currency_value
        value = lookup(art.item_id) if art.item_id else None
        return self.money_prices.tie(art) if value is None else value

    def _replaced_reads(self, grid: np.ndarray, items) -> dict:
        """Catalog refinements from twin artwork or liquid color, keyed by cell."""
        out = self.twins.confirm_many(grid, items, self._money_cache) if self.twins is not None else {}
        if self.liquids is not None:
            rest = [i for i in items if (i.row, i.col) not in out]
            out.update(self.liquids.confirm_many(grid, rest, self._money_cache))
        if out:
            for item in items:
                rc = item.row, item.col
                hit = out.get(rc)
                if hit is not None and not hit.identity_pending and requires_identity_review(item.name, hit.art.name):
                    out[rc] = replace(hit, identity_pending=True)
        return out

    def _gem_vetoes(self, grid: np.ndarray, result: SnapshotResult) -> set[tuple[int, int]]:
        """Cells read by the currency catalog for which a gem is a clearly better match."""
        read = [i for i in result.items if i.art_read]
        regions = [cell_region(grid, i.row, i.col) for i in read]
        keys = [pixel_key(region, "gema", i.name) for region, i in zip(regions, read)]
        beats = [self._money_cache.get(key) for key in keys]
        missing = [k for k, value in enumerate(beats) if value is None]
        if missing:  # Batched, with the same results as one cell at a time.
            for k, value in zip(missing, self.money.gem_beats_many([regions[k] for k in missing],
                                                                   [read[k].name for k in missing])):
                beats[k] = value
                self._money_cache.put(keys[k], value)
        return {(i.row, i.col) for i, value in zip(read, beats) if value}

    def _money_many(self, grid: np.ndarray, cells: list[Footprint]) -> list[MoneyHit | None]:
        """Currency readings by cell, reusing readings for previously seen pixels."""
        regions = [cell_region(grid, f.row, f.col, self.grid_shape) for f in cells]
        keys = [pixel_key(region, "monetário") for region in regions]
        hits = [self._money_cache.get(key, _MISSING) for key in keys]
        missing = [i for i, hit in enumerate(hits) if hit is _MISSING]
        if missing:
            for i, hit in zip(missing, self.money.read_many([regions[i] for i in missing])):
                hits[i] = hit
                self._money_cache.put(keys[i], hit)
        return hits

    def _read_money(self, grid: np.ndarray, cells: list[Footprint], read_quantity=None) -> tuple[dict, dict]:
        """Currency readings by cell and stack counts for currency cells (at original resolution)."""
        hits = dict(zip(cells, self._money_many(grid, cells)))
        quantities = {}
        if read_quantity is not None:
            quantities = {(f.row, f.col): read_quantity(f.row, f.col) for f, hit in hits.items()
                          if self.money.is_money_hit(hit) and stacks(hit.art)}
        return hits, quantities

    def _protect_rejected_reads(self, grid: np.ndarray, hits: dict[Footprint, MoneyHit | None],
                                rejected: dict[tuple[int, int], str | None]) -> None:
        """A different identity from the fallback needs more evidence than a new art match."""
        for (row, col), name in rejected.items():
            footprint = Footprint(col, row, 1, 1)
            hit = hits.get(footprint)
            if hit is not None and hit.art.name != name and self.money.is_money_hit(hit):
                twin = self.twins.confirm(cell_region(grid, row, col), name) if self.twins and name else None
                hits[footprint] = twin if self.money.is_money_hit(twin) else replace(hit, identity_pending=True)

    def _inventory(self, decided: list[tuple[Piece, bool, MoneyHit | None]],
                   read_quantity: Callable[[int, int], int | None] | None = None, *,
                   rejected: dict[tuple[int, int], str | None] | None = None) -> Inventory:
        found: Inventory = {}
        recognized: set[tuple[int, int]] = set()
        others: list[tuple[Footprint, bool]] = []
        values: list[Footprint] = []
        items: list[tuple[Footprint, str, int]] = []
        unidentified: list[UnidentifiedUnique] = []
        pending: list[DetectedItem] = []
        for piece, unique, hit in decided:
            f = piece.footprint
            if hit is not None and hit.identity_pending:
                pending.append(DetectedItem(f.row, f.col, None, None, None, hit.score, None, None, None,
                                            suggested_name=hit.art.name))
                others.append((f, False))
            elif unique:
                if rejected and any(f.row <= r < f.row + f.height and f.col <= c < f.col + f.width
                                    and name != piece.name for (r, c), name in rejected.items()):
                    pending.append(DetectedItem(f.row, f.col, None, None, None, piece.score, None, None, None,
                                                suggested_name=piece.name))
                    others.append((f, False))
                    continue
                if piece.named:
                    key, value = PREFIX + piece.name, self.prices.value(piece) or 0.0
                else:  # Unique without a reliable name. Shown without value so the player can name it (contracts.py).
                    key, value = UNIDENTIFIED_UNIQUE_KEY, 0.0
                    unidentified.append(UnidentifiedUnique(f.row, f.col, f.width, f.height,
                                                           piece.suggestions or piece.names, round(piece.score, 3)))
                _add(found, key, value)
                items.append((f, key, 1))
                recognized.update((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))
                values.append(f)
            elif self.money is not None and self.money.is_money_hit(hit):
                # Non-stackable item: the number in the corner does not multiply value.
                quantity = read_quantity(f.row, f.col) if read_quantity and stacks(hit.art) else 1
                key = money_key(hit.art)
                if hit.level_pending or quantity is None:
                    identified = None if hit.level_pending else key
                    pending.append(DetectedItem(
                        f.row, f.col, identified, hit.art.name, quantity, hit.score, None, None, None,
                        pending_item_id=identified,
                    ))
                    continue
                self._money_arts[key] = hit.art
                value = self.currency_value(key) if hit.art.item_id else None
                _add(found, key, self.money_prices.value(hit.art) if value is None else value, quantity)
                items.append((f, key, quantity))
                recognized.update((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))
                values.append(f)
            else:
                others.append((f, common_gear(piece, hit)))
        self.last_recognized_cells = frozenset(recognized)
        self.last_other_pieces = tuple(others)
        self.last_value_pieces = tuple(values)
        self.last_value_items = tuple(items)
        self.last_unidentified = tuple(unidentified)
        self.last_pending_items = tuple(pending)
        return found

    def label_items(self) -> list[tuple[str, str, str, str | None, float | None, bool]]:
        """Items known only to this reader (uniques and currency items absent from the currency catalog), so
        review can label a misread item: (key, name, category, icon URI or None, value in div or
        None when unquoted, stackable?)."""
        rows: dict[str, tuple[str, str, str, str | None, float | None, bool]] = {}
        unique_prices = self.prices.by_name
        for item in list(self.catalog.items.values()):
            if not item.name.strip():
                continue
            key = PREFIX + item.name
            if key not in rows:
                icon = self.catalog.icon_path(item)
                rows[key] = (key, item.name, CATEGORY, icon.resolve().as_uri() if icon.exists() else None,
                             unique_prices.get(item.name), False)
        for art in self._label_arts():
            key = money_key(art)
            if key not in rows:
                quote = self.money_prices.quote(art) if art.kind == "Waystone" else self.money_prices.value(art) or None
                rows[key] = (key, art.name, MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[1],
                             art.path.resolve().as_uri() if art.path.exists() else None,
                             quote, stacks(art))
        return list(rows.values())

    def label_item(self, key: str) -> tuple[str, float, bool] | None:
        """Name, value (0 if unquoted), and whether stackable for a key from `label_items`. None if this reader does not
        know the key. A labeled valuable gets its name and icon in `describe` as though the reader had recognized it."""
        if key.startswith(PREFIX):
            name = key.removeprefix(PREFIX)
            if name.strip() and any(item.name == name for item in list(self.catalog.items.values())):
                return name, self.prices.by_name.get(name, 0.0), False
            return None
        art = self._arts_by_key().get(key)
        if art is None:
            return None
        self._money_arts[key] = art
        return art.name, self.money_prices.value(art), stacks(art)

    def _arts_by_key(self) -> dict[str, Art]:
        """Key → currency artwork from `_label_arts`, built once (the MoneyReader list does not change)."""
        index = getattr(self, "_label_index", None)
        if index is None:
            index = self._label_index = {}
            for art in self._label_arts():
                index.setdefault(money_key(art), art)
        return index

    def _label_arts(self) -> list[Art]:
        """Currency artwork outside the app's currency catalog. Art in the catalog is labeled through it."""
        arts = self.money.arts if self.money is not None else []
        return [a for a in arts if a.money and a.name.strip() and not (a.item_id and ":" not in a.item_id)]

    def describe(self, key: str) -> tuple[str, str, str | None] | None:
        """Name, category, and icon (URI) for a key from this reader. None for a currency catalog key."""
        if key == UNIDENTIFIED_UNIQUE_KEY:
            return UNIDENTIFIED_UNIQUE_NAME, CATEGORY, None
        if key.startswith(PREFIX):
            name = key.removeprefix(PREFIX)
            item = next((i for i in list(self.catalog.items.values()) if i.name == name), None)
            icon = self.catalog.icon_path(item) if item else None
            return name, CATEGORY, icon.resolve().as_uri() if icon and icon.exists() else None
        # Read during this execution or, after reopening the app, recovered by key (review label, history).
        art = self._money_arts.get(key) or self._arts_by_key().get(key)
        if art is None or (art.item_id and ":" not in art.item_id):
            return None  # App currency catalog item: get name and icon from that catalog.
        category = MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[1]
        return art.name, category, art.path.resolve().as_uri() if art.path.exists() else None


def _merged(a: SnapshotResult, b: SnapshotResult) -> SnapshotResult:
    """Combines two currency reader readings at different positions."""
    return replace(a, items=list(a.items) + list(b.items), empty_cells=a.empty_cells + b.empty_cells,
                   unrecognized_cells=a.unrecognized_cells + b.unrecognized_cells,
                   total_divine=a.total_divine + b.total_divine, total_exalted=a.total_exalted + b.total_exalted)


def _without(result: SnapshotResult, cells: set[tuple[int, int]]) -> SnapshotResult:
    """Currency reader result with readings for specified cells removed so they become unrecognized."""
    items, gone = [], []
    for item in result.items:
        if (item.row, item.col) not in cells or not item.art_read:
            items.append(item)
        elif item.confirmed:
            gone.append(item)
            items.append(replace(item, item_id=None, name=None, value_divine_unit=0.0,
                                 value_divine_total=0.0, value_exalted_total=0.0))
        else:
            items.append(replace(item, item_id=None, name=None, pending_item_id=None))
    return replace(result, items=items, unrecognized_cells=result.unrecognized_cells + len(gone),
                   total_divine=result.total_divine - sum(i.value_divine_total for i in gone),
                   total_exalted=result.total_exalted - sum(i.value_exalted_total for i in gone))


def _add(found: Inventory, key: str, value: float, quantity: int = 1) -> None:
    """Adds an item. Equal items keep the lower price."""
    if key in found:
        found[key] = Stack(found[key].quantity + quantity, min(value, found[key].value_divine_unit))
    else:
        found[key] = Stack(quantity, value)
