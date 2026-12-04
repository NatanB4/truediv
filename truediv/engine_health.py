"""Estado do motor para a verificação ao abrir (W6) e o aviso de motor parado/log inacessível (L16).

Tudo vem de fontes passivas: o próprio Client.txt (caminho, se abre, quando cresceu e o PID do
cliente que escreve nele) e a consulta ao sistema se esse PID ainda existe. Nada lê a memória do jogo.
"""

from __future__ import annotations

from datetime import datetime
import time

from truediv.messages import message_text, say
from truediv.game_access import process_alive
from truediv.log_watcher import ClientTail, is_hideout
from truediv.screen_doctor import ScreenDoctor
from truediv.windows_capture import inventory_vk

_ALIVE_TTL = 5.0  # segundos entre consultas ao sistema sobre o processo do jogo


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


class Health:
    """Monta `state.health`. `alive` é injetável nos testes."""

    def __init__(self, tail: ClientTail, offline: bool, alive=process_alive, clock=time.monotonic):
        self.tail, self.offline, self.alive, self.clock = tail, offline, alive, clock
        self.inventory_key: str | None = None  # tecla confirmada pelo jogador (None: não confirmada)
        self.doctor = ScreenDoctor()  # por que o motor não enxerga o jogo (screen_doctor.py)
        self._game: tuple[int | None, float, bool | None] = (None, -_ALIVE_TTL, None)

    def _game_running(self, pid: int | None) -> bool | None:
        last_pid, at, running = self._game
        now = self.clock()
        if pid != last_pid or now - at >= _ALIVE_TTL:
            running = self.alive(pid)
            self._game = (pid, now, running)
        return running

    def payload(self) -> dict:
        tail = self.tail
        pid = tail.watcher.pid
        return {
            "log": {
                "path": str(tail.path),
                "status": tail.status,
                "ok": tail.status == "reading",
                "since": _iso(tail.since),
                "last_data_at": _iso(tail.last_data_at),
                # Horas do log trocadas pela do motor e saltos do relógio do Windows (log_clock.py).
                "times_fixed": tail.times.fixed,
                "clock_jumps": tail.times.jumps,
            },
            "game": {"pid": pid, "running": self._game_running(pid)},
            "inventory_key": {"key": self.inventory_key, "confirmed": self.inventory_key is not None},
            "offline": self.offline,
            "screen": self.doctor.payload(),
        }

    def see(self, guard, desktop, window: int, frame) -> None:
        """Quadro da leitura passiva. Só vale com a entrada no Hideout escrita por este processo do jogo: reaberto, o
        motor ainda o supõe no Hideout, e a tela preta é a partida dele. Erro daqui nunca interrompe a leitura."""
        watcher = self.tail.watcher
        if watcher.loaded and watcher.area and is_hideout(watcher.area[0]):
            guard.run("verificação da tela", self.doctor.frame, desktop, window, frame)

    def check_screen(self) -> None:
        """Volta do laço: o aviso da tela acaba com o jogo (o processo só é consultado se há um aviso)."""
        pid = self.tail.watcher.pid
        self.doctor.check(pid, self._game_running(pid) if self.doctor.problem else None)


class InventoryKeyMixin:
    """Parte do `Engine` da tecla do inventário (L1). Usa `store`, `health`, `_desktop`, `emit`, `log`, `publish`."""

    def _apply_inventory_key(self) -> None:
        """Só a tecla que o jogador confirmou vai para a captura; sem confirmação, nada é enviado."""
        set_key = getattr(self._desktop, "set_key", None)
        if set_key:
            set_key(self.health.inventory_key)

    def set_inventory_key(self, key: object, confirmed: object) -> None:
        """Comando das Configurações: grava a tecla só com a confirmação do jogador; None desliga o envio."""
        if key is None or confirmed is not True:
            name = None
        elif inventory_vk(key) is None:
            self.emit({"type": "error", **say("engine.capture.key_not_allowed")})
            return
        else:
            name = str(key).strip().upper()
        self.store.set_setting("inventory_key", name)
        self.health.inventory_key = name
        self._apply_inventory_key()
        self.log(message_text("engine.capture.key_confirmed", key=name) if name else message_text("engine.capture.key_disabled"))
        self.publish(force=True)
