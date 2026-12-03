"""Eventos de área e morte do Client.txt do PoE 2, lidos de forma incremental.

Em qualquer idioma do cliente: as linhas de área, cena e loading são fixas em inglês, e a de morte vem
traduzida (frases em `truediv/log_phrases.py`)."""

from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import logging
from os import fstat
import re
from pathlib import Path
import time
from typing import Callable

from truediv.log_clock import LogClock
from truediv.log_phrases import death_name

_LOG = logging.getLogger(__name__)


_CLIENT = re.compile(r'^([0-9/]+ [0-9:]+) \d+ \w+ \[\w+ Client (\d+)\] (.*)$')
_AREA = re.compile(r'Generating level (\d+) area "([^"]+)" with seed (\d+)$')
_SCENE = re.compile(r'\[SCENE\] Set Source \[(.+)\]$')
_LOADED = re.compile(r'\[LOADING SCREEN\] \((.+)\) Duration = (\d+(?:\.\d+)?) seconds$')


def is_map(area: str) -> bool:
    return area.startswith("Map")


def is_hideout(area: str) -> bool:
    return area.startswith("Hideout")


def is_town(area: str) -> bool:
    """Cidade (G1_town, G_Endgame_Town, P1_Town, Delirium_Act1Town...): tem baú e vendedor."""
    return "town" in area.lower()


# Áreas que o jogo abre de dentro de um mapa e que voltam para ele (mesmo mapa, mesmo seed), só com os nomes
# vistos assim no Client.txt real (2025-04 a 2026-11): Abyss_Depths1-3 e Abyss_Boss1-2 (Abismo),
# Delirium_HungerBoss (Delírio), IncursionHub, IncursionHubEndgame, IncursionTemple e IncursionTemplePresent
# (Incursão). Nome fora da lista segue como antes (outra área: a volta não se prova): falha fechado, e compra
# ou baú nunca entram como loot. Abyss_Hub, Abyss_Intro e Abyss_Pinnacle aparecem no log, mas não depois de um
# mapa: ficam fora.
SUBAREA_PREFIXES = ("Abyss_Depths", "Abyss_Boss", "Delirium_HungerBoss", "IncursionHub", "IncursionTemple")


def is_subarea(area: str) -> bool:
    return area.startswith(SUBAREA_PREFIXES) and not (is_town(area) or is_map(area) or is_hideout(area))


def stays_inside(instance: tuple[str, int] | None, area: str, seed: int) -> bool:
    """Ir de dentro da instância do mapa `instance` para `area` continua nela: o próprio mapa de novo (volta
    da subárea, renascer depois de morrer, jogo reaberto no mapa) ou uma subárea dele."""
    return instance is not None and ((area, seed) == instance or is_subarea(area))


@dataclass(frozen=True)
class AreaGenerated:
    """O jogo começou a carregar uma área: a área anterior terminou aqui."""

    at: datetime
    area: str
    seed: int
    # Nível da área ("Generating level 79 ..."): nos mapas é o nível do mapa; o Hideout é sempre 65.
    level: int | None = None


@dataclass(frozen=True)
class AreaLoaded:
    """O loading da área terminou e o personagem está nela."""

    at: datetime
    area: str
    seed: int
    # Duração da tela de loading que o próprio jogo grava ("Duration = 9.65 seconds").
    loading_seconds: float | None = None


@dataclass(frozen=True)
class Death:
    at: datetime
    name: str


LogEvent = AreaGenerated | AreaLoaded | Death


@dataclass(frozen=True)
class HideoutArrival:
    pid: int
    map_area: str
    map_seed: int


def _timestamp(text: str) -> datetime:
    # O log grava a hora local sem fuso; astimezone() anexa o fuso local.
    return datetime.strptime(text, "%Y/%m/%d %H:%M:%S").astimezone()


ENTRIES_KEPT = 32  # entradas em mapa guardadas (as mais recentes)
MAX_LOADING_SECONDS = 900.0  # tela de loading mais longa que isto é linha corrompida: sem medida
MAX_INTEGER = 2**63 - 1  # maior inteiro que o banco guarda: seed ou nível acima disto é linha corrompida


def _loading(text: str) -> float | None:
    seconds = float(text)
    return seconds if seconds <= MAX_LOADING_SECONDS else None


class AreaWatcher:
    def __init__(self) -> None:
        self.pid = None
        self.area = None
        self.scene = None
        self.loaded = False
        self.map_origin = None
        self.arrival: HideoutArrival | None = None
        # Mapa cuja instância contém a área atual (o próprio mapa, ou o mapa de onde veio a subárea); None fora.
        self.instance: tuple[str, int] | None = None
        self._entering = False  # a área que carrega é uma entrada no mapa vinda de fora da instância dele
        # Entradas em mapa (hora, área, seed) vistas neste processo do jogo, inclusive no histórico lido na
        # abertura, e a hora da primeira linha lida: até onde esse histórico alcança.
        self.entries: deque[tuple[datetime, str, int]] = deque(maxlen=ENTRIES_KEPT)
        self.first_at: datetime | None = None
        self.last_at: datetime | None = None  # hora da última linha do cliente

    def entries_in(self, shift: timedelta, now: datetime) -> list[tuple[datetime, str, int]]:
        """As entradas em mapa do histórico, na linha do tempo de um mapa de antes de um salto do relógio (`now`: agora,
        nela). As de antes de o relógio voltar ficam de fora: a hora delas é maior que a de uma linha posterior, ou cairia
        no futuro."""
        found, limit = [], self.last_at
        for at, area, seed in reversed(self.entries):
            if at - shift > now or (limit is not None and at > limit):
                break
            found.append((at - shift, area, seed))
            limit = at
        return found[::-1]

    def feed(self, line: str) -> LogEvent | None:
        client = _CLIENT.fullmatch(line)
        if client is None:
            return None
        try:
            at = _timestamp(client[1])
        except ValueError:  # hora impossível (linha corrompida ou cortada ao meio): a linha não vale
            return None
        pid, message = int(client[2]), client[3]
        if pid != self.pid:
            self.__init__()
            self.pid = pid
        self.first_at, self.last_at = self.first_at or at, at

        area = _AREA.fullmatch(message)
        if area is not None and max(int(area[1]), int(area[3])) > MAX_INTEGER:
            return None  # linha corrompida: o mapa não gravaria no banco
        if area is not None:
            origin = self.instance if self.loaded else None  # de onde saiu: o mapa, ou o mapa da subárea
            self.area = (area[2], int(area[3]))
            self.scene = None
            self.loaded = False
            self.arrival = None
            self.map_origin = origin
            self._entering = is_map(self.area[0]) and origin != self.area
            self.instance = self.area if is_map(self.area[0]) else origin if stays_inside(origin, *self.area) else None
            return AreaGenerated(at, *self.area, int(area[1]))

        scene = _SCENE.fullmatch(message)
        if scene is not None:
            if scene[1] != self.scene:
                self.arrival = None
            self.scene = scene[1]
            return None

        name = death_name(message)  # a única linha que muda com o idioma do cliente (log_phrases.py)
        if name is not None:
            return Death(at, name)

        loaded = _LOADED.fullmatch(message)
        if self.area is None or self.loaded or loaded is None or loaded[1] != self.scene:
            return None
        self.loaded = True
        if self.map_origin and is_hideout(self.area[0]):
            self.arrival = HideoutArrival(pid, *self.map_origin)
        if self._entering:
            self.entries.append((at, *self.area))
        return AreaLoaded(at, *self.area, _loading(loaded[2]))


REPLAY_MAX_BYTES = 256 * 1024  # histórico lido na abertura (e num arquivo recriado grande): só reconstrói o estado
_HEAD_BYTES = 64


class ClientTail:
    """Lê apenas bytes novos e conserva linhas incompletas entre polls.

    O histórico lido na abertura só reconstrói o estado: não gera eventos. O log pode sumir, ficar
    bloqueado ou ser truncado/recriado com o jogo aberto: a falha vira `status` (para o overlay) em vez
    de exceção, e um arquivo recriado pequeno é lido desde o começo sem zerar a transição em andamento
    (ex.: saiu do mapa, o log foi recriado, chega a volta ao Hideout). A hora dos eventos ao vivo passa
    pelo `LogClock`: hora absurda no log ou salto do relógio não estraga o tempo do mapa.
    """

    def __init__(self, path: Path, clock: Callable[[], datetime] | None = None,
                 mono: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.times = LogClock(self.clock, mono)
        self.watcher = AreaWatcher()
        self.offset = 0
        self.identity = None
        self.head = b""
        self.partial = b""
        self.events: list[LogEvent] = []
        self.ready = False  # já leu o arquivo uma vez (a abertura)
        self.status = "waiting"  # reading | missing | denied | error | waiting
        self.since = self.clock()  # desde quando está no status atual
        self.last_data_at: datetime | None = None  # última vez que chegaram bytes novos
        self.bad_lines: dict[str, int] = {}  # linhas que o leitor não conseguiu tratar, por tipo de erro
        self.poll(initial=True)

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status, self.since = status, self.clock()

    def poll(self, *, initial: bool = False) -> HideoutArrival | None:
        try:
            self._poll(initial=initial or not self.ready)
        except OSError as error:
            self._set_status("missing" if isinstance(error, FileNotFoundError)
                             else "denied" if isinstance(error, PermissionError) else "error")
            return self.watcher.arrival  # falha passageira não apaga a volta em andamento
        self._set_status("reading")
        return self.watcher.arrival

    def _poll(self, *, initial: bool) -> None:
        self.times.tick()
        with self.path.open("rb") as stream:
            stat = fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            head = stream.read(len(self.head)) if self.head else b""
            reset = not initial and (self.identity != identity or stat.st_size < self.offset or head != self.head)
            rebuild = initial or (reset and stat.st_size > REPLAY_MAX_BYTES)
            if rebuild:
                self.watcher = AreaWatcher()
                self.partial = b""
                stream.seek(max(0, stat.st_size - REPLAY_MAX_BYTES))
                if stream.tell():
                    stream.readline()
                self.offset = stream.tell()
            elif reset:  # truncado ou recriado: lê tudo desde o começo, mantendo o estado da transição
                self.partial = b""
                self.offset = 0
            if rebuild or reset:
                self.identity = identity
                stream.seek(0)
                self.head = stream.read(min(_HEAD_BYTES, stat.st_size))
            elif len(self.head) < _HEAD_BYTES and stat.st_size > len(self.head):
                stream.seek(0)
                self.head = stream.read(min(_HEAD_BYTES, stat.st_size))
            stream.seek(self.offset)
            data = stream.read(stat.st_size - self.offset)
            self.offset = stream.tell()
        self.ready = True
        if data:
            self.last_data_at = self.clock()
        *lines, self.partial = (self.partial + data).split(b"\n")
        for line in lines:
            try:
                event = self.watcher.feed(line.rstrip(b"\r").decode("utf-8", errors="replace"))
            except Exception as error:  # noqa: BLE001 - a pilha vai para o log (F8); a linha fica de fora, o tail segue
                self._bad_line(error)
                continue
            if event is not None and not rebuild:  # o histórico só reconstrói o estado: não gera eventos
                self.events.append(replace(event, at=self.times.fix(event.at, reread=reset)))
        self.times.read()
        if rebuild:
            self.watcher.arrival = None
            self.events.clear()
            self.times.history(self.watcher.last_at)

    def _bad_line(self, error: Exception) -> None:
        """Linha que o leitor do log não conseguiu tratar: a pilha vai para o log na primeira de cada tipo
        de erro; as seguintes só somam (uma linha de contagem a cada 100), para não encher o log."""
        kind = type(error).__name__
        count = self.bad_lines[kind] = self.bad_lines.get(kind, 0) + 1
        if count == 1:
            _LOG.error("Linha do Client.txt ignorada por erro inesperado no leitor do log.", exc_info=error)
        elif count % 100 == 0:
            _LOG.error("Linhas do Client.txt ignoradas por %s: %d até agora.", kind, count)

    def drain(self) -> list[LogEvent]:
        events, self.events = self.events, []
        return events
