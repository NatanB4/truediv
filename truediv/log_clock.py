"""Hora dos eventos ao vivo do Client.txt, protegida de hora absurda no log e de salto do relógio (M2 do QA do motor).

Uma linha com a data de 2020 (ou de 2099) virava anos de mapa, e o Div/h da sessão ficava assim para sempre. Um
acerto do relógio do Windows no meio do mapa fazia o mesmo. Duas proteções:

- **Salto do relógio** (horário de verão, acerto pela internet, bateria da placa): a hora do Windows anda junto com
  o relógio monotônico; quando as duas se separam mais que `JUMP` entre duas leituras, a diferença entra em `shift`.
  Enquanto o mapa aberto não acaba, ele segue na linha do tempo em que começou (hora do Windows − `shift`), então
  nem o tempo nem a janela dele ganham o salto. O mapa seguinte já começa na hora nova (`release`). O salto fica
  gravado com o mapa: se o app fecha e reabre, o mesmo mapa é reconhecido e segue na linha do tempo dele (`resume`).
- **Hora absurda numa linha:** o jogo grava a hora local na hora do evento e o motor lê em seguida. Uma linha ao
  vivo fora disso (mais velha que a última leitura, ou no futuro) não vale: entra a hora do motor. A regra só fica
  estrita depois da primeira linha em dia. Até lá (log recém-recriado, histórico de outro dia) recusa só o futuro
  e o que é mais velho que o histórico já lido. Linha de um arquivo recriado e relido desde o começo pode ser velha.

As horas do histórico lido na abertura não passam por aqui: elas não geram eventos.
"""

from datetime import datetime, timedelta
import logging
from typing import Callable

JUMP = timedelta(seconds=20)  # o acerto fino da internet (frações de segundo) não conta como salto
LATE = timedelta(minutes=2)  # atraso aceito entre o jogo gravar e o motor ler, além do tempo sem ler
FUTURE = timedelta(minutes=2)
_ZERO = timedelta(0)
_LOG = logging.getLogger(__name__)


class LogClock:
    def __init__(self, wall: Callable[[], datetime], mono: Callable[[], float]) -> None:
        self.wall, self.mono = wall, mono
        self.shift = _ZERO  # hora do Windows − linha do tempo do mapa aberto
        self.jumps = 0
        self.fixed = 0  # horas do log trocadas pela do motor
        self._wall, self._mono = wall(), mono()
        self._unread = _ZERO  # há quanto tempo o log não era lido: uma linha pode ser velha até este tanto
        self._read_at = self._mono
        self._floor: datetime | None = None  # última hora do histórico
        self._floor_shift = _ZERO
        self._last: datetime | None = None  # última hora aceita
        self._last_mono = self._mono
        self._strict = False  # já houve linha em dia: o log e o relógio do Windows andam juntos
        self._doubt = False  # a última hora aceita não pôde ser conferida

    def now(self) -> datetime:
        """Agora, na linha do tempo do mapa aberto."""
        return self.wall() - self.shift

    def tick(self) -> None:
        """Antes de cada leitura do log: mede o salto do relógio desde a anterior."""
        wall, mono = self.wall(), self.mono()
        jump = (wall - self._wall) - timedelta(seconds=mono - self._mono)
        self._wall, self._mono, self._unread = wall, mono, timedelta(seconds=mono - self._read_at)
        if abs(jump) > JUMP:
            self.shift += jump
            self.jumps += 1
            _LOG.warning("O relógio do Windows saltou %.0f s: o mapa aberto segue na hora em que começou.", jump.total_seconds())

    def read(self) -> None:
        """Depois de uma leitura do log que deu certo."""
        self._read_at = self._mono

    def history(self, last: datetime | None) -> None:
        """Última hora do histórico lido na abertura (sem eventos)."""
        if last is not None and last <= self.wall() + FUTURE:
            self._floor = last

    def release(self) -> timedelta:
        """Um mapa novo começa (ou nenhum está aberto): daqui em diante vale a hora do Windows. Devolve o salto."""
        shift, self.shift = self.shift, _ZERO
        if self._last is not None:
            self._last += shift
        if self._floor is not None:
            self._floor += self._floor_shift
        self._floor_shift = _ZERO
        return shift

    def resume(self, shift: timedelta) -> None:
        """Motor reaberto: o último mapa começou antes de um salto, e segue na linha do tempo dele."""
        self.shift = shift
        if self._floor is not None:  # a hora do histórico é a do Windows
            self._floor, self._floor_shift = self._floor - shift, shift

    def fix(self, at: datetime, reread: bool = False) -> datetime:
        """Hora de um evento ao vivo na linha do tempo do mapa aberto. `reread`: arquivo relido desde o começo."""
        now, at = self.now(), at - self.shift
        if now - self._unread - LATE <= at <= now + FUTURE:
            at = self._checked(at)
        elif self._strict and not reread:
            at = self._absurd(at, now)
        else:
            low = self._last or self._floor
            if at > now + FUTURE or (low is not None and at < low - LATE):
                at = self._absurd(at, now if self._last is None else min(now, self._elapsed()))
            elif not reread:
                self._doubt = True
        self._last = at if self._last is None else max(at, self._last)  # a hora nunca volta
        self._last_mono = self._mono
        return self._last

    def _elapsed(self) -> datetime:
        return self._last + timedelta(seconds=self._mono - self._last_mono)

    def _checked(self, at: datetime) -> datetime:
        """Linha em dia. Se a anterior não pôde ser conferida e ficou para trás, quem estava errada era ela: o mapa
        segue de onde ela pôs, com o tempo que passou de verdade."""
        if self._doubt and not self._strict and self._last is not None:
            real = self._elapsed()
            if at - real > LATE:
                self.shift += at - real
                self._count(self._last)
                at = real
        self._strict, self._doubt = True, False
        return at

    def _absurd(self, at: datetime, instead: datetime) -> datetime:
        self._count(at)
        return instead

    def _count(self, at: datetime) -> None:
        self.fixed += 1
        if self.fixed == 1 or self.fixed % 100 == 0:
            _LOG.warning("Hora fora do esperado no Client.txt (%s): usada a hora do motor (%d até agora).",
                         at.isoformat(timespec="seconds"), self.fixed)
