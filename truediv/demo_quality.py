"""Profit confidence in demo mode: the same engine components (QualityMixin) with simulated data.

Displays all three cases: an older map with no baseline (and readings to choose from), a map with an
unread item (a crop of a catalog icon), and a wide Chaos range ("~" price).
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

import cv2
import numpy as np

from truediv import coverage
from truediv.confidence import Level
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, DetectedItem, SnapshotResult, UnidentifiedUnique
from truediv.engine_quality import QualityMixin
from truediv.engine_uniques import UniquesMixin
from truediv.image_file import read_image
from truediv.layout import grid_rect_for
from truediv.period_totals import history_totals, key_of, open_map
from truediv.quality_store import QualityStore
from truediv.runs import Inventory, ReturnRead, Run, RunTracker
from truediv.session_receipt import csv_filename, csv_text, receipt
from truediv.unique_picks import UniquePicks
from truediv.unknown_cells import RecentUnknowns

_GRID = grid_rect_for(1920, 1080)
_UNKNOWN_AT = (2, 7)  # Cell of the "unread" item in the simulated grid.
# Demo's unidentified unique (2x3 outline on the grid and reader suggestions that may be wrong).
DEMO_UNIDENTIFIED = UnidentifiedUnique(1, 4, 2, 3, ("Astramentis", "Headhunter", "Bramblejack"), 0.77)
DEMO_SESSION = 0  # Demo readings have a session (a map's baseline only comes from a reading in the same session).


class DemoQuality(QualityMixin, UniquesMixin):
    def __init__(self, store, catalog, payloads, tracker: RunTracker, emit) -> None:
        self.store, self.catalog, self.payloads, self.tracker = store, catalog, payloads, tracker
        self.quality = QualityStore(store.db)
        self.picks = UniquePicks(self.quality)  # Unidentified uniques (the name is chosen in the dashboard).
        self.recent_unknowns = RecentUnknowns()
        self.crops = store.path.parent / "cells"  # In this execution's folder (demo_folder.py).
        self.crops.mkdir(exist_ok=True)
        self.session_id = DEMO_SESSION
        self.label_upload_on = False
        self.emit = emit
        self.changed = False  # The demo loop publishes the state again.
        self.prices = SimpleNamespace(version=0)
        self.community = SimpleNamespace(mode="ninja", pricing=SimpleNamespace(reprice=lambda inventory: inventory))
        self.stats = SimpleNamespace(invalidate=lambda: None)
        self._frame_icon = self._unknown_icon()
        tracker.levels.cells = self.quality.counts  # As in the engine (engine_sessions.py), the level counts cells to review.

    def log(self, message: str, *, show: bool = True) -> None:
        pass

    def publish(self, *, force: bool = False) -> None:
        self.changed = True

    def _save_run(self, run: Run) -> None:
        """Demo does not save the current map (simulated sessions are slices of saved history).
        It only commits the transaction linking the reading and the unrecognized cells."""
        self.store.db.commit()

    def _unknown_icon(self) -> np.ndarray | None:
        """Icon for an item demo never puts in the loot. Stands in for an unrecognized cell."""
        for item in self.catalog.items():
            if item.category in {"Runes", "Omens", "Essences"} and item.icon_path.exists():
                icon = read_image(item.icon_path, cv2.IMREAD_UNCHANGED)
                if icon is not None:
                    return icon
        return None

    def frame(self, unknown: bool) -> tuple[np.ndarray, SnapshotResult]:
        """Simulated 1080p grid. With `unknown`, a cell contains an unread icon."""
        frame = np.full((_GRID.height, _GRID.width, 3), 22, np.uint8)
        items = []
        if unknown and self._frame_icon is not None:
            row, col = _UNKNOWN_AT
            h, w = _GRID.height // 5, _GRID.width // 12
            icon = cv2.resize(self._frame_icon, (w, h), interpolation=cv2.INTER_AREA)
            if icon.shape[2] == 4:
                alpha = icon[:, :, 3:4] / 255.0
                icon = (icon[:, :, :3] * alpha + 40 * (1 - alpha)).astype(np.uint8)
            frame[row * h:(row + 1) * h, col * w:(col + 1) * w] = icon
            items.append(DetectedItem(row, col, None, None, 3, 0.31, 0.0, 0.0, 0.0))
        return frame, SnapshotResult(items=items)

    def read(self, inventory: Inventory, at: datetime, source: str = "passiva", unknown: bool = False):
        """Inventory reading as in the engine: saves it, passes `ref` to the tracker, and checks the return."""
        frame, result = self.frame(unknown)
        unknown_uniques = inventory.get(UNIDENTIFIED_UNIQUE_KEY)  # The demo reader sees the same piece in the inventory.
        self._last_unidentified = (DEMO_UNIDENTIFIED,) * (unknown_uniques.quantity if unknown_uniques else 0)
        read_id = self._record_read(frame, result, inventory, source, at)
        loot = self.tracker.snapshot(inventory, at, ref=read_id)
        # Inventory almost full in the Hideout (4 empty cells) for Breu's voice line. More space on returns.
        self.tracker.free_cells, self.tracker.free_cells_at = (4 if source == "passiva" else 22), at
        self._after_read(read_id)
        return loot

    def receipt_message(self, command: str, session_id: int, sessions, everything: list[dict], closed: bool = False, *, language=None):
        """Receipt or CSV for a demo session (same engine functions)."""
        rows = sessions.listing(everything)
        meta = next((row for row in rows if row["id"] == session_id), None)
        if meta is None or (closed and not meta["maps"]):
            return None
        runs = sessions.runs(session_id, everything)
        if command == "session_csv":
            return {"type": "session_csv", "session": session_id, "filename": csv_filename(meta),
                    "text": csv_text(runs, language=language)}
        others = [{**row, "rate_map": coverage.per_hour(row["profit_divine"], 3600.0 + 600 * row["id"]),
                   "profit_level": coverage.profit_level(
                       (run.get("confidence") or {}).get("level") for run in sessions.runs(row["id"], everything)
                   )} for row in rows
                  if row["id"] != session_id and row["maps"] and row["started_at"] < meta["started_at"]]
        # A simulated session only has a start and end, so its window is divided among maps (engine rule).
        end = datetime.fromisoformat(meta["ended_at"]) if meta["ended_at"] else datetime.now().astimezone()
        span = max(0.0, (end - datetime.fromisoformat(meta["started_at"])).total_seconds())
        in_maps = sum(run["seconds"] for run in runs) or 1.0
        message = receipt(meta, runs, others, coverage.totals(self._figures(runs, span / in_maps)))
        return {**message, "closed": True} if closed else message

    @staticmethod
    def _figures(runs: list[dict], stretch: float = 1.0) -> list[coverage.Figures]:
        return [coverage.Figures(coverage.RunState(run["state"]), run["loot_divine"], run["cost_divine"], run["seconds"],
                                 max(run["seconds"], stretch * run["seconds"]), deaths=run["deaths"],
                                 level=Level((run.get("confidence") or {}).get("level", Level.FIRM))) for run in runs]

    def history_page(self, runs: list[dict], session: object, active: int, tracker: RunTracker, now: datetime,
                     pause_hideout: bool = False) -> dict:
        """The `history` fields as in the engine (truediv/period_totals.py). Demo does not save the current map
        (sessions are slices of history). If the session is active, it goes here, outside the totals."""
        totals = history_totals(self._figures(runs), [run.get("confidence") for run in runs], pause_hideout)
        current, live = tracker.current if session in (active, "all") else None, None
        if current is not None:
            live = self._with_quality(self.payloads.run(current, tracker.map_seconds_now(now), True, tracker.waiting))
            runs = [live, *runs]
        shown = open_map(self._figures([live])[0], key_of(live), live["confidence"]) if live else None
        return {"runs": runs, "totals": {**totals, "open": shown, "active": active, "known": len(tracker.runs)},
                "older": {"maps": 0, "loot": [], "leagues": []}}

    def seed_old_map(self, run: Run, before: Inventory, after: Inventory) -> None:
        """Older map with no baseline and a reading from before it to choose."""
        self.quality.add_read(run.started_at - timedelta(minutes=8), "passiva", self.session_id, before)
        back = self.quality.add_read(run.ended_at or run.started_at + timedelta(minutes=5), "volta", self.session_id, after)
        self.quality.link_return(back, ReturnRead(run, 1, None, False, {}, run.started_at))
