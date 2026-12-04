"""Volta do mapa com o jogo sem foco: espera o foco voltar, sem tecla e sem limite de tempo.

Decisão do usuário (2026-11-27): a captura não desiste em 3 s. A espera roda no loop do motor
(log, comandos e estado seguem) e termina de quatro jeitos:
- o foco volta com o inventário fechado: segue o fluxo normal da captura (`_capture_return`);
- a leitura passiva lê a volta (o próprio jogador abriu o inventário);
- o jogador sai do Hideout (nova área no Client.txt): `failed` com `left_hideout`;
- o jogo fecha (o processo sumiu): `failed` com `game_closed`.
Enquanto espera, `state.capture` fica na fase `waiting` (`reason` = `game_unfocused`).
"""

from dataclasses import dataclass
from datetime import datetime
import time

from truediv.messages import message_text
from truediv import capture_status as status
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.windows_capture import WindowsInventory

# Volta com o jogo sem foco: espera sem limite de tempo (decisão do usuário, 2026-11-27) e confere
# se o processo do jogo ainda existe a cada este intervalo.
ALIVE_CHECK_SECONDS = 1.0


@dataclass
class _FocusWait:
    """Volta do mapa esperando o jogo voltar ao foco. Nenhuma tecla sai enquanto isso."""

    arrival: HideoutArrival
    ours: bool = False  # a grade que o TrueDiv abriu pode ter ficado aberta
    next_alive: float = 0.0


class FocusWaitMixin:
    """Parte do `Engine` que espera o foco do jogo na volta. Usa os atributos do `CaptureMixin`."""

    _focus_wait: _FocusWait | None = None

    def _wait_focus(self, arrival: HideoutArrival, ours: bool = False) -> None:
        """Jogo sem foco na volta: espera o foco voltar, sem tecla e sem limite de tempo."""
        self._focus_wait = _FocusWait(arrival, ours)
        at = datetime.now().astimezone()
        self.log(message_text("engine.capture.focus_wait"))
        record = status.attempt_record(at, "return", reason=status.GAME_UNFOCUSED, base_id=self.tracker.entry_base_ref,
                                       base_at=self.tracker.entry_base_at)
        self._log_attempt({**record, "event": "wait"})  # evento: a saúde da captura não conta como volta
        self._set_capture("waiting", at, reason=status.GAME_UNFOCUSED, base_at=self.tracker.entry_base_at)

    def _focus_tick(self, desktop: WindowsInventory) -> None:
        """Um passo da espera pelo foco (no loop do motor, que segue lendo o log e os comandos).

        Cancela se o jogador saiu do Hideout ou o jogo fechou; termina sem captura se a leitura
        passiva já leu a volta (o próprio jogador abriu o inventário); com o foco de volta e o
        inventário fechado, segue o fluxo normal da captura."""
        wait = self._focus_wait
        pid = wait.arrival.pid
        if self.tail.poll() is not wait.arrival:
            self._focus_wait = None
            self.log(message_text("engine.capture.focus_left"))
            self._return_failed(status.LEFT_HIDEOUT)
            return
        now = time.monotonic()
        if now >= wait.next_alive:
            wait.next_alive = now + ALIVE_CHECK_SECONDS
            if not getattr(desktop, "game_alive", lambda pid: True)(pid):
                self._focus_wait = None
                self.log(message_text("engine.capture.focus_closed"))
                self._return_failed(status.GAME_CLOSED)
                return
        if wait.ours:
            # A grade aberta é a que o TrueDiv abriu: a passiva não lê no lugar dela. Com o foco de volta,
            # a retomada lê e fecha só essa grade. O motor segue vigiando (prova da volta, engine_proof.py).
            self._watch(now, True)
            if desktop.focused_window(pid):
                self._focus_wait = None
                self._capture_return(wait.arrival, desktop, True)
            return
        self._passive_check(desktop)  # só lê com o jogo em foco e o inventário aberto pelo jogador
        if not self.tracker.pending:
            self._focus_wait = None  # a passiva leu a volta: nada a capturar
            return
        window = desktop.focused_window(pid)
        if not window or inventory_is_open(desktop.grab_grid(window)):
            return  # inventário aberto pelo jogador: a passiva lê quando ele parar
        self._focus_wait = None
        self._capture_return(wait.arrival, desktop, False)
