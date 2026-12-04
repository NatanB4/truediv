"""Abre, captura e fecha o inventário ao voltar de um mapa para o Hideout.

Ordem de uma tentativa (até MAX_TRIES enquanto o jogo segue no Hideout e em foco; depois
de uma tecla sem grade nenhuma não sai outra, para não escrever no chat aberto):
1. espera o Hideout ficar jogável: jogo em foco, tela clara e parada por PLAYABLE_SECONDS;
2. se a grade já está aberta, não envia tecla; senão confere de novo que está fechada,
   envia a tecla e espera a grade (abertura atrasada da tecla anterior conta como nossa);
3. espera a imagem parar por STABLE_SECONDS e confere a arte no quadro de confirmação.
   Se houver sinal de carregamento, recaptura com a grade aberta e entrega o último quadro ao leitor;
4. fecha só o inventário que o TrueDiv abriu e que ainda está visível.
"""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum
import json
from pathlib import Path
import time
from typing import Callable, Protocol

import cv2
import numpy as np

from truediv.messages import MESSAGES
from truediv.atomic_file import write_atomic
from truediv.capture_art import MAX_BLANK, ArtReport, art_report, blank_ratio, icons_ready
from truediv.capture_tooltip import tooltip_cells
from truediv.contracts import GridRect, SnapshotResult
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.vision import InventoryReader

__all__ = ["MAX_BLANK", "STABLE_DELTA", "Capture", "Outcome", "blank_ratio", "capture_grid", "cell_delta",
           "icons_ready", "same_picture", "save_capture", "signature", "stack_delta"]

READY_POLL_SECONDS = 0.05
# O jogo pode ficar sem foco no loading (alt-tab) e o fade deixa a tela escura. Sem foco depois
# disso, a captura devolve NO_FOCUS e o motor espera o foco voltar sem limite (engine_focus.py).
READY_TIMEOUT = 3.0
# A tecla logo no fim do loading era ignorada ou chegava atrasada: antes dela o Hideout
# precisa estar claro e parado. Animação do Hideout que nunca para não trava a captura.
PLAYABLE_SECONDS = 0.5
PLAYABLE_MAX = 1.5
PLAYABLE_DELTA = 4.0  # diferença média da miniatura entre quadros do Hideout parado
GRID_POLL_SECONDS = 0.025
# Espera da grade depois de cada tecla. Sem grade, a próxima tentativa só espera uma
# abertura atrasada (que conta como do TrueDiv) e não envia outra tecla.
GRID_TIMEOUT = 1.2
STABLE_POLL_SECONDS = 0.04
# Imagem igual por 300 ms no total, com a arte conferida no quadro final.
STABLE_SECONDS = 0.15
CONFIRM_SECONDS = 0.15
ART_RECAPTURE_SECONDS = 0.10
# Três intervalos entre recapturas cobrem a pausa de 300 ms entre etapas de carregamento.
LOADING_QUIET_SECONDS = 3 * ART_RECAPTURE_SECONDS
WEAK_ART_RETRIES = 2
# Nos 2.249 quadros de desenvolvimento, a maior fração sem arte inexplicada foi 1/3.
# O mínimo de três células impede que um ou dois cantos lisos acionem a espera longa.
STRONG_ART_MIN_CELLS = 3
ICONS_TIMEOUT = 2.5
CLOSE_TIMEOUT = 0.5
MAX_TRIES = 3
RETRY_GAP = 0.3
# Maior diferença média por célula (12x5): ruído fica <= 0,3; um ícone novo passa de 30.
STABLE_DELTA = 2.0
_DARK_LEVEL = 8


def _strong_art_signal(report: ArtReport) -> bool:
    missing = len(report.missing)
    return bool(report.stack_missing) or (missing >= STRONG_ART_MIN_CELLS and 2 * missing >= report.busy)


class Outcome(Enum):
    def __new__(cls, code: str):
        member = object.__new__(cls)
        member._value_ = MESSAGES[code].removesuffix(" ({elapsed} ms)")
        member.code = code
        return member

    CAPTURED = 'engine.capture.captured'
    CAPTURED_OPEN = 'engine.capture.captured_open'
    CAPTURED_LEFT_OPEN = 'engine.capture.captured_left_open'
    NO_FOCUS = 'engine.capture.no_focus'
    LEFT_HIDEOUT = 'engine.capture.left_hideout'
    DARK_SCREEN = 'engine.capture.dark_screen'
    KEY_BLOCKED = 'engine.capture.key_blocked'
    NO_KEY = 'engine.capture.no_key'
    GRID_TIMEOUT = 'engine.capture.grid_timeout'
    NO_ICONS = 'engine.capture.no_icons'  # compatibilidade com registros anteriores


REASONS = {
    Outcome.NO_FOCUS: "no_focus", Outcome.LEFT_HIDEOUT: "left_hideout", Outcome.DARK_SCREEN: "dark_screen",
    Outcome.KEY_BLOCKED: "key_blocked", Outcome.GRID_TIMEOUT: "grid_timeout", Outcome.NO_ICONS: "no_icons",
    Outcome.NO_KEY: "no_key",
}
_FINAL = {Outcome.NO_FOCUS, Outcome.LEFT_HIDEOUT, Outcome.DARK_SCREEN, Outcome.NO_KEY}


@dataclass(frozen=True)
class Capture:
    outcome: Outcome
    frame: np.ndarray | None = None
    attempts: int = 0  # teclas enviadas (abrir e fechar), em todas as tentativas
    tries: int = 0  # tentativas feitas (no máximo MAX_TRIES)
    timings: dict[str, float] = field(default_factory=dict)  # ms: playable, grid, stable, total
    blank_cells: int | None = None  # células ocupadas sem arte na última conferência
    reason: str | None = None  # código da falha (REASONS); None quando capturou
    # A grade apareceu aberta em algum quadro da volta. Sem `frame`, isso quer dizer que o inventário
    # ficou à vista sem um quadro certificado: uma leitura feita depois não prova a chegada.
    seen_open: bool = False
    # A grade que o TrueDiv abriu pode ter ficado aberta (perdeu o foco antes de fechar): quem
    # retomar a captura passa isto em `ours`, para fechar só o que o TrueDiv abriu.
    left_open: bool = False

    def __post_init__(self):
        if self.reason is None:
            object.__setattr__(self, "reason", REASONS.get(self.outcome))
        if self.frame is not None or self.outcome is Outcome.NO_ICONS:  # só existem com a grade à vista
            object.__setattr__(self, "seen_open", True)

    def record(self) -> dict:
        """Campos da tentativa para o capture_log (sem a imagem)."""
        return {"outcome": self.outcome.name, "reason": self.reason, "attempts": self.attempts,
                "tries": self.tries, "timings": dict(self.timings), "blank_cells": self.blank_cells,
                "seen_open": self.seen_open}


class InventoryWindow(Protocol):
    def focused_window(self, pid: int) -> int | None: ...
    def grab_grid(self, window: int) -> np.ndarray: ...
    def toggle(self, pid: int, window: int) -> bool: ...


class _Failure(Exception):
    def __init__(self, outcome: Outcome):
        self.outcome = outcome


class _Run:
    """Estado de uma volta: teclas enviadas, se a grade aberta é do TrueDiv e os tempos."""

    def __init__(self, desktop: InventoryWindow, arrival: HideoutArrival, still_in_hideout: Callable[[], bool],
                 clock: Callable[[], float], sleep: Callable[[float], None], ours: bool = False):
        self.desktop, self.pid, self.still, self.clock, self.sleep = desktop, arrival.pid, still_in_hideout, clock, sleep
        self.started = clock()
        self.keys = 0
        self.ours = ours  # o TrueDiv enviou a tecla de abrir e não viu o inventário fechar
        # Uma tecla sem grade nenhuma (chat aberto, outra janela do jogo): outra tecla viraria
        # letra no chat. A tentativa seguinte só espera uma abertura atrasada, sem tecla.
        self.unanswered = False
        self.watched = False
        self.seen = False  # algum quadro desta volta mostrou a grade aberta
        self.timings: dict[str, float] = {}
        self.blank: int | None = None

    def _ms(self, since: float) -> float:
        return round((self.clock() - since) * 1000, 1)

    def _open(self, frame: np.ndarray) -> bool:
        """`inventory_is_open`, guardando que a volta já mostrou a grade (`Capture.seen_open`)."""
        visible = inventory_is_open(frame)
        self.seen = self.seen or visible
        return visible

    def _check(self, window: int) -> None:
        """Falha com o motivo certo se a área mudou ou o jogo perdeu o foco."""
        if not self.still():
            raise _Failure(Outcome.LEFT_HIDEOUT)
        if self.desktop.focused_window(self.pid) != window:
            raise _Failure(Outcome.NO_FOCUS)

    def capture(self) -> Capture:
        outcome, frame, tries = Outcome.GRID_TIMEOUT, None, 0
        for tries in range(1, MAX_TRIES + 1):
            self.timings = {}
            try:
                outcome, frame = self._try()
                break
            except _Failure as failure:
                outcome = failure.outcome
            if outcome in _FINAL or tries == MAX_TRIES or (outcome is Outcome.GRID_TIMEOUT and (self.watched or self.seen)):
                break
            self.sleep(RETRY_GAP)
        self.timings["total"] = self._ms(self.started)
        return Capture(outcome, frame, self.keys, tries, dict(self.timings), self.blank,
                       seen_open=self.seen, left_open=self.ours)

    def _try(self) -> tuple[Outcome, np.ndarray]:
        begin = self.clock()
        window, frame = self._wait_playable()
        self.timings["playable"] = self._ms(begin)
        if not self._open(frame):
            self._check(window)
            frame = self.desktop.grab_grid(window)  # confere fechado logo antes da tecla
        if not self._open(frame):
            if self.unanswered:
                self.watched = True
                raise _Failure(Outcome.GRID_TIMEOUT)
            if not getattr(self.desktop, "key_ready", True):  # jogador não confirmou a tecla: nada é enviado
                raise _Failure(Outcome.NO_KEY)
            if not self.desktop.toggle(self.pid, window):
                self._check(window)
                raise _Failure(Outcome.KEY_BLOCKED)
            self.keys += 1
            self.ours = True
            pressed = self.clock()
            frame = self._wait_grid(window)
            self.timings["grid"] = self._ms(pressed)
        else:
            self.timings["grid"] = 0.0
        opened = self.clock()
        try:
            frame = self._settle(window, frame)
        finally:
            self.timings["stable"] = self._ms(opened)
            closed = self._close(window)
        if closed is None:
            return Outcome.CAPTURED_OPEN, frame
        return (Outcome.CAPTURED if closed else Outcome.CAPTURED_LEFT_OPEN), frame

    def _wait_playable(self) -> tuple[int, np.ndarray]:
        deadline = self.clock() + READY_TIMEOUT
        bright_since = still_since = previous = None
        while True:
            if not self.still():
                raise _Failure(Outcome.LEFT_HIDEOUT)
            window = self.desktop.focused_window(self.pid)
            frame = self.desktop.grab_grid(window) if window else None
            now = self.clock()
            if frame is not None and self._open(frame):
                return window, frame  # aberto pelo usuário ou abertura atrasada da tecla anterior
            if frame is not None and frame.mean() > _DARK_LEVEL:
                current = signature(frame)
                if previous is None or float(np.abs(current - previous).mean()) > PLAYABLE_DELTA:
                    still_since = now
                bright_since = bright_since if bright_since is not None else now
                previous = current
                if now - still_since >= PLAYABLE_SECONDS or now - bright_since >= PLAYABLE_MAX:
                    return window, frame
            else:
                bright_since = still_since = previous = None
                if now >= deadline:
                    raise _Failure(Outcome.DARK_SCREEN if window else Outcome.NO_FOCUS)
            self.sleep(READY_POLL_SECONDS)

    def _wait_grid(self, window: int) -> np.ndarray:
        deadline = self.clock() + GRID_TIMEOUT
        while self.clock() < deadline:
            self._check(window)
            frame = self.desktop.grab_grid(window)
            if self._open(frame):
                return frame
            self.sleep(GRID_POLL_SECONDS)
        self.unanswered = True
        raise _Failure(Outcome.GRID_TIMEOUT)

    def _settle(self, window: int, frame: np.ndarray) -> np.ndarray:
        """Confirma um quadro parado e dá tempo para o jogo desenhar a arte dos itens."""
        started = self.clock()
        deadline = started + ICONS_TIMEOUT
        previous, still_since = frame, started
        while (remaining := deadline - self.clock()) > 0:
            self.sleep(min(STABLE_POLL_SECONDS, remaining))
            self._check(window)
            current = self.desktop.grab_grid(window)
            now = self.clock()
            visible = self._open(current)
            if not visible:  # quadro de transição: recomeça a contar
                previous = None
                continue
            if previous is None or not same_picture(current, previous):
                still_since = now
            previous = current
            if now - still_since < STABLE_SECONDS:
                continue
            self.sleep(max(0.0, min(CONFIRM_SECONDS, deadline - self.clock())))
            self._check(window)
            again = self.desktop.grab_grid(window)
            visible = self._open(again)
            if visible and same_picture(again, current):
                settled = self._retry_art(window, again, deadline)
                if settled is not None:
                    return settled
                visible = False
            previous, still_since = again if visible else None, self.clock()
        raise _Failure(Outcome.GRID_TIMEOUT)  # nenhuma grade aberta ficou estável para a captura

    def _retry_art(self, window: int, frame: np.ndarray, deadline: float) -> np.ndarray | None:
        grabbed = self.clock()
        weak_deadline = min(deadline, grabbed + WEAK_ART_RETRIES * ART_RECAPTURE_SECONDS)
        quiet_since = grabbed
        previous_missing = None
        loading = False
        retries = 0
        while True:
            report = art_report(frame)
            self.blank = len(report.missing)
            strong = _strong_art_signal(report)
            loading = loading or strong
            if strong or (previous_missing is not None and self.blank < previous_missing):
                quiet_since = grabbed  # espera enquanto há evidência forte ou chegam novos ícones
            previous_missing = self.blank
            cutoff = min(deadline, quiet_since + LOADING_QUIET_SECONDS) if loading else weak_deadline
            if report.ready or grabbed >= cutoff:
                return frame
            if not loading and tooltip_cells(frame):
                return frame  # o leitor decide o que fazer com as células cobertas
            next_grab = min(grabbed + ART_RECAPTURE_SECONDS, cutoff)
            self.sleep(max(0.0, next_grab - self.clock()))
            self._check(window)
            frame = self.desktop.grab_grid(window)
            grabbed = self.clock()
            if not self._open(frame):
                return None
            retries += 1
            if not loading and (retries >= WEAK_ART_RETRIES or grabbed >= cutoff):
                return frame  # no limite, o leitor já pode avaliar o último quadro

    def _close(self, window: int) -> bool | None:
        """Fecha o inventário que o TrueDiv abriu. None: a grade não era do TrueDiv."""
        if not self.ours:
            return None
        if not (self.still() and self.desktop.focused_window(self.pid) == window):
            return False
        if not self._open(self.desktop.grab_grid(window)):
            return False  # sumiu sozinha: uma tecla agora abriria de novo
        if not self.desktop.toggle(self.pid, window):
            return False
        self.keys += 1
        deadline = self.clock() + CLOSE_TIMEOUT
        while self.clock() < deadline:
            self.sleep(GRID_POLL_SECONDS)
            if not self._open(self.desktop.grab_grid(window)):
                self.ours = False
                return True
        return False  # tecla ignorada: segue aberta e segue sendo do TrueDiv


def capture_grid(
    desktop: InventoryWindow,
    arrival: HideoutArrival,
    still_in_hideout: Callable[[], bool],
    ours: bool = False,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Capture:
    """`ours`: retomada de uma captura que deixou aberta a grade que o TrueDiv abriu (`Capture.left_open`)."""
    return _Run(desktop, arrival, still_in_hideout, clock, sleep, ours).capture()


def signature(frame: np.ndarray) -> np.ndarray:
    """Miniatura em cinza para comparar quadros sem custo."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (48, 20), interpolation=cv2.INTER_AREA).astype(np.float32)


def cell_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Maior mudança média entre as 60 células (12x5) de duas miniaturas `signature`."""
    return float(np.abs(a - b).reshape(5, 4, 12, 4).mean(axis=(1, 3)).max())


def stack_delta(a: np.ndarray, b: np.ndarray) -> float:
    """Maior mudança no quadrante superior esquerdo (pilha) entre as 60 células."""
    return float(np.abs(a - b).reshape(5, 4, 12, 4)[:, :2, :, :2].max())


def same_picture(a: np.ndarray, b: np.ndarray, delta: float = STABLE_DELTA) -> bool:
    return cell_delta(signature(a), signature(b)) <= delta


def save_capture(
    frame: np.ndarray, arrival: HideoutArrival, reader: InventoryReader, output: Path,
    result: SnapshotResult | None = None,
) -> tuple[SnapshotResult, Path]:
    """Grava PNG + JSON da volta. `result`: leitura já feita (senão, lê a grade inteira)."""
    height, width = frame.shape[:2]
    result = result or reader.read(frame, GridRect(0, 0, width, height))
    now = datetime.now(UTC)
    stem = output / f"{now:%Y%m%dT%H%M%S_%fZ}_{arrival.map_seed}"
    ok, png = cv2.imencode(".png", frame)
    if not ok:
        raise OSError("Falha ao codificar a captura do inventário.")
    write_atomic(stem.with_suffix(".png"), png.tobytes())
    data = {"captured_at": now.isoformat(), **asdict(arrival), "inventory": asdict(result)}
    path = stem.with_suffix(".json")
    write_atomic(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    return result, path


if __name__ == "__main__":
    # Compatibilidade com o comando antigo: o loop agora vive em truediv.engine.
    from truediv.engine import main

    raise SystemExit(main())
