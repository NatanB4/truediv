"""Comandos do overlay (stdin do motor): sessão, histórico, custos, preço comunitário e cotações."""

from contextlib import contextmanager
from datetime import datetime
import sqlite3

from truediv.messages import message_text, say
from truediv import community as community_prices
from truediv import command_input, coverage, map_drops, price_cycle, unreadable_runs
from truediv.costs import InvalidProfile
from truediv.engine_league import LEAGUE_COMMANDS
from truediv.engine_quality import QUALITY_COMMANDS, cell_reply_fields
from truediv.engine_receipts import RECEIPT_COMMANDS
from truediv.engine_backups import BACKUP_COMMANDS, backup_reply_fields
from truediv.engine_notices import NOTICE_COMMANDS
from truediv.engine_data import DATA_COMMANDS
from truediv.engine_guard import COMMAND_BUSY, COMMAND_FAILED, Guard, validation_message
from truediv.engine_sessions import SESSION_COMMANDS
from truediv.engine_uniques import UNIQUE_COMMANDS
from truediv.league import scope_name
from truediv.period_totals import PeriodTotalsMixin
from truediv.runs import Stack
from truediv.stats import period_starts
from truediv.store import ANY_LEAGUE

COST_COMMANDS = {"profile_save", "profile_delete", "profile_activate", "run_cost", "tablet_new", "tablet_restore"}
LOOT_COMMANDS = {"loot_exclude", "loot_restore"}  # "não foi drop" e o desfazer
# Só leem (ou só baixam preço): não precisam da trava de escrita do banco. Todo o resto grava.
READ_COMMANDS = {"state", "history", "stats", "catalog", "sessions", "run_check", "capture_health", "backups", "data_usage",
                 "support_preview", "support_bundle", "session_receipt", "session_csv", "session_forget_preview",
                 map_drops.COMMAND, price_cycle.COMMAND} | unreadable_runs.READ_COMMANDS


class CommandsMixin(PeriodTotalsMixin):
    """Parte do `Engine` que atende os comandos. Usa os atributos montados no `Engine`."""

    @property
    def _engine_guard(self) -> Guard:
        """O `Guard` do motor (F8); os motores de teste sem ele ganham um que usa o `log` e o `emit` deles."""
        guard = self.__dict__.get("guard")
        if guard is None:
            guard = self.__dict__["guard"] = Guard(lambda text: self.log(text, show=False),
                                                   lambda message: self.emit({"type": "error", **message.fields}))
        return guard

    def _handle_commands(self) -> bool:
        """Atende os comandos da fila; True quando o motor deve encerrar.

        Um comando que levanta erro não previsto não derruba o motor (F8): o tipo e a pilha vão para o
        truediv.log, a tela recebe um erro genérico e os comandos seguintes são atendidos."""
        while not self.commands.empty():
            message = self.commands.get_nowait()
            if not isinstance(message, dict):  # o overlay só manda objetos; qualquer outra coisa é ignorada
                self.log(f"Comando ignorado: não é um objeto ({type(message).__name__}).", show=False)
                continue
            command = message.get("cmd")
            if not isinstance(command, str):
                self.log("Comando ignorado: sem nome.", show=False)
                continue
            if command == "quit":
                self._quit()
                return True
            with self._answering(command[:40], message):
                if self._engine_guard.run(f"comando {command[:40]}", self._attend, command, message,
                                          message=COMMAND_FAILED, default=False, every=True, command=True):
                    return True
        return False

    @contextmanager
    def _answering(self, command: str, request: dict):
        """Enquanto o comando é atendido, todo `error` que sai leva `cmd`: a tela sabe de qual pedido ele é a resposta
        (um aviso do banco que sai no meio não é resposta de ninguém). Tela que não conhece o campo segue igual."""
        emit, own, guard = self.emit, "emit" in self.__dict__, self._engine_guard
        reply = backup_reply_fields(request) if command == "backup_now" else cell_reply_fields(command, request)

        def tagged(message: dict) -> None:
            emit({**message, "cmd": command, **reply} if message.get("type") == "error" and not guard.telling else message)

        self.emit = tagged
        try:
            yield
        finally:
            if own:
                self.emit = emit
            else:
                del self.emit

    def _attend(self, command: str, message: dict) -> bool:
        """Com o banco travado por outro programa, o comando que grava é recusado antes de mexer em qualquer coisa:
        um comando pela metade fecharia o mapa na memória sem gravar nada. Erro do banco desfaz a transação."""
        # A quantidade do rótulo tem validação própria e informa o teto ao usuário.
        fields = {key: value for key, value in message.items() if key != "quantity"} if command == "cell_label" else message
        if command_input.out_of_range(fields):  # B1 do QA do motor: inteiro acima do SQLite ou 1e999 é recusado limpo
            self.log(f"Comando {command[:40]} recusado: número fora da faixa.", show=False)
            self.emit({"type": "error", **command_input.OUT_OF_RANGE.fields})
            return False
        probe = getattr(self, "_probe_write", None)
        if probe is not None and command not in READ_COMMANDS and not probe():
            self.log(f"Comando {command[:40]} recusado: banco travado por outro programa.", show=False)
            self.emit({"type": "error", **COMMAND_BUSY.fields})
            return False
        try:
            return self._dispatch(command, message)
        except sqlite3.Error as error:
            undo, trouble = getattr(self, "_undo", None), getattr(self, "db_trouble", None)
            if undo is not None:
                undo()
            if trouble is not None:
                trouble(error)
            raise

    def _dispatch(self, command: str, message: dict) -> bool:
        """Um comando (menos o `quit`); True quando o motor deve encerrar (banco restaurado)."""
        if command in BACKUP_COMMANDS and self._backup_command(command, message):
            return True  # banco restaurado: o motor encerra sem gravar nada por cima
        if command == "reset":  # nome antigo de "Começar nova sessão": mesma sessão limpa
            command = "session_new"
        if command in SESSION_COMMANDS:
            self._session_command(command, message)
        if command in unreadable_runs.COMMANDS:
            unreadable_runs.attend(self, command, message, datetime.now().astimezone())
        if command == "state":
            self.publish(force=True)
        if command in ("history", map_drops.COMMAND) and not isinstance(message.get("range", ""), str):
            self.emit({"type": "error", **say("engine.command.period_invalid")})  # B1: lista ou objeto no lugar do nome
            return False
        if command == "history":
            self._history(message.get("range", "today"), message.get("session"))
        if command == "stats":
            self._stats(message.get("session"), message.get("league"))
        if command == map_drops.COMMAND:
            self._map_drops(message.get("range", "all"), message.get("session"), message.get("league"))
        if command in LEAGUE_COMMANDS:
            self._league_command(message)
        if command == "catalog":
            label = message.get("scope") == "label"  # conferência: catálogo ampliado
            self.emit({"type": "catalog", "items": self.payloads.catalog_items(label),
                       **({"scope": "label"} if label else {})})
        if command in COST_COMMANDS:
            self._cost_command(command, message)
        if command in LOOT_COMMANDS:
            self._loot_command(command, message)
        if command in UNIQUE_COMMANDS:  # nome do único não identificado escolhido na dashboard
            self._unique_command(command, message)
        if command in QUALITY_COMMANDS:
            self._quality_command(command, message)
        if command in NOTICE_COMMANDS:
            self._notice_command(command, message)
        if command in DATA_COMMANDS:
            self._data_command(command, message)
        if command in RECEIPT_COMMANDS:
            self._receipt_command(command, message)
        if command in community_prices.COMMANDS:
            self.emit(self.community.handle(command, message))
            self.publish(force=True)
        if command == "inventory_key_set":  # L1: tecla do inventário confirmada pelo jogador
            key, confirmed = message.get("key"), message.get("confirmed")
            if not (key is None or isinstance(key, str)) or not (confirmed is None or isinstance(confirmed, bool)):
                self.emit({"type": "error", **say("engine.capture.key_invalid")})  # M3: {"k": 1}, "yes"
                return False
            self.set_inventory_key(key, confirmed)
        if command == "set_pause_hideout":
            self._pause_hideout(message.get("on"))
        if command == price_cycle.COMMAND:
            self.emit(self.prices.request())
            self.publish(force=True)
        return False

    def _loot_command(self, command: str, message: dict) -> None:
        """Marca (ou desmarca) um item do loot de um mapa como "não foi drop".

        O loot lido continua gravado; a marca tira o item do lucro, das estatísticas e
        das leituras futuras daquele mapa. Run do tracker é gravada por ele; as outras,
        direto no banco."""
        started_at, seed, item_id = message.get("started_at"), message.get("seed"), message.get("item_id")
        if not (isinstance(started_at, str) and command_input.is_int(seed) and isinstance(item_id, str)):
            self.emit({"type": "error", **say("engine.loot.target_invalid")})
            return
        run = next((r for r in self.tracker.runs if r.started_at.isoformat() == started_at and r.seed == seed), None)
        found = (run.loot, run.excluded) if run else self.store.run_loot(started_at, seed)
        if found is None or item_id not in found[0]:
            self.emit({"type": "error", **say("engine.loot.item_missing")})
            return
        excluded = [key for key in found[1] if key != item_id]
        if command == "loot_exclude":
            excluded.append(item_id)
        if run:
            before, run.excluded = run.excluded, excluded
            try:
                self.store.save(run, self.session_id)
            except BaseException:  # nada foi gravado: o mapa na memória também volta ao que era
                run.excluded = before
                raise
            self.tracker.version += 1
        else:
            self.store.set_excluded(started_at, seed, excluded)
        self.stats.invalidate()  # o lucro do mapa mudou; o histórico refaz a run sozinho (linha mudou)
        name = self.payloads.items({item_id: Stack(1, 0.0)})[0]["name"]
        if command == "loot_exclude":
            self.emit({"type": "notice", "item_id": item_id, **say("engine.loot.excluded", name=name),
                       "undo": {"cmd": "loot_restore", "started_at": started_at, "seed": seed, "item_id": item_id}})
        else:
            self.emit({"type": "notice", "item_id": item_id, **say("engine.loot.restored", name=name)})
        self.publish(force=True)

    def _cost_command(self, command: str, message: dict) -> None:
        try:
            notice = self.costs.handle(command, message, self.tracker)
        except InvalidProfile as error:
            # Erro de validação é esperado e vai para o usuário; o resto não chega aqui cru.
            self.emit({"type": "error", **error.args[0].fields})
            return
        undo, self.costs.undo = self.costs.undo, None
        self.emit({"type": "notice", **notice.fields, **({"undo": undo} if undo else {})})
        self.stats.invalidate()  # o custo de uma run fechada pode ter mudado
        self.tracker.version += 1
        self.publish(force=True)

    def _pause_hideout(self, on: object) -> None:
        try:
            notice = self.stats.set_pause_hideout(on)
        except ValueError as error:
            text = validation_message(error, message_text("engine.stats.pause_failed"), self.log)
            self.emit({"type": "error", **text.fields})
            return
        self.emit({"type": "notice", **notice.fields})
        self.publish(force=True)

    def _scope(self, session: object) -> int | None:
        """`session` do pedido → id da sessão; "all" = todas; sem valor ou inválido = a ativa."""
        if session == "all":
            return None
        return command_input.strict_id(session) or self.session_id

    def _history(self, period: str, session: object = None) -> None:
        now = datetime.now().astimezone()
        since = period_starts(now).get(period)
        scope = self._scope(session)
        start = since.isoformat() if since else None
        # `runs` e `total`: a lista traz só os mapas mais recentes; acima do limite, a dashboard avisa. Os números da
        # tela contam todos os mapas do período: `totals` e `older` (truediv/period_totals.py).
        self.emit({"type": "history", "range": period, "session": "all" if scope is None else scope,
                   **self._history_page(start, scope, now)})

    def _history_runs(self, since: str | None, scope: int | None) -> list[dict]:
        """Todos os mapas gravados como payload, sem o teto da lista (recibo e CSV)."""
        return self._live_runs(self.history.runs(since, scope), datetime.now().astimezone())

    def _live_runs(self, runs: list[dict], now: datetime) -> list[dict]:
        """O mapa aberto da sessão ativa vem do banco sem fim e com o tempo da última gravação: quem sabe o
        tempo dele e se está aguardando, parcial ou confirmado é o tracker (a mesma regra do `state.current`)."""
        current = self.tracker.current
        if current is None:
            return runs
        key = (current.started_at.isoformat(), current.seed)
        state = coverage.run_state(current.missing_segments, closed=False, live=True, waiting=self.tracker.waiting)
        seconds = self.tracker.map_seconds_now(now)
        return [self._live_record(run, state, seconds) if (run["started_at"], run["seed"]) == key else run for run in runs]

    def _live_record(self, record: dict, state: coverage.RunState, seconds: float) -> dict:
        """O mapa aberto com o estado e o tempo do tracker e a confiança que segue esse estado (QualityMixin)."""
        live = {**record, "state": state.value, "seconds": seconds}
        confidence = getattr(self, "_confidence", None)
        return {**live, "confidence": confidence(live)} if confidence is not None and "confidence" in live else live

    def _league_scope(self, league: object) -> object:
        """`league` do pedido → filtro do banco: sem valor = a liga em uso (truediv/league.py)."""
        desk = getattr(self, "league", None)
        return desk.scope(league) if desk is not None else ANY_LEAGUE

    def _stats(self, session: object, league: object = None) -> None:
        """Estatísticas por período de outra sessão (ou de todas) e de uma liga; as da ativa vão no `state`."""
        scope = self._scope(session)
        wanted = self._league_scope(league)
        now = datetime.now().astimezone()
        periods = self.stats.periods(scope, self.tracker, now, scope == self.session_id, league=wanted)
        self.emit({"type": "stats", "session": "all" if scope is None else scope, "periods": periods,
                   "league": scope_name(wanted), "leagues": self.stats.leagues(scope, self.tracker)})

    def _map_drops(self, period: str, session: object, league: object = None) -> None:
        """O que cada mapa dá (F6), da sessão, do período e da liga pedidos."""
        since = period_starts(datetime.now().astimezone()).get(period)
        scope = self._scope(session)
        wanted = self._league_scope(league)
        start, run = since.isoformat() if since else None, self.tracker.current
        maps = map_drops.map_drops(self.store, self.payloads.items, start, scope, wanted)
        # `outside`: quantos mapas ficaram de fora da tabela, e por quê (a tabela vazia não diz "nenhum mapa fechado").
        outside = map_drops.left_out(self.store, start, scope, wanted,
                                     (run.started_at.isoformat(), run.seed) if run else None)
        self.emit({"type": map_drops.COMMAND, "range": period, "session": "all" if scope is None else scope,
                   "league": scope_name(wanted), "maps": maps, "outside": outside})
