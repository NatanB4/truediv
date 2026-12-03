"""Confiança do lucro no modo demo: as mesmas peças do motor (QualityMixin) com dados simulados.

Mostra os três casos na tela: um mapa antigo sem base (com leituras para escolher), um mapa
com item não lido (recorte de um ícone do catálogo) e a faixa larga do Chaos (preço "~").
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
_UNKNOWN_AT = (2, 7)  # célula do item "não lido" na grade simulada
# Único não identificado do demo (contorno 2x3 na grade e sugestões do leitor, que podem estar erradas).
DEMO_UNIDENTIFIED = UnidentifiedUnique(1, 4, 2, 3, ("Astramentis", "Headhunter", "Bramblejack"), 0.77)
DEMO_SESSION = 0  # as leituras do demo têm sessão (a base de um mapa só vem de leitura da mesma sessão)


class DemoQuality(QualityMixin, UniquesMixin):
    def __init__(self, store, catalog, payloads, tracker: RunTracker, emit) -> None:
        self.store, self.catalog, self.payloads, self.tracker = store, catalog, payloads, tracker
        self.quality = QualityStore(store.db)
        self.picks = UniquePicks(self.quality)  # únicos não identificados (o nome escolhido na dashboard)
        self.recent_unknowns = RecentUnknowns()
        self.crops = store.path.parent / "cells"  # na pasta desta execução (demo_folder.py)
        self.crops.mkdir(exist_ok=True)
        self.session_id = DEMO_SESSION
        self.label_upload_on = False
        self.emit = emit
        self.changed = False  # o laço do demo publica o estado de novo
        self.prices = SimpleNamespace(version=0)
        self.community = SimpleNamespace(mode="ninja", pricing=SimpleNamespace(reprice=lambda inventory: inventory))
        self.stats = SimpleNamespace(invalidate=lambda: None)
        self._frame_icon = self._unknown_icon()
        tracker.levels.cells = self.quality.counts  # como no motor (engine_sessions.py): o nível conta as células a conferir

    def log(self, message: str, *, show: bool = True) -> None:
        pass

    def publish(self, *, force: bool = False) -> None:
        self.changed = True

    def _save_run(self, run: Run) -> None:
        """O demo não grava o mapa em andamento (as sessões simuladas são fatias do histórico gravado):
        só fecha a transação da ligação da leitura e das células não reconhecidas."""
        self.store.db.commit()

    def _unknown_icon(self) -> np.ndarray | None:
        """Ícone de um item que o demo nunca põe no loot: faz o papel de célula não reconhecida."""
        for item in self.catalog.items():
            if item.category in {"Runes", "Omens", "Essences"} and item.icon_path.exists():
                icon = read_image(item.icon_path, cv2.IMREAD_UNCHANGED)
                if icon is not None:
                    return icon
        return None

    def frame(self, unknown: bool) -> tuple[np.ndarray, SnapshotResult]:
        """Grade 1080p simulada; com `unknown`, um ícone sem leitura numa célula."""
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
        """Leitura do inventário como no motor: grava, passa a `ref` ao tracker e confere a volta."""
        frame, result = self.frame(unknown)
        unknown_uniques = inventory.get(UNIDENTIFIED_UNIQUE_KEY)  # o leitor do demo vê a mesma peça na bolsa
        self._last_unidentified = (DEMO_UNIDENTIFIED,) * (unknown_uniques.quantity if unknown_uniques else 0)
        read_id = self._record_read(frame, result, inventory, source, at)
        loot = self.tracker.snapshot(inventory, at, ref=read_id)
        # Inventário quase cheio no Hideout (4 livres) para a fala do Breu; nas voltas, folga.
        self.tracker.free_cells, self.tracker.free_cells_at = (4 if source == "passiva" else 22), at
        self._after_read(read_id)
        return loot

    def receipt_message(self, command: str, session_id: int, sessions, everything: list[dict], closed: bool = False):
        """Recibo ou CSV de uma sessão do demo (mesmas funções do motor)."""
        rows = sessions.listing(everything)
        meta = next((row for row in rows if row["id"] == session_id), None)
        if meta is None or (closed and not meta["maps"]):
            return None
        runs = sessions.runs(session_id, everything)
        if command == "session_csv":
            return {"type": "session_csv", "session": session_id, "filename": csv_filename(meta), "text": csv_text(runs)}
        others = [{**row, "rate_map": coverage.per_hour(row["profit_divine"], 3600.0 + 600 * row["id"]),
                   "profit_level": coverage.profit_level(
                       (run.get("confidence") or {}).get("level") for run in sessions.runs(row["id"], everything)
                   )} for row in rows
                  if row["id"] != session_id and row["maps"] and row["started_at"] < meta["started_at"]]
        # A sessão simulada só tem o começo e o fim: a janela dela é rateada pelos mapas (regra do motor).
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
        """Os campos do `history` como no motor (truediv/period_totals.py). O mapa em andamento do demo não é
        gravado (as sessões são fatias do histórico): ele entra aqui, à parte dos totais, se a sessão é a ativa."""
        totals = history_totals(self._figures(runs), [run.get("confidence") for run in runs], pause_hideout)
        current, live = tracker.current if session in (active, "all") else None, None
        if current is not None:
            live = self._with_quality(self.payloads.run(current, tracker.map_seconds_now(now), True, tracker.waiting))
            runs = [live, *runs]
        shown = open_map(self._figures([live])[0], key_of(live), live["confidence"]) if live else None
        return {"runs": runs, "totals": {**totals, "open": shown, "active": active, "known": len(tracker.runs)},
                "older": {"maps": 0, "loot": [], "leagues": []}}

    def seed_old_map(self, run: Run, before: Inventory, after: Inventory) -> None:
        """Mapa antigo sem base, com uma leitura de antes dele para escolher."""
        self.quality.add_read(run.started_at - timedelta(minutes=8), "passiva", self.session_id, before)
        back = self.quality.add_read(run.ended_at or run.started_at + timedelta(minutes=5), "volta", self.session_id, after)
        self.quality.link_return(back, ReturnRead(run, 1, None, False, {}, run.started_at))
