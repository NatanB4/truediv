"""Por que o TrueDiv não enxerga o jogo: D3 da auditoria de 28/11. Só consulta, sem adivinhar.

Falso alarme também é defeito: o motivo só é dito quando o fato e o efeito foram vistos.
- `black_screen`: com o jogo em foco e o jogador no Hideout **deste processo do jogo** (quem chama garante: a linha de
  entrada no Hideout saiu dele), a captura veio **toda** preta (zero em cada ponto, a janela inteira, conferida no fim)
  por `BLACK_SECONDS` seguidos. Tela escura, fade e loading têm algum ponto aceso ou não duram tanto;
- `exclusive_fullscreen`: o mesmo, e o Windows diz que há um programa em tela cheia exclusiva.

O aviso acaba quando a imagem volta, quando o jogo fecha ou troca de processo, e quando ninguém mais vê o preto por
`STALE_SECONDS` (jogador fora do Hideout ou noutra janela): depois disso ele só volta se for visto de novo.

Não se avisa, porque não dá para separar do resto com segurança: HDR (nenhum motivo de leitura falha só por causa dele:
um item desconhecido dá o mesmo "não lido"); jogo aberto como administrador (pediria consultar o token do processo do
jogo); e tela cheia exclusiva que devolve a imagem **parada** em vez de preta.
"""

from enum import StrEnum
import time
from typing import Callable

import numpy as np

BLACK_SECONDS = 5.0
BLACK_GAP = 1.0  # sem ver a tela por mais que isto (jogo sem foco), a contagem recomeça
STALE_SECONDS = 120.0


class Problem(StrEnum):
    EXCLUSIVE = "exclusive_fullscreen"
    BLACK = "black_screen"


MESSAGES = {
    Problem.EXCLUSIVE: "O jogo está em tela cheia exclusiva e a captura vem preta: o TrueDiv não vê o inventário. Nas "
                       "opções de vídeo do jogo, use \"Janela sem bordas\".",
    Problem.BLACK: "A captura da tela do jogo vem toda preta: o TrueDiv não vê o inventário. Se o jogo estiver em tela "
                   "cheia, use \"Janela sem bordas\" nas opções de vídeo.",
}


def is_black(frame: np.ndarray) -> bool:
    """Toda em zero. A amostra de 1 em cada 64 pontos resolve o caso normal sem varrer a imagem."""
    return not frame[::8, ::8].any() and not frame.any()


class ScreenDoctor:
    """`state.health.screen`. `desktop` (windows_capture.py) responde as consultas; o que faltar nele é "não sei".
    `notify` mostra um motivo ao jogador; `retract` tira esse texto da tela quando o motivo acaba."""

    def __init__(self, notify: Callable[[str], None] = lambda text: None, mono: Callable[[], float] = time.monotonic,
                 retract: Callable[[str], None] = lambda text: None) -> None:
        self.notify, self.mono, self.retract = notify, mono, retract
        self.problem: Problem | None = None
        self._black_since: float | None = None
        self._black_seen = 0.0
        self._pid: int | None = None
        self._told: set[Problem] = set()

    def _over(self) -> None:
        self._black_since = None
        if self.problem is not None:
            text, self.problem = MESSAGES[self.problem], None
            self.retract(text)

    def frame(self, desktop, window: int, frame: np.ndarray) -> None:
        """Quadro capturado com o jogo em foco, no Hideout (a leitura passiva, a cada 0,1 s)."""
        now = self.mono()
        if not is_black(frame):
            self._over()
            return
        if self._black_since is None or now - self._black_seen > BLACK_GAP:
            self._black_since = now
        self._black_seen = now
        if now - self._black_since < BLACK_SECONDS or self.problem is not None:
            return
        if getattr(desktop, "window_black", lambda window: None)(window) is not True:
            self._black_since = None  # só a região da grade está preta: é o cenário, não a captura
            return
        exclusive = getattr(desktop, "exclusive_fullscreen", lambda: None)()
        self.problem = Problem.EXCLUSIVE if exclusive else Problem.BLACK
        if self.problem not in self._told:  # piscando, é dito uma vez; depois fica no estado
            self._told.add(self.problem)
            self.notify(MESSAGES[self.problem])

    def check(self, pid: int | None, running: bool | None) -> None:
        """Volta do laço: o motivo não sobrevive ao jogo fechado, a outro processo do jogo nem a ninguém mais vê-lo."""
        gone = pid != self._pid or running is False
        if gone or (self.problem is not None and self.mono() - self._black_seen > STALE_SECONDS):
            self._pid = pid
            self._told.clear()
            self._over()

    def payload(self) -> dict:
        return {"problem": self.problem.value if self.problem else None,
                "message": MESSAGES[self.problem] if self.problem else None}
