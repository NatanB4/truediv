"""Partes do laço do motor e as threads de entrada (F8: nada de erro não previsto derrubando o motor).

O laço de 50 ms (`Engine.run`, em engine.py) cerca cada fase com o `Guard` (engine_guard.py): erro não
previsto vai para o truediv.log com o tipo e a pilha, a tela recebe uma mensagem genérica e a volta seguinte
roda normalmente. Aqui ficam as fases que ele chama: os eventos do Client.txt (um por vez), a captura da volta
e a gravação no banco, que desfaz a transação que falhou e tenta de novo os mapas que não gravaram. E as
threads de entrada: o stdin do overlay e a sincronização diária.
"""

from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
import json
import logging
import os
import queue
import sqlite3
import sys
import threading
import time
from typing import Callable

from truediv import capture_status as status
from truediv.db_trouble import disk_full, passes
from truediv.engine_guard import DB_BUSY, DISK_FULL, stack
from truediv.log_watcher import AreaGenerated, AreaLoaded, Death, is_map
from truediv.runs import Location
from truediv.windows_capture import WindowsInventory

READ_BYTES = 65536
MAX_LINE_BYTES = 1 << 20  # o maior comando do overlay tem poucos KB; acima disto a linha é descartada
TOO_BIG, NOT_JSON, NOT_OBJECT = "acima do teto de tamanho", "não é JSON", "não é um objeto JSON"
BACKUP_WAITS = 600.0  # quanto a cópia diária espera a volta pendente
QUIT_COPY_SECONDS = 3.0  # prazo, desde o pedido de fechar, da cópia que esperava a volta (o app dá 8 s ao motor)
SHIFT_SETTING = "clock_shift"  # [início, seed, segundos] do mapa que começou antes de um salto do relógio
_LOG = logging.getLogger(__name__)
SAVED_LATE = "Banco de volta: o que ficou guardado foi gravado."
QUIT_UNSAVED = "O TrueDiv fechou sem conseguir gravar {} mapa(s) no banco. O detalhe ficou no truediv.log."


class LoopMixin:
    """Usa `tail`, `tracker`, `store`, `session_id`, `log` e as partes da captura do `Engine`, e o
    `_engine_guard` dos comandos."""

    _pending_since: float | None = None
    _copy_waited = False  # a cópia diária esperou uma volta: se o app fechar antes dela, é feita no fechamento
    _shift_saved: str | None = None
    _marked_at: tuple | None = None
    _resumed_run = None  # mapa de antes do app fechar que está numa linha do tempo com salto

    def _arrival_guarded(self, arrival, desktop: WindowsInventory) -> None:
        """Captura da volta; erro não previsto antes de a leitura entrar no tracker deixa a entrada pendente,
        com o estado da captura em falha (o mesmo caminho dos erros previstos), e sobe para o `Guard`."""
        try:
            self._on_arrival(arrival, desktop)
        except Exception:
            if self.tracker.pending:
                self._return_failed(status.READ_ERROR)
            raise

    def _feed_log(self, save: bool = True) -> None:
        """Os eventos novos do Client.txt. Sem `save`, a captura da volta vem a seguir: antes dela só se grava o que
        não espera o banco (`_save_proven`), e quem chama grava o resto depois."""
        self._engine_guard.run("contagem dos mapas por gravar", self._mark_saved)
        events, moved = self.tail.drain(), self._follow_clock()
        opened = len(self.tracker.runs)
        for event in events:  # um evento com erro não previsto não leva os outros junto (F8)
            where = f"evento do Client.txt ({type(event).__name__})"
            moved += self._engine_guard.run(where, self._feed_in_time, event, moved, default=timedelta(0))
        if not events:
            return
        # O lote pode fechar o mapa anterior e abrir vários outros de uma vez.
        runs = self.tracker.runs[max(opened - 1, 0):]
        self._queue_maps(runs)
        if save:
            self._persist()
        else:
            self._engine_guard.run("gravação antes da captura", self._save_proven, runs)

    def _save_proven(self, runs: list) -> None:
        """Grava o que o log já provou (tempo, entrada e volta) antes da captura: ela leva segundos, e o motor pode
        morrer no meio. Não espera trava nenhuma; o que não gravar fica calado para o `_persist` de depois da captura,
        que tenta de novo e diz o motivo. Mapa cuja volta espera o banco espera com ela, e todos esperam a contagem
        dos tablets."""
        if self._strategy is not None and self._strategy.changed:
            return
        waiting = {id(late.back.run) for late in self._late_reads if late.back is not None}

        def save_map(run):
            self._save_map(run, self.session_id)
            self.__dict__.get("_unsaved", {}).pop((run.started_at, run.seed), None)

        saves = [partial(save_map, run) for run in runs if not run.historical_open and id(run) not in waiting]
        db = self.store.db
        with self._db_time():  # a demora do disco conta contra a prova da volta
            timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
            db.execute("PRAGMA busy_timeout = 0")
            try:
                for save in [self._save_shift, *saves]:
                    try:
                        save()
                    except Exception as error:  # noqa: BLE001 - nada aqui impede a captura; o `_persist` tenta de novo
                        self._undo()
                        detail = "" if passes(error) else "\n" + stack(error)
                        self.log(f"Gravação antes da captura: {type(error).__name__}. Fica para depois.{detail}", show=False)
                        if passes(error):
                            break
            finally:
                db.execute(f"PRAGMA busy_timeout = {timeout}")

    def _follow_clock(self) -> timedelta:
        """O relógio do Windows saltou com um mapa aberto: ele segue na linha do tempo dele. Sem mapa, vale a hora
        nova; devolve o salto que deixou de valer (os eventos já lidos estão na hora antiga)."""
        times = self.tail.times
        runs = self.tracker.runs  # o mapa que fechou com o app ainda pode ser reentrado: o salto dele espera
        waits = bool(runs) and runs[-1] is self._resumed_run
        released = times.release() if self.tracker.current is None and not waits else timedelta(0)
        self.tracker.clock_shift = times.shift
        return released

    def _feed_in_time(self, event, moved: timedelta) -> timedelta:
        """Um evento, na hora certa. Mapa novo depois de um salto do relógio: o anterior fecha na hora antiga e o novo
        começa na nova. Devolve o salto que deixou de valer (os eventos seguintes do lote andam com ele)."""
        event = replace(event, at=event.at + moved)
        run, shift = self.tracker.current, self.tracker.clock_shift
        new = isinstance(event, AreaLoaded) and is_map(event.area) and not self.tracker._instance_loading
        if new and shift:  # o mesmo mapa de novo (aberto, ou fechado com o app) segue na linha do tempo dele
            same = run or self.tracker._closed_map(event.area, event.seed, event.at)
            new = same is None or (same.area, same.seed) != (event.area, event.seed)
        if not shift or not new:
            self._feed_event(event)
            return timedelta(0)
        self._feed_event(replace(event, at=event.at + shift))
        if run is not None and run.ended_at is not None:
            run.ended_at = event.at
        self.tail.times.release()
        self.tracker.clock_shift, self._resumed_run = timedelta(0), None
        return shift

    def _feed_event(self, event) -> None:
        """Um evento do Client.txt. Se o tracker levanta no meio do evento, o estado dele pode ter ficado pela
        metade: ele vai para o lado seguro (`RunTracker.lost_track`, decisão do coordenador na F8) em vez de
        seguir com uma base ou uma volta que já não valem. A leitura ao sair do Hideout que falha deixa a base
        suja (nunca vira loot) e o evento segue para o tracker."""
        if not isinstance(event, Death):
            self.log(f"Log do jogo: {type(event).__name__} {event.area} (seed {event.seed})", show=False)
        if isinstance(event, AreaGenerated) and self.tracker.location is Location.HIDEOUT:
            try:
                self._leave_hideout()  # inventário ainda aberto com mudança não lida decide a base
            except Exception as error:  # noqa: BLE001 - registrado com a pilha; a base não vale mais
                self._engine_guard.report("leitura ao sair do Hideout", error)
                self.tracker.inventory_moved()
        try:
            self.tracker.feed(event)
        except Exception as error:  # noqa: BLE001 - registrado com a pilha; o tracker vai para o lado seguro
            self._engine_guard.report(f"evento do Client.txt ({type(event).__name__})", error)
            self.tracker.lost_track()
        self._track_base("other_area" if self.tracker.location is Location.OTHER else "map_exit")

    def _queue_maps(self, runs: list) -> None:
        pending = self.__dict__.setdefault("_unsaved", {})  # sobrevive à troca de tracker
        for run in runs:
            if not run.historical_open:
                pending[(run.started_at, run.seed)] = (run, self.session_id)

    def _persist(self) -> None:
        """Grava os mapas do tracker e o que esperava o banco. Banco que não grava (disco cheio, travado, erro de
        E/S) não derruba o motor: a transação é desfeita, o erro vai para o log com a pilha, a tela recebe o motivo
        e a gravação é tentada de novo (`_retry_writes`), cada mapa com a sua sessão, mesmo depois de o tracker ser
        trocado (F8). Enquanto a trava dura, nem se tenta (cada tentativa esperaria por ela)."""
        self._queue_maps(self.tracker.runs[-2:])
        quiet = getattr(self, "db_quiet", None)
        if quiet is None or not quiet():
            self._write_pending()
        elif self._unsaved or self._late_reads:
            self._write_failed = True
            self._engine_guard.tell(DB_BUSY)  # o que foi lido espera: o jogador sabe por quê

    def _write_pending(self) -> None:
        with getattr(self, "_db_time", nullcontext)():
            self._write_waiting()

    def _save_shift(self) -> None:
        """O salto do relógio em que o último mapa está, para o app reaberto reconhecer o mapa (`_resume_clock`)."""
        times, runs = getattr(self.tail, "times", None), self.tracker.runs
        value = None
        if times is not None and times.shift and runs:
            value = json.dumps([runs[-1].started_at.isoformat(), runs[-1].seed, times.shift.total_seconds()])
        if value != self._shift_saved:
            self.store.set_setting(SHIFT_SETTING, value)
            self.store.after_commit(lambda: setattr(self, "_shift_saved", value))

    def _resume_clock(self, run) -> None:
        """Motor reaberto com `run` como último mapa: se ele começou antes de um salto, segue na linha do tempo dele."""
        self._shift_saved = self.store.setting(SHIFT_SETTING)
        try:
            started, seed, seconds = json.loads(self._shift_saved or "null")
            shift = timedelta(seconds=float(seconds))
        except (TypeError, ValueError, OverflowError):
            return
        if (started, seed) == (run.started_at.isoformat(), run.seed):
            self.tail.times.resume(shift)
            self._resumed_run = run

    def _write_waiting(self) -> None:
        try:
            self._save_shift()
        except sqlite3.Error as error:
            self._db_failed("salto do relógio", error)  # com o banco travado o resto esperaria a mesma coisa
            if passes(error):
                self._write_failed = True
                return
        waited = bool(self._late_reads) or self.__dict__.get("_write_failed", False)
        stopped = not self._flush_late()  # as leituras primeiro: a da volta entra junto com o mapa dela
        failed, error = {}, None
        for key, (run, session_id) in self.__dict__.get("_unsaved", {}).items():
            if stopped:
                failed[key] = (run, session_id)
                continue
            try:
                self._save_map(run, session_id)
            except Exception as problem:  # noqa: BLE001 - um mapa que não grava não leva os outros (F8, com a pilha)
                self._undo()
                failed[key], error = (run, session_id), problem
                stopped = passes(problem)  # travado ou cheio: os outros esperariam a mesma coisa
        self._unsaved = failed
        self._write_failed = bool(failed or self._late_reads)
        if error is not None:
            self._db_failed("gravação no banco", error)
        elif not self._write_failed:
            recovered = getattr(self, "db_recovered", None)
            if recovered is not None:
                recovered()
            if waited:
                self.log("O que esperava o banco foi gravado.", show=False)
                self.emit({"type": "notice", "message": SAVED_LATE})

    def _save_map(self, run, session_id: int | None) -> None:
        self._save_reviewable_run(run, session_id)
        self.__dict__.setdefault("_saved_maps", {})[(run.started_at, run.seed)] = hash(repr(run))

    def _mark_saved(self) -> None:
        """Antes de os mapas mudarem: o que não espera na fila já está no banco (lido dele, ou gravado pelo laço ou por
        um comando). Só serve para contar o que falta (`_missing_maps`), nunca para deixar de gravar."""
        now, saved = (self.tracker, self.tracker.version), self.__dict__.setdefault("_saved_maps", {})
        if now != self._marked_at:
            waiting, self._marked_at = self.__dict__.get("_unsaved", {}), now
            saved.update({key: hash(repr(run)) for run in self.tracker.runs[-2:]
                          if (key := (run.started_at, run.seed)) not in waiting})

    def _missing_maps(self) -> int:
        """Mapas com algo por gravar. O `_unsaved` sozinho não diz: os dois últimos entram nele mudados ou não."""
        saved, waiting = self.__dict__.get("_saved_maps", {}), self.__dict__.get("_unsaved", {})
        missing = {key for key, (run, _) in waiting.items() if saved.get(key) != hash(repr(run))}
        returns = [late.back.run for late in self._late_reads if late.back is not None]  # a volta espera o banco
        return len(missing | {(run.started_at, run.seed) for run in returns})

    def _persist_waiting(self) -> None:
        """Grava agora o que esperava o banco, se houver."""
        strategy = self._strategy
        if self.__dict__.get("_unsaved") or self._late_reads or (strategy is not None and strategy.changed):
            self._write_pending()

    def _retry_writes(self) -> None:
        """Volta do laço: passado o intervalo depois de uma falha, tenta gravar o que ficou esperando, sem
        depender de outro evento do jogo."""
        if self.mono() >= self._next_write:
            self._persist_waiting()

    def _return_first(self) -> bool:
        """A cópia diária espera a volta ser lida (ela prende o laço), mas não para sempre: quem nunca abre o inventário
        no Hideout ficaria sem cópia."""
        now = self.mono()
        if not self.tracker.pending:
            self._pending_since = None
        elif self._pending_since is None:
            self._pending_since = now
        waits = self._pending_since is not None and now - self._pending_since < BACKUP_WAITS
        self._copy_waited |= waits
        return waits

    def _daily_backup(self, busy: bool) -> None:
        with getattr(self, "_db_time", nullcontext)():
            self._make_daily_backup(busy)

    def _make_daily_backup(self, busy: bool) -> None:
        """Cópia diária do banco, uma linha no log por motivo (a tentativa volta a cada minuto). Sem espaço para ela,
        o jogador é avisado: a cópia é a saída se o banco estragar."""
        self._copy_note(self._backup_job.tick(time.monotonic(), busy))

    def _copy_note(self, note: str | None) -> None:
        if not note or note == self.__dict__.get("_backup_note"):
            return
        self._backup_note = note
        self.log(note, show=False)
        if disk_full(self._backup_job.error):
            self._engine_guard.tell(DISK_FULL)

    def _quit(self) -> None:
        """Saída: fecha o mapa aberto e grava, mesmo no meio de uma trava. O que não gravou é dito, nunca calado."""
        asked = time.monotonic()
        self._engine_guard.run("contagem dos mapas por gravar", self._mark_saved)
        self._engine_guard.run("comando quit", self.tracker.close_session, datetime.now().astimezone())
        self._persist()
        self._persist_waiting()
        maps, reads = self._missing_maps(), len(self._late_reads)
        if maps or reads:
            self.log(f"Saída com {maps} mapa(s) e {reads} leitura(s) sem gravar no banco.", show=False)
        if maps:
            self.emit({"type": "error", "message": QUIT_UNSAVED.format(maps)})
        if self._copy_waited:
            self._engine_guard.run("cópia diária do banco", self._copy_on_quit, asked + QUIT_COPY_SECONDS)

    def _copy_on_quit(self, until: float) -> None:
        """A cópia que esperava a volta, sem laço para prender. Com algo por gravar, o banco travado só a demoraria."""
        if self._unsaved or self._late_reads or self.store.db.in_transaction or time.monotonic() >= until:
            return self.log("Cópia diária do banco não feita ao fechar: o banco não gravou tudo a tempo.", show=False)
        self._copy_note(self._backup_job.last(until))


def daily_thread(sync: Callable[[], object], label: str, log: Callable[[str], None]) -> threading.Event:
    """Roda `sync` agora e a cada 24 h numa thread; devolve o evento que a encerra.
    Falha de rede só vai para o log: o cache em disco continua valendo."""
    stop = threading.Event()

    def run() -> None:
        while not stop.is_set():
            try:
                added = sync()
                if added:
                    log(f"{label}: {added} novos.")
            except (OSError, ValueError, KeyError, TypeError) as error:
                log(f"{label} indisponível ({type(error).__name__}); mantendo o cache.")
            except Exception as error:  # noqa: BLE001 - não previsto: a pilha vai para o log e a thread segue (F8)
                log(f"{label}: erro inesperado ({type(error).__name__}); tenta de novo amanhã.\n{stack(error)}")
            stop.wait(24 * 3600)

    threading.Thread(target=run, name=label, daemon=True).start()
    return stop


class Dropped:
    """Linhas do overlay descartadas, por motivo. O log recebe só a contagem (a primeira e cada centésima), nunca o
    conteúdo: ele pode ter nome de sessão, preço ou caminho do jogador."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def __call__(self, why: str) -> None:
        count = self.counts[why] = self.counts.get(why, 0) + 1
        if count == 1 or count % 100 == 0:
            _LOG.warning("Linha do overlay descartada: %s (%d até agora).", why, count)


def pipe_lines(read: Callable[[], bytes], dropped: Callable[[str], None] = lambda why: None) -> Iterator[bytes]:
    """Linhas (sem a quebra) do que `read` devolve aos pedaços, até ele devolver vazio. A última pode vir sem quebra.
    Linha acima de `MAX_LINE_BYTES` é descartada inteira, sem ser guardada, e a seguinte sai normalmente."""
    line, dropping = bytearray(), False
    while chunk := read():
        *ends, rest = chunk.split(b"\n")
        for end in ends:
            if not dropping and len(line) + len(end) <= MAX_LINE_BYTES:
                yield bytes(line + end)
            else:
                dropped(TOO_BIG)
            line.clear()
            dropping = False
        dropping = dropping or len(line) + len(rest) > MAX_LINE_BYTES
        if dropping:
            line.clear()
        else:
            line += rest
    if dropping:
        dropped(TOO_BIG)
    if line:
        yield bytes(line)


def _stdin_lines(dropped: Callable[[str], None]) -> Iterator[bytes]:
    """Linhas do stdin lidas direto do descritor (`os.read`). O `sys.stdin.buffer` fica fora: ele segura uma
    trava durante a leitura bloqueada, e o Python derruba o processo (0xC0000005) se ela ainda estiver presa na
    saída, que é sempre o caso com o pipe do Electron aberto (G4)."""
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):  # sem stdin, ou um stdin sem descritor: nada a ouvir
        return
    yield from pipe_lines(lambda: os.read(fd, READ_BYTES), dropped)


def stdin_reader(commands: queue.Queue, stream: Iterable[bytes | str] | None = None) -> None:
    """Comandos do overlay, um JSON por linha. Linha que não é um objeto JSON (ou aninhada demais para ler) é
    ignorada. Quando o pipe fecha, ou a leitura falha de vez, o motor recebe `quit`: nunca fica vivo sem ouvir
    o overlay (F8)."""
    dropped = Dropped()
    try:
        for raw in stream if stream is not None else _stdin_lines(dropped):
            if not raw.strip():
                continue
            try:
                message = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            except (ValueError, RecursionError):  # UTF-8 ou JSON inválido, ou aninhado demais: só esta linha
                dropped(NOT_JSON)
                continue
            if isinstance(message, dict):
                commands.put(message)
            else:
                dropped(NOT_OBJECT)
    finally:
        commands.put({"cmd": "quit"})  # o overlay fechou o pipe (ou a leitura do pipe quebrou)
