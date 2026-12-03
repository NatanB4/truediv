"""Estado da tela (`{"type": "state"}`) do motor, sem depender do banco para a captura (A2 do QA do motor).

O estado junta o que está na memória (local, mapa em andamento, captura, mensagem) com leituras do banco que
só servem à tela (confiança, estratégias, sessão, avisos). Com o banco travado por outro programa, essas
leituras falhavam e levavam junto a captura da volta, que publica o estado antes de capturar. Agora:
- a leitura do banco que falha não sobe: a tela recebe a memória por cima do último estado completo (ou dos
  valores de um banco vazio, se ainda não houve um), com `db_busy: true` quando é trava. Qualquer outro erro do
  banco também vai para o log com a pilha e para a tela com o nome certo (`engine_guard.message_for`);
- com a trava, por `DB_RETRY_SECONDS` nenhuma publicação toca o banco: o motor não fica parado esperando a cada
  volta, e a tela continua recebendo o estado a cada `STATE_SECONDS`. Uma gravação que dá certo encerra o intervalo;
- a conexão do motor espera a trava no máximo `DB_BUSY_MS` (o padrão do sqlite3 é 5 s por consulta).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
import sqlite3
import time
from typing import Callable

from truediv import capture_status as capture_view
from truediv.confidence import Level, combine
from truediv.coverage import RunState, in_seal
from truediv.db_trouble import Trouble, classify
from truediv.engine_late import KnownStrategy
from truediv.log_watcher import is_map
from truediv.map_stock import map_stock
from truediv.payloads import baseline_read_at, display_area, free_cells_state
from truediv.quality_store import CellStatus
from truediv.runs import Inventory, Location, Run, value_of
from truediv.stats import period_stats, session_stats
from truediv.windows_capture import DEFAULT_INVENTORY_KEY

STATE_SECONDS = 1.0
DB_RETRY_SECONDS = 5.0  # banco travado: só depois disto o motor volta a tocar nele
DB_BUSY_MS = 1000  # espera máxima por uma trava do banco em cada consulta do motor


def _less_sure(node: object) -> object:
    """O mesmo período com toda taxa firme como "~": o que entrou no banco depois pode ser célula não lida."""
    if isinstance(node, dict):
        return {key: Level.APPROX.value if key == "rate_level" and value == Level.FIRM else _less_sure(value)
                for key, value in node.items()}
    return [_less_sure(value) for value in node] if isinstance(node, (list, tuple)) else node


def _key(payload: dict) -> tuple:
    return payload["started_at"], payload["seed"]


class ScreenMixin:
    """Usa `tracker`, `payloads`, `costs`, `catalog`, `community`, `prices`, `health`, `emit` e `log` do `Engine`."""

    mono: Callable[[], float] = staticmethod(time.monotonic)
    _sent_version = -1
    _next_state = 0.0
    _db_quiet_until = 0.0  # até quando ninguém toca no banco (travado há pouco)
    _next_write = 0.0  # quando o que não gravou é tentado de novo (`LoopMixin._retry_writes`)
    _last_state: dict | None = None  # último estado completo (na partida, só a parte do banco)
    _screen_trouble: Trouble | None = None  # problema da última leitura do banco para a tela
    _db_spent = 0.0  # tempo que a tela e as gravações já seguraram o laço (engine_proof.py desconta)
    _db_timing = False

    def _run(self, run: Run, now: datetime) -> dict:
        return self._with_quality(self._run_payload(run, now))

    def _run_payload(self, run: Run, now: datetime) -> dict:
        live = run is self.tracker.current
        seconds = self.tracker.map_seconds_now(now) if live else run.map_seconds
        return self.payloads.run(run, seconds, live, self.tracker.waiting)

    @contextmanager
    def _db_time(self) -> Iterator[None]:
        """Trecho que pode esperar o banco: a espera conta contra a prova da volta (engine_proof.py)."""
        if self._db_timing:  # um trecho dentro do outro conta uma vez
            yield
            return
        started, self._db_timing = self.mono(), True
        try:
            yield
        finally:
            self._db_spent, self._db_timing = self._db_spent + self.mono() - started, False

    def publish_memory(self) -> None:
        """O estado sem tocar no banco (antes da captura da volta, que não pode esperar por ele)."""
        self._sent(self._memory_state(datetime.now().astimezone()))

    def publish(self, *, force: bool = False) -> None:
        now = self.mono()
        if not force and self.tracker.version == self._sent_version and now < self._next_state:
            return
        if not self.db_quiet():
            try:
                with self._db_time():
                    state = self._state(datetime.now().astimezone())
            except sqlite3.Error as error:
                self._screen_failed(error)
            else:
                self._screen_read()
                self._last_state = state
                self._sent(state)
                return
        self._sent(self._memory_state(datetime.now().astimezone()))

    def _sent(self, state: dict) -> None:
        # A hora é a de depois da leitura: a espera pela trava não conta como intervalo já passado.
        self._sent_version, self._next_state = self.tracker.version, self.mono() + STATE_SECONDS
        if self.db_quiet():
            self._next_state = min(self._next_state, self._db_quiet_until)
        self.emit(state)

    # Problema no banco
    def _screen_failed(self, error: sqlite3.Error) -> None:
        self._undo()
        self.db_trouble(error)
        kind, before = classify(error), self._screen_trouble
        self._screen_trouble = kind
        if kind is not Trouble.BUSY:  # trava é prevista; o resto chega com a pilha e o motivo
            self._engine_guard.report("estado da tela", error)
        elif before is not Trouble.BUSY:
            self.log(f"Estado da tela sem as leituras do banco ({type(error).__name__}: {error}). "
                     f"Tentando de novo a cada {DB_RETRY_SECONDS:.0f} s.", show=False)

    def _screen_read(self) -> None:
        if self._screen_trouble is not None:
            self._screen_trouble = None
            self.log("Banco de volta: o estado da tela voltou a ler o banco.", show=False)

    def db_trouble(self, error: BaseException) -> None:
        """Uma consulta ou gravação falhou. O que não gravou é tentado de novo em `DB_RETRY_SECONDS`; com o banco
        travado, até lá ninguém toca nele (cada consulta esperaria a trava)."""
        self._next_write = self.mono() + DB_RETRY_SECONDS
        if classify(error) is Trouble.BUSY:
            self._db_quiet_until = self._next_write

    def db_recovered(self) -> None:
        """Uma gravação deu certo: acabou o intervalo."""
        if self._next_write:  # só depois de um problema: gravação de todo dia não reabre aviso nenhum
            self._db_quiet_until = self._next_write = 0.0
            self._engine_guard.settled()

    def db_quiet(self) -> bool:
        return self.mono() < self._db_quiet_until

    # Estado
    def keep_first_state(self) -> None:
        """Na partida, com o banco recém-aberto: a parte dele do primeiro estado, para o caso de ele travar antes."""
        try:
            self._last_state = self._db_fields(datetime.now().astimezone())
        except sqlite3.Error:
            self._undo()  # o primeiro estado sai com os valores de um banco vazio

    def _state(self, now: datetime) -> dict:
        state = {**self._memory_fields(now), **self._db_fields(now), "db_busy": False}
        if not (self._strategy is not None and self._strategy.changed):  # há contagem de tablet por gravar: fica ela
            self._strategy = KnownStrategy(self.store)
        return state

    def _db_fields(self, now: datetime) -> dict:
        tracker = self.tracker
        return {
            "profiles": self.costs.profiles(),
            "active_profile": self.costs.active_id(),
            # Quantos mapas a estratégia ativa ainda paga com a última leitura completa (W5).
            "map_stock": map_stock(self.costs.active_profile(), self.catalog, tracker.last_inventory,
                                   tracker.last_inventory_fresh, tracker.last_inventory_at),
            "stats": self._stats_state(now),
            "session_info": self.session_info(),
            "notices": self._notices_state(),  # caixa de avisos da sessão (truediv/notices.py)
            "current": self._run(tracker.runs[-1], now) if tracker.runs else None,
            "runs": [self._run(run, now) for run in reversed(tracker.runs[-30:])],
            "confidence": self._runs_confidence(tracker.runs),
        }

    def _memory_state(self, now: datetime) -> dict:
        """Estado sem tocar no banco: a memória por cima do último completo (ou dos valores de um banco vazio)."""
        with self._known_levels():
            state = {**(self._last_state or self._empty_fields(now)), **self._memory_fields(now), **self._memory_runs(now),
                     "db_busy": self.db_quiet() or self._screen_trouble is Trouble.BUSY}
            if self.session_id is None:
                state["session_info"] = None
            return state

    @contextmanager
    def _known_levels(self) -> Iterator[None]:
        """O nível de cada mapa nas taxas (run_level.py) sem tocar no banco: as últimas células lidas mais as que o esperam.
        Sem estado completo nenhum, ou se algo mudou depois da leitura delas, nenhum mapa conta como firme."""
        levels, quality = self.tracker.levels, getattr(self, "quality", None)
        if quality is None:
            yield
            return
        before, (known, current) = levels.cells, quality.known_counts()
        cells = dict(known)
        for run in (late.back.run for late in self._late_reads if late.back is not None):
            key, pending = (run.started_at.isoformat(), run.seed), CellStatus.PENDING.value
            found = known.get(key, {})
            cells[key] = {**found, pending: found.get(pending, 0) + self._late_cells(key)}
        last = self._last_state
        levels.cells = lambda: cells
        levels.read = current and last is not None and (last["session_info"] or {}).get("id") == self.session_id
        try:
            yield
        finally:
            levels.cells, levels.read = before, True

    def _empty_fields(self, now: datetime) -> dict:
        """O que só o banco tem, como num banco vazio: o primeiro estado sai inteiro mesmo com ele travado."""
        started = self.tracker.session_started
        league = self.league.choice.id
        return {"profiles": [], "active_profile": None, "map_stock": None, "confidence": None,
                "notices": {"open": 0, "items": []},
                "session_info": {"id": self.session_id, "name": "", "open_mode": "ask", "open_recent": 0},
                "stats": {"pause_hideout": False, "session": session_stats(self.tracker, now, False),
                          "periods": period_stats([], [], False, now, started), "league": league, "leagues": []}}

    def _memory_fields(self, now: datetime) -> dict:
        tracker = self.tracker
        inventory = tracker.last_inventory
        unpriced = sum(stack.unpriced for stack in inventory.values()) if inventory is not None else 0
        has_value = inventory is not None and (not unpriced or unpriced < sum(stack.quantity for stack in inventory.values()))
        return {
            "type": "state",
            "location": tracker.location.value,
            "area": display_area(tracker.area),
            "price_source": self.community.mode,
            "prices": self.prices.status(),
            "league": self._league_state(),  # liga em uso, confirmada ou não (truediv/league.py)
            "session": tracker.session_stats(now),
            "baseline_read_at": baseline_read_at(tracker),
            "capture": self._visible_capture(now),
            **dict(zip(("free_cells", "free_cells_at"), free_cells_state(tracker))),
            "session_prompt": self.session_prompt,
            "session_resumed": self.session_resumed,
            "session_loot": self._session_loot(),
            "label_upload": self.label_upload_on,
            "inventory_value": value_of(inventory) if has_value else None,
            "inventory_unpriced": bool(unpriced),
            "exalted_per_divine": self.catalog.snapshot().exalted_per_divine,
            "divine_icon": self.payloads.icon("divine"),
            "message": self._message,
            "health": self._health_state(),
            "db_pending": len(self.__dict__.get("_unsaved") or ()) + len(self._late_reads),  # mapas e leituras por gravar
        }

    def _visible_capture(self, now: datetime) -> dict | None:
        """Mostra a base congelada no mapa e a leitura da volta ou a próxima base no Hideout."""
        tracker, capture = self.tracker, self.capture_status or {}
        location = tracker.location
        entering = location is Location.LOADING and tracker._heading is not None and is_map(tracker._heading[0])
        if tracker._in_map or entering:
            base_at = tracker.entry_base_at if tracker._in_map else tracker.baseline_at
            return capture_view.capture_state("map", tracker.since or now, base_at=base_at,
                                              reason=capture_view.NO_BASE if base_at is None else None)
        if location is Location.OTHER and is_map(tracker.area or ""):
            return capture_view.capture_state("map", tracker.since or now, reason=capture_view.NO_BASE)
        if tracker.pending:
            if capture.get("return_pending"):
                return capture
            return capture_view.capture_state("pending", tracker.since or now, return_pending=True)
        if location is not Location.HIDEOUT:
            return None
        if capture.get("phase") in {"reading", "waiting"}:
            return capture
        if capture.get("phase") == "pending" and not capture.get("return_pending"):
            pending = capture
        elif tracker.last_inventory_fresh:
            if capture.get("phase") in {"base", "done"}:
                return capture
            return capture_view.capture_state("base", tracker.last_inventory_at or now,
                                              items=len(tracker.last_inventory or {}), base_at=tracker.last_inventory_at)
        else:
            pending = capture_view.capture_state("pending", tracker.since or now, reason=capture_view.NO_BASE)
        return {**pending, "base_lost": True} if not tracker.last_inventory_fresh and tracker.last_inventory_at else pending

    def _known(self) -> tuple[dict, bool, bool]:
        """As células de cada mapa que a memória sabe; se o último estado é desta sessão; e se, além disso, nada foi
        gravado depois da leitura dele. Sem os dois (célula gravada que a tela ainda não leu, estado de outra sessão)
        não se sabe o que o banco tem dos mapas: nada é firme."""
        quality, last = getattr(self, "quality", None), self._last_state
        known, current = quality.known_counts() if quality is not None else ({}, True)
        same = last is not None and (last["session_info"] or {}).get("id") == self.session_id
        if last is None:  # sem estado completo nenhum, só o que este processo gravou desde a última leitura
            return quality.written() if quality is not None else {}, False, False
        return known, same, same and current

    def _memory_runs(self, now: datetime) -> dict:
        """Mapas da memória com a confiança refeita sem o banco: as células à vista são as últimas lidas mais as que
        esperam o banco (um mapa que não estava nele só tem estas). Sem o que confiar (`_known`), não se sabe o que o
        banco tem dos mapas (célula não lida, aviso dispensado): nada é firme, nem a sessão."""
        known_cells, same, current = self._known()
        blind = not current
        before = {_key(payload): payload for payload in (self._last_state or {}).get("runs") or []}

        def run(item: Run) -> dict:
            payload = self._run_payload(item, now)
            known = before.get(_key(payload)) or {}
            old = known.get("confidence") or {}
            cells = known_cells.get(_key(payload), {})
            pending = cells.get(CellStatus.PENDING.value, 0) + self._late_cells(_key(payload))
            dismissed = cells.get(CellStatus.DISMISSED.value, 0)
            manual = {_key(payload)} if old.get("manual_base") else set()
            counts = {CellStatus.PENDING: pending, CellStatus.DISMISSED: dismissed}
            sure = self._confidence(payload, manual, counts)
            if sure["level"] == Level.FIRM:
                firm.add(_key(payload))
            if blind and sure["level"] == Level.FIRM:
                sure = {**sure, "level": Level.APPROX.value}
            return {**payload, "confidence": sure, "unknown_pending": pending, "unidentified": known.get("unidentified", [])}

        tracker = self.tracker
        firm: set[tuple] = set()  # os mapas que seriam firmes com o que se sabe, antes do "~" do não confiar
        runs = [run(item) for item in reversed(tracker.runs[-30:])]
        return {"current": runs[0] if runs else None, "runs": runs, **self._memory_totals(runs, known_cells, same, blind, firm)}

    def _memory_totals(self, runs: list[dict], known_cells: dict, same: bool, blind: bool, firm: set[tuple]) -> dict:
        """O selo da sessão e as taxas dos períodos sem o banco. Os mapas da lista contam como estão nela. Para os
        anteriores, o selo guardado vale enquanto os dados dele baterem; na dúvida, o que era firme vira "~"."""
        tracker = self.tracker
        quality = getattr(self, "quality", None)
        kept = self.__dict__.setdefault("_confidence_cache", {}) if same else {}
        version = self._confidence_version() if same else ()
        doubt = blind or any(late.back is not None for late in self._late_reads)
        levels = {(payload["started_at"], payload["seed"]): payload["confidence"] for payload in runs}
        parts = []
        for run in tracker.runs:
            key = (run.started_at.isoformat(), run.seed)
            part, sure = levels.get(key), key in firm
            if part is None:  # fora da lista: como o último estado a deixou, ou o que a memória sabe dele
                old = kept.get(run.number)
                signature = self._confidence_signature(run, version) if same else None
                if old is not None and old[0] == signature:
                    part = old[1]
                else:
                    # A base manual é informativa no selo do mapa; combine só usa valores, motivos e nível.
                    part = self._confidence(self.payloads.run(run, 0.0, run is tracker.current), set(), known_cells.get(key, {}))
                    if not blind and signature is not None:
                        kept[run.number] = (signature, part)
                if part["level"] == Level.FIRM:
                    sure = True
                    part = {**part, "level": Level.APPROX.value} if blind else part
            waits = run is tracker.current and tracker.waiting
            level = Level.FIRM.value if sure else part["level"]
            # sem o que confiar, o mapa em espera ainda não entra no selo (o banco decide quando voltar)
            if not (waits and blind) and in_seal(RunState.WAITING if waits else RunState.CONFIRMED, level):
                parts.append(part)
        lost, cells = tracker.unreadable, quality.known_lost(self.session_id) if quality is not None else 0
        found = {"confidence": combine(parts, lost, cells) if parts or lost or cells else None}
        stats = (self._last_state or {}).get("stats")
        if stats and doubt:
            session = session_stats(tracker, datetime.now().astimezone(), stats["pause_hideout"])
            found["stats"] = {**stats, "session": session,
                              "periods": {name: _less_sure(period) for name, period in stats["periods"].items()}}
        return found

    def _health_state(self) -> dict:
        return {**self.health.payload(), "default_inventory_key": DEFAULT_INVENTORY_KEY,
                # leitor de únicos: ligado, ou o tipo do erro que o desligou (modelo corrompido; W6)
                "unique_reader": {"on": self.unique_reader is not None, "error": self.unique_reader_error},
                "catalog": self._catalog_state()}

    def _revelation(self, run: Run, loot: Inventory) -> dict:
        """Revelação do loot. A referência e a mediana vêm do banco e só servem à tela: sem o banco, ela sai sem
        elas e o loot já aplicado não se perde."""
        if not self.db_quiet():
            try:
                return super()._revelation(run, loot)
            except sqlite3.Error as error:
                self._db_failed("revelação do loot", error)
        return self.payloads.revelation(run, loot, 1.0, None)

    def _probe_write(self) -> bool:
        """Dá para gravar no banco agora? Um comando que grava pergunta antes de mexer em qualquer coisa: com o banco
        travado ele é recusado inteiro. Pede a trava exclusiva, a do fim da gravação: só a de escrita passaria com
        outro programa lendo, e o comando quebraria no meio. Livre, o que esperava o banco entra antes do comando."""
        db = self.store.db
        try:
            with self._db_time():
                if db.in_transaction:
                    db.commit()
                db.execute("BEGIN EXCLUSIVE")
                db.rollback()
        except sqlite3.Error as error:
            self._undo()
            if classify(error) is not Trouble.BUSY:
                return True  # não é trava: o próprio comando responde com o erro dele
            self.db_trouble(error)
            return False
        self._persist_waiting()
        return True
