"""The part of `Engine` that reads a grid: currency and unique readers, reading status, and the cells
excluded from the unrecognized-items notice. Separate from engine_capture.py (capture and passive reading)."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from queue import Empty, SimpleQueue
import time
import traceback

import numpy as np

from truediv.capture_status import ITEM_ART_RELOAD
from truediv.messages import message_text
from truediv.base_catalog import BaseCatalog
from truediv.contracts import GridRect, SnapshotResult
from truediv.engine_catalog import CATALOG_OFF
from truediv.engine_loop import SyncProgress
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import Art, MoneyReader, money_arts
from truediv.passive_state import _Passive
from truediv.read_quality import Assessment, Quality, assess
from truediv.runs import Inventory, Location
from truediv.segmenter import COLS, ROWS
from truediv.unique_catalog import UniqueCatalog
from truediv.unique_reader import MoneyArtSet, UniqueReader
from truediv.vision import _grid_edges

UNIQUE_READER_OFF = message_text("engine.capture.unique_reader_off")
UNIQUE_READ_FAILED = "leitor de únicos falhou"
GRID_READ_FAILED = "leitura da grade falhou"
CELL_READ_FAILED = "células com erro de leitura"
CLOSE_SECONDS = 5.0  # Wait for each unique reader thread on shutdown.
ALL_CELLS = frozenset((r, c) for r in range(ROWS) for c in range(COLS))


def error_stack(error: BaseException) -> str:
    return "".join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip()


class ReadingMixin:
    """Uses `reader`, `unique_reader`, `catalog`, `extra_arts`, `gems`, `payloads`, and `log` from `Engine`."""

    unique_reader: UniqueReader | None = None
    unique_reader_error: str | None = None  # Error type that disabled the unique reader (None: enabled or no model).
    _read_trouble: tuple[str, ...] = ()  # Reasons the last reading is partial (errors rather than unread items).
    _item_art_reload = False  # Wait for a fresh complete Hideout reading under the new art.

    def _make_money_reader(self, uniques: UniqueCatalog, cache: Path, official: list[Art] | None = None) -> MoneyReader:
        extras = (self.extra_arts.arts() if self.extra_arts else []) + (self.gems.arts() if self.gems else [])
        return MoneyReader(money_arts(self.catalog.items(), BaseCatalog(cache), uniques, extras, official=official))

    def _sync_money_art(self, official: OfficialMoneyCatalog, cache: Path):
        """Download and prepare art off the engine thread for the next safe interval between entries."""
        prepared = official.arts()
        bases = BaseCatalog(cache)

        def sync() -> int | SyncProgress:
            nonlocal prepared
            base_added, base_pending = bases.fetch_assassin_coin_icons()
            try:
                added = base_added + official.sync()
            finally:
                arts = official.arts()
                reader = self.unique_reader
                if reader is not None and (base_added or arts != prepared):
                    money = self._make_money_reader(reader.catalog, cache, arts)
                    self._money_updates.put(MoneyArtSet.prepare(money))
                    prepared = arts
            pending = base_pending + len(official.rows) - len(arts)
            return SyncProgress(added, pending) if pending else added

        return sync

    def _money_arts_tick(self) -> None:
        """Swap while idle or in the Hideout after the open entry's return was read."""
        tracker = self.tracker
        if (tracker.pending or tracker.waiting or tracker.location in {Location.MAP, Location.LOADING}
                or (tracker.current is not None and tracker.location is not Location.HIDEOUT)):
            return
        try:
            while True:
                self._pending_money_art = self._money_updates.get_nowait()
        except Empty:
            pass
        reader = self.unique_reader
        if self._pending_money_art is not None and reader is not None and reader.replace_money(self._pending_money_art):
            self._pending_money_art = None
            # An item missing from the old baseline could otherwise look like a drop under the new catalog.
            self._passive = _Passive(quiet_until=self._passive.quiet_until)
            self._uncertain_thumbs = ()
            self._item_art_reload = True
            tracker.discard_consumption_reference()
            tracker.discard_closed_entry_base()
            self._base_dirty(ITEM_ART_RELOAD, shown=ITEM_ART_RELOAD)

    def _init_money_art(self) -> None:
        self._money_updates: SimpleQueue[MoneyArtSet] = SimpleQueue()
        self._pending_money_art: MoneyArtSet | None = None

    def _unique_reader(self, uniques: UniqueCatalog | None, models: Path | None, prices: dict | None, cache: Path):
        if uniques is None or models is None:
            return None
        try:
            # Extra valuables (tablets, waystones): only cells the currency reader did not recognize.
            money = self._make_money_reader(uniques, cache)

            def currency_value(key: str) -> float | None:
                item = self.catalog.get(key)
                return item.value_divine if item else None

            def extra_names() -> dict[str, str]:
                return {i.id: i.name for i in list(self.extra_arts.items.values())} if self.extra_arts else {}

            reader = UniqueReader(models, uniques, cache, money, currency_value, extra_names)
            reader.price_moment = getattr(self.catalog, "moment", None)
            reader.currency_tie = getattr(self.catalog, "tie_price", None)
        except Exception as error:  # noqa: BLE001 - Model load can fail with InvalidProtobuf, BadZipFile, EOFError, ValueError, and others.
            # Missing, truncated, or zeroed file (interrupted copy, disk, antivirus, F2 from the 28/11 audit):
            # disable only the unique reader (and the currency reader bundled with it), log the type and traceback, and
            # notify the player when the engine starts. All error types follow the same path. A zeroed .npz gives ValueError and
            # truncated JSON gives JSONDecodeError. These used to disable the reader silently.
            self.unique_reader_error = type(error).__name__
            self.log(f"Reconhecimento de únicos desligado: {type(error).__name__}.\n{error_stack(error)}", show=False)
            return None
        if prices:
            reader.update_prices(prices)
        self.payloads.describe = reader.describe
        self.payloads.label_items = reader.label_items
        return reader

    def _close_reader(self) -> None:
        """Stops the unique reader threads. Otherwise, they and the models remain until the process exits."""
        reader = self.unique_reader
        if reader is not None:
            reader.stop.set()
            reader._pool.shutdown(wait=True, cancel_futures=True)
            for thread in (reader.warmed, reader.prototypes):
                thread.join(CLOSE_SECONDS)

    def _warn_reader_off(self) -> None:
        """Player notice (engine `log` channel) that a corrupt model disabled the unique reader.
        Called when the engine loop starts after startup messages so the notice is not overwritten."""
        if self.unique_reader_error:
            self.log(UNIQUE_READER_OFF)

    def _extra_price(self, key: str) -> tuple[str, float] | None:
        """Cached quote for a tablet or waystone from the extended catalog: (name, div) or None. Expired: 0."""
        found = self.unique_reader.label_item(key) if self.unique_reader else None
        return (found[0], self.book.official(key, found[1])) if found else None

    def _read_grid(self, frame: np.ndarray) -> tuple[SnapshotResult, Inventory, float]:
        """Currency, uniques, and extra valuables from a grid, plus elapsed time in ms. If the unique reader is absent
        or fails, the currency reader reads the entire grid.

        Never raises on a reading error. An unexpected cell error becomes an unread cell (vision), and an error
        in the unique reader or whole grid is logged with its type and traceback. The reading becomes
        partial (`_assess`). Without uniques, a complete currency-only reading would become the baseline, and on return
        uniques and extra valuables would become loot (R7 from the reader review, 28/11)."""
        started = time.perf_counter()
        height, width = frame.shape[:2]
        rect = GridRect(0, 0, width, height)
        trouble: list[str] = []
        if self.unique_reader:
            try:
                xs, ys = _grid_edges(0, width, rect.cols), _grid_edges(0, height, rect.rows)

                def quantity(row: int, col: int) -> int | None:  # Stack count at the original capture resolution.
                    return self.reader.read_quantity(frame[ys[row]:ys[row + 1], xs[col]:xs[col + 1]])

                result, extras = self.unique_reader.scan(
                    frame, lambda cells: self.reader.read_positions(frame, rect, cells), quantity)
                self._last_recognized_cells = self.unique_reader.last_recognized_cells
                self._last_others = self.unique_reader.last_other_pieces
                self._last_values = self.unique_reader.last_value_pieces
                self._last_value_items = self.unique_reader.last_value_items
                self._last_unidentified = self.unique_reader.last_unidentified  # contracts.UnidentifiedUnique
                self._read_trouble = self._cell_trouble()
                return result, extras, (time.perf_counter() - started) * 1000
            except Exception as error:  # noqa: BLE001 - Keep the engine running if the unique reader fails.
                # Log type and traceback in every case. A ValueError or RuntimeError can be a code bug
                # (B2 was an unpacking ValueError), and the type alone does not say where it occurred.
                self._log_unexpected("Leitura de únicos falhou", error)
                trouble.append(UNIQUE_READ_FAILED)
        elif self.unique_reader_error:
            trouble.append(UNIQUE_READ_FAILED)
        self._last_recognized_cells, self._last_others, self._last_values = frozenset(), None, ()
        self._last_value_items = ()
        self._last_unidentified = ()
        try:
            result = self.reader.read(frame, rect)
        except Exception as error:  # noqa: BLE001 - A grid-level error yields an empty, partial reading.
            self._log_unexpected("Leitura da grade falhou", error)
            trouble.append(GRID_READ_FAILED)
            result = SnapshotResult()
        self._read_trouble = tuple(trouble) + self._cell_trouble()
        return result, {}, (time.perf_counter() - started) * 1000

    def _cell_trouble(self) -> tuple[str, ...]:
        """Logs cell errors from the last reading (vision.cell_errors) to truediv.log and returns the reason for
        a partial reading if there were any."""
        errors = getattr(self.reader, "cell_errors", None)
        found = False
        while errors:
            found = True
            self._log_once(errors.popleft())
        return (CELL_READ_FAILED,) if found else ()

    def _log_unexpected(self, what: str, error: Exception) -> None:
        self._log_once(f"{what}: {type(error).__name__}.\n{error_stack(error)}")

    def _log_once(self, text: str) -> None:
        """Error with traceback in truediv.log. A repeated identical traceback (passive reading retries every few seconds) becomes a
        short line."""
        seen = self.__dict__.setdefault("_logged_stacks", set())
        digest = sha256(text.encode("utf-8", "replace")).hexdigest()
        if digest in seen:
            self.log(f"{text.splitlines()[0]} (mesma pilha de antes)", show=False)
            return
        seen.add(digest)
        self.log(text, show=False)

    def _forget_readings(self) -> None:
        """Clears what the readers cache by pixel from earlier captures. On a league switch or first
        selection, the chosen member of an identical-art family was based on prices from the other economy, or no prices
        at all, and the same cell would return that member again."""
        for reader, name in ((self.reader, "_cell_cache"), (self.unique_reader, "_money_cache")):
            cache = getattr(reader, name, None)
            if cache is not None:
                cache.clear()

    def _assess(self, frame: np.ndarray, result: SnapshotResult) -> Assessment:
        """Reading status. Uncertain pieces already present in the previous reading do not make the current one partial. A reading
        with an error (`_read_trouble`) is partial with the whole grid unreadable. Reading under the mouse
        (engine_covered) cannot complete it with pieces from the previous reading."""
        quality = assess(frame, result, getattr(self, "_last_others", None), getattr(self, "_uncertain_thumbs", ()),
                         getattr(self, "_last_values", ()))
        self._uncertain_thumbs = quality.thumbs
        trouble = getattr(self, "_read_trouble", ())
        if getattr(self, "catalog_problem", None) is not None:
            trouble = (*trouble, CATALOG_OFF)  # Without icons, a full inventory is read as empty, so none of the reading counts.
        if trouble:
            reason = " e ".join(([quality.reason] if quality.reason else []) + list(trouble))
            quality = replace(quality, quality=Quality.PARTIAL, reason=reason, unreadable=ALL_CELLS)
        return quality

    def _skip_cells(self) -> frozenset[tuple[int, int]]:
        """Cells excluded from the unrecognized-items notice: valuable items and common equipment."""
        gear = {(r, c) for f, common in (getattr(self, "_last_others", None) or ()) if common
                for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
        return frozenset(getattr(self, "_last_recognized_cells", frozenset())) | gear
