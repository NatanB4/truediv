"""Loop único do TrueDiv: log → runs, captura na volta e leitura passiva no Hideout.

`python -m truediv.engine CLIENT_LOG --json` fala com o overlay por stdin/stdout,
uma mensagem JSON por linha. Sem `--json`, imprime mensagens legíveis.
"""

import argparse
from datetime import datetime, timedelta
import os
from pathlib import Path
import queue
import sqlite3
import sys
import threading
import time
from typing import Callable

from mss.exception import ScreenShotError

from truediv.messages import MessageText, message_text, say
from truediv import community as community_prices, db_backup, db_recovery, dev_seed, engine_start, label_bridge, wire
from truediv.db_schema import NewerSchemaError
from truediv.engine_backups import BackgroundBackupMixin
from truediv.engine_capture import CaptureMixin, _Passive
from truediv.engine_catalog import CatalogMixin
from truediv.engine_commands import CommandsMixin
from truediv.engine_feeds import Feeds
from truediv.engine_guard import install_thread_hook, route_logging, stack
from truediv.engine_lock import EngineLock
from truediv.engine_loop import LoopMixin, daily_thread, stdin_reader
from truediv.engine_health import Health, InventoryKeyMixin
from truediv.engine_league import LeagueMixin
from truediv.engine_quality import QualityMixin
from truediv.engine_receipts import ReceiptMixin
from truediv.engine_notices import NoticesMixin
from truediv.notices import NoticeDesk
from truediv.engine_data import DataMixin
from truediv.engine_screen import DB_BUSY_MS, ScreenMixin
from truediv.engine_sessions import SessionsMixin
from truediv.history_cache import HistoryCache
from truediv.log_watcher import ClientTail
from truediv.cost_desk import CostDesk
from truediv.payloads import Payloads
from truediv.price_cycle import PriceCycle
from truediv.quality_store import QualityStore
from truediv.price_client import DEFAULT_URL, LeagueIndexClient, PriceFeedClient
from truediv.quote_book import QuoteBook
from truediv.engine_uniques import UniquesMixin
from truediv.unique_picks import UniquePicks
from truediv.quote_ranges import ExchangeFeed, QuoteRanges
from truediv.unique_catalog import UniqueCatalog
from truediv.extra_arts import ExtraArtCatalog
from truediv.gem_arts import GemArtLibrary
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.runs import Location, RunTracker
from truediv.stats import StatsDesk
from truediv.db_busy import DB_BUSY_EXIT, READ_ATTEMPTS, READ_ERRORS, held, unavailable
from truediv.store import RunStore
from truediv.unknown_cells import RecentUnknowns
from truediv.vision import InventoryReader
from truediv.windows_capture import WindowsInventory

POLL_SECONDS = 0.05
WAITING_RETURN = message_text("engine.capture.waiting_return")
LOG_MAX_BYTES = 1_000_000


class Engine(ScreenMixin, LoopMixin, InventoryKeyMixin, CommandsMixin, CaptureMixin, SessionsMixin, QualityMixin, ReceiptMixin,
             NoticesMixin, BackgroundBackupMixin, DataMixin, LeagueMixin, UniquesMixin, CatalogMixin):
    def __init__(self, client_log: Path, cache: Path, out: Path, db: Path, emit: Callable[[dict], None], *args,
                 store: RunStore | None = None, background_logs: queue.SimpleQueue | None = None, **kwargs) -> None:
        """`store`: o banco já aberto; sem ele, abre em `db`. Se não terminar de montar, fecha tudo, banco inclusive."""
        # Threads em segundo plano não escrevem no stdout do protocolo: mandam
        # a mensagem por esta fila, e o loop principal registra.
        self.background_logs = queue.SimpleQueue() if background_logs is None else background_logs
        route_logging(self.background_logs.put)  # avisos do `logging` (feeds, threads) vão para o truediv.log
        self.store = engine_start.open_store(db) if store is None else store
        self.opening = True  # banco que trava agora: quem abre espera e monta de novo (engine_start)
        try:
            self._assemble(client_log, cache, out, db, emit, *args, **kwargs)
            self.opening = False
        except BaseException:
            engine_start.discard(self, self.store)
            raise

    def _assemble(self, client_log: Path, cache: Path, out: Path, db: Path, emit: Callable[[dict], None],
                  price_feed: PriceFeedClient | None = None, uniques: UniqueCatalog | None = None,
                  models: Path | None = None, extra_arts: ExtraArtCatalog | None = None,
                  gems: GemArtLibrary | None = None, community: community_prices.CommunityPriceClient | None = None,
                  exchange: ExchangeFeed | None = None, price_cache: PriceFeedClient | None = None,
                  offline: bool = False, leagues: LeagueIndexClient | None = None, env_league: str = "") -> None:
        self.tail = ClientTail(client_log)
        self.health = Health(self.tail, offline)
        self.health.doctor.notify = self.log  # o motivo vai para o jogador uma vez; depois fica no estado
        self.health.doctor.retract = self._take_back
        self._desktop = None
        self.out = out
        self.log_path = db.parent / "truediv.log"
        self.capture_log_path = db.parent / "capture_log.jsonl"  # uma linha por tentativa de leitura
        # Banco travado por outro programa: cada consulta espera no máximo isto, não os 5 s do sqlite3 (A2).
        self.store.db.execute(f"PRAGMA busy_timeout = {DB_BUSY_MS}")
        # A liga em uso vem do banco (escolha do jogador): o catálogo e as cotações nascem nela.
        # Modo sem rede (TRUEDIV_PRICE_FEED_URL=off): sem cliente de preços, só o cache em disco (`price_cache`).
        self.price_feed = price_feed
        saved_prices = self._open_league(cache, price_cache or price_feed, leagues, env_league)
        self.reader = InventoryReader(self.catalog)
        self.health.inventory_key = self.store.setting("inventory_key")
        self.quality = QualityStore(self.store.db)  # leituras e células não reconhecidas (confiança do lucro)
        self.notices = NoticeDesk(self.store.db)  # caixa de avisos da sessão (W1)
        self.picks = UniquePicks(self.quality)  # únicos não identificados e o nome escolhido (v5)
        self.quality.prune(datetime.now().astimezone())
        self.recent_unknowns = RecentUnknowns()
        self.crops = db.parent / "unknown_cells"
        self.label_uploader = None  # cliente do envio opcional; montado no main() quando há servidor
        self.label_upload_on = self.store.setting("label_upload") == "on"
        self.emit = emit
        self.costs = CostDesk(self.store, self.catalog)
        self.stats = StatsDesk(self.store)
        self.payloads = Payloads(self.catalog)
        league = lambda: self.catalog.snapshot().league  # noqa: E731 - a liga do feed vale também aqui
        if community:
            community.league = league
        self.community = community_prices.CommunityDesk(self.store, community, league, self._feed_names(uniques))
        self.payloads.quote = self.community.pricing.describe
        self.ranges = QuoteRanges()  # faixa baixa/média/alta de cada item
        # Procedência de cada pilha (preço, fonte, data, taxa): entra por `Pricing.reprice`, que toda leitura já chama.
        self.book = QuoteBook(self.catalog, self._feed_names(uniques), self.payloads.name, self.ranges.describe,
                              lambda: self.community.updated_at)
        self.book.attach(self.community.pricing)
        if saved_prices:
            self.ranges.set_feed(saved_prices)
            self.book.set_feed(saved_prices)
        self.exchange = exchange
        if exchange:  # Currency Exchange no PC só se o servidor não trouxe a faixa das moedas
            exchange.needed, exchange.league = self.ranges.needed, league
            exchange.rate = lambda: self.catalog.snapshot().exalted_per_divine
        self.extra_arts = extra_arts  # tábuas, waystones e gemas do feed (lidas na partida)
        self.gems = gems  # artes de gema do RePoE: não monetárias, veto de gema
        self.unique_reader = self._unique_reader(uniques, models, saved_prices, cache)
        if self.unique_reader:  # cotação do cache dos tablets e waystones das estratégias (N2)
            self.costs.extra_price = self._extra_price
        self.prices = PriceCycle(self.catalog, self.ranges, self.community, price_feed, community, exchange,
                                 self.log, self._update_unique_prices, cache_reader=self.price_cache)
        self.tracker = RunTracker(self._map_cost, self._league_tag)
        names = self._feed_names(uniques)
        self.history = HistoryCache(self.store, lambda record: self._with_quality(self.payloads.record(record)), lambda: (
            self.prices.version, self.community.mode, self.payloads.revision, len(names()), self.quality.version))
        self.commands: queue.Queue[dict] = queue.Queue()
        self._passive = _Passive()
        self._backup_job = db_backup.DailyJob(self.store.db, db_backup.folder_for(self.store.path))
        self._message = WAITING_RETURN
        self._open_sessions()  # pode trocar o tracker pelos mapas da sessão continuada
        self._tag_session()
        self._apply_initial_location()
        self.keep_first_state()

    def _feed_names(self, uniques: UniqueCatalog | None) -> Callable[[], dict[str, str]]:
        """Id do feed → nome dos únicos e extras: liga as chaves do app ao preço comunitário."""
        # Chamado por item de loot: só remonta quando um catálogo troca ou cresce (threads de download).
        cache: dict[tuple, dict[str, str]] = {}

        def names() -> dict[str, str]:
            catalogs = [c.items for c in (uniques, self.extra_arts) if c is not None]
            key = tuple((id(items), len(items)) for items in catalogs)
            if key not in cache:
                cache.clear()
                cache[key] = {item.id: item.name for items in catalogs for item in list(items.values())}
            return cache[key]
        return names

    def _update_unique_prices(self, prices: dict) -> None:
        self.book.set_feed(prices)  # o livro de procedência e os leitores trocam de snapshot juntos
        if self.unique_reader:
            self.unique_reader.update_prices(prices)

    def _apply_initial_location(self) -> None:
        """Motor (re)iniciado com o jogo já numa área: dentro do mapa da run aberta, a entrada
        em andamento continua sem base (a volta fica marcada, não vira loot nem base velha). O mapa
        que fechou com o app continua se o Client.txt mostra o jogador nele (RunTracker.replayed)."""
        watcher, times = self.tail.watcher, getattr(self.tail, "times", None)
        shift = self.tracker.clock_shift = times.shift if times is not None else timedelta(0)
        entries, since = getattr(watcher, "entries", ()), getattr(watcher, "first_at", None)
        if shift:  # o último mapa começou antes de um salto do relógio: o histórico vai para a linha do tempo dele
            entries, since = watcher.entries_in(shift, times.now()), min(since, since - shift) if since else None
        self.tracker.replayed(entries, since)
        if watcher.area and watcher.loaded:
            area, seed = watcher.area
            self.tracker.resume(area, seed, datetime.now().astimezone() - shift, getattr(watcher, "instance", None))

    def log(self, message: str, *, show: bool = True) -> None:
        if show and not isinstance(message, MessageText):
            raise TypeError("O log visível precisa de uma mensagem do catálogo.")
        at = datetime.now().astimezone()
        self._write_log(f"{at:%Y-%m-%d %H:%M:%S%z} {message}")
        if show:
            self._message = message
            self.emit({"type": "log", "at": at.isoformat(), **message.fields})

    def _take_back(self, text: str) -> None:
        """O motivo acabou: o rodapé não segue com o texto dele (uma mensagem mais nova fica)."""
        if self._message == text:
            self._message = WAITING_RETURN

    def _write_log(self, line: str) -> None:
        """Histórico em data/truediv.log para entender capturas que falharam."""
        try:
            if self.log_path.exists() and self.log_path.stat().st_size > LOG_MAX_BYTES:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except OSError:
            return  # log é diagnóstico: falhar aqui não pode parar a captura

    def _flush_background_logs(self) -> None:
        while not self.background_logs.empty():
            self.log(self.background_logs.get_nowait(), show=False)

    def run(self, desktop: WindowsInventory) -> None:
        guard = self._engine_guard
        guard.run("pasta das capturas", lambda: self.out.mkdir(parents=True, exist_ok=True))
        guard.run("retenção das capturas", self._prune_captures)  # padrão: guardar tudo
        self._desktop = desktop
        self._apply_inventory_key()
        self._warn_reader_off()  # leitor de únicos desligado por modelo corrompido (engine_reading)
        self._warn_catalog()  # catálogo de itens ausente ou corrompido (engine_catalog)
        processed = None
        guard.run("estado da tela", lambda: self.publish(force=True))
        while True:
            if self._handle_commands():
                self._flush_background_logs()  # inclui a pilha de falhas na última cópia ao fechar
                return
            # F8: cada fase da volta é cercada; erro não previsto vai para o log com a pilha e o motor segue.
            polled, self._spent_polled = self._spent_polled, self._db_spent
            arrival = guard.run("leitura do Client.txt", self.tail.poll)
            back = arrival is not None and arrival is not processed
            self._feed_log(save=not back)
            if back:
                processed, self._spent_seen = arrival, polled  # a volta foi escrita depois da conferência anterior do log
                guard.run("captura da volta", self._arrival_guarded, arrival, desktop)
                guard.run("gravação da volta", self._persist)
            elif self._focus_wait is not None:  # volta esperando o foco do jogo (inclui a passiva)
                guard.run("espera do foco", self._focus_tick, desktop)
            elif self.tracker.location is Location.HIDEOUT:
                guard.run("leitura passiva", self._passive_check, desktop)
            busy = self.tracker.location in {Location.MAP, Location.LOADING}
            guard.run("cópia diária do banco", self._daily_backup, busy or self._return_first())
            for result in guard.run("cotações", lambda: list(self.prices.tick(busy)), default=[]):
                self.emit(result)
            guard.run("liga", self._league_tick)
            for result in guard.run("preço comunitário", lambda: list(self.community.drain()), default=[]):
                self.emit(result)
            guard.run("lista de cópias do banco", self._poll_backup_list)
            self._flush_background_logs()
            guard.run("verificação da tela", self.health.check_screen)
            guard.run("gravação pendente", self._retry_writes)
            guard.run("estado da tela", self.publish)
            time.sleep(POLL_SECONDS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client_log", type=Path, help="Caminho para logs/Client.txt")
    parser.add_argument("--cache", type=Path, default=Path("data/cache"))
    parser.add_argument("--out", type=Path, default=Path("data/web/live"))
    parser.add_argument("--db", type=Path, default=Path("data/truediv.db"))
    parser.add_argument("--json", action="store_true", help="Protocolo JSON por linha para o overlay")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    def emit(message: dict) -> None:
        if args.json:
            print(wire.dumps(message), flush=True)  # nunca Infinity/NaN: o Electron descartaria a linha (C2)
        elif message["type"] == "log":
            print(f"[{datetime.now():%H:%M:%S}] {message['message']}", flush=True)

    install_thread_hook()  # thread que morre por erro não previsto deixa a pilha no log (F8)
    lock = EngineLock()
    commands: queue.Queue[dict] = queue.Queue()
    running = False  # o laço já começou: erro daqui em diante não é "não foi possível iniciar"
    startup_problem = None
    try:
        if not lock.acquire():
            emit({"type": "log", **say("engine.startup.already_running")})
            return 1
        if args.json:  # desde já: o pedido de sair é ouvido mesmo enquanto o banco não abre
            threading.Thread(target=stdin_reader, args=(commands,), daemon=True).start()
        # Rodando do repositório, completa o que falta em data/ antes dos leitores (o app instalado não passa aqui).
        seeded = dev_seed.complete(args.cache, lambda text: emit({"type": "log", **text.fields}))
        feed_url = os.environ.get("TRUEDIV_PRICE_FEED_URL", DEFAULT_URL).strip()
        # A liga é a que o jogador escolhe na dashboard; a variável só vale enquanto ele não escolheu.
        env_league = os.environ.get("TRUEDIV_PRICE_FEED_LEAGUE", "").strip()
        feeds = Feeds(feed_url, args.cache)
        gems = GemArtLibrary(args.cache)
        official = OfficialMoneyCatalog(args.cache)  # trade2 static da GGG (User-Agent do feed_http, com o contato do repositório)

        copies: list[Path] = []
        background_logs: queue.SimpleQueue[str] = queue.SimpleQueue()
        route_logging(background_logs.put)  # desde já: o que a abertura do banco avisa também vai para o truediv.log

        def build() -> Engine:
            store, engine = engine_start.open_store(args.db, copies), None  # espera aqui, com o motor por montar
            try:
                engine = Engine(args.client_log, args.cache, args.out, args.db, emit, feeds.price_feed, feeds.uniques,
                                args.cache.parent / "models", feeds.extras, gems, feeds.community, feeds.exchange,
                                price_cache=feeds.price_cache, offline=feeds.offline, leagues=feeds.leagues,
                                env_league=env_league, store=store, background_logs=background_logs)
                engine.label_uploader = label_bridge.make_uploader(
                    feed_url, community_prices.install_id(engine.store), lambda: engine.label_upload_on)
                return engine
            except BaseException:
                engine_start.discard(engine, store)
                raise

        read_error, read_attempts = None, 0

        def refuses(error: BaseException) -> bool:
            nonlocal startup_problem, read_error, read_attempts
            name = getattr(error, "sqlite_errorname", None)
            if not isinstance(error, sqlite3.DatabaseError) or name not in READ_ERRORS:
                read_error, read_attempts = None, 0
                return unavailable(error) and not held(error) and db_recovery.problem(args.db) is not None

            read_attempts = read_attempts + 1 if read_error == name else 1
            read_error = name
            if read_attempts == READ_ATTEMPTS:
                read_attempts = 0  # se ainda estiver indisponível, espera antes de repetir o diagnóstico
                startup_problem = db_recovery.problem(args.db, verify_read=True)
            return startup_problem is not None

        engine = engine_start.open_when_possible(build, emit, commands, refuses=refuses)
        if engine is None:
            return 0  # o overlay fechou enquanto o banco não abria: nada foi lido nem gravado
        engine.commands = commands
        closing = [("a lista de ligas e as cotações", feed.stop.set) for feed in (
            feeds.price_feed, feeds.leagues, feeds.uniques, feeds.extras, gems, feeds.community, feeds.exchange) if feed]
        if engine.label_uploader:
            closing.append(("o envio de recortes", engine.label_uploader.close))
        try:
            with WindowsInventory() as desktop:
                engine.log(message_text("engine.startup.reading", log_path=str(args.client_log),
                                        captures_path=str(args.out.resolve())))
                for message, show in seeded:  # depois do "Lendo", que sobrescreveria o aviso de falha
                    engine.log(message, show=show)
                for feed in (feeds.price_feed, feeds.community, feeds.exchange):
                    if feed:
                        feed.start()
                if not feeds.offline:
                    feeds.leagues.start()
                    feeds.uniques.start(engine.background_logs.put)
                    feeds.extras.start(engine.background_logs.put)
                if feed_url != "off":
                    gems.start(engine.background_logs.put)
                    stop = daily_thread(official.sync, "Catálogo monetário oficial", engine.background_logs.put)
                    closing.append(("o catálogo monetário", stop.set))
                running = True
                try:
                    engine.run(desktop)
                except Exception as error:
                    # Escapou dos cercos do laço: a pilha fica no truediv.log e a tela diz que o motor vai
                    # reiniciar (o Electron sobe outro); não é a mensagem de partida, o motor já rodava.
                    engine.log(f"O motor parou por erro inesperado: {type(error).__name__}\n{stack(error)}", show=False)
                    emit({"type": "log", **say("engine.startup.restarting")})
                    raise
        finally:
            # Tudo já foi gravado no `quit`: o banco fecha aqui, por último, e não na morte do processo.
            closing.append(("o banco", lambda: engine_start.close_store(engine.store)))
            engine_start.close_all(closing, lambda text: engine.log(text, show=False))
        return engine.exit_code  # RESTART_EXIT depois de restaurar o banco
    except KeyboardInterrupt:
        return 0
    except (NewerSchemaError, sqlite3.DatabaseError) as error:
        if startup_problem is None and held(error):  # a única exceção é uma leitura já confirmada na partida
            return DB_BUSY_EXIT  # em uso por outro programa: o Electron espera e tenta de novo
        # F6: banco que não abre (corrompido ou de app mais novo). Sai sem laço: o Electron não reinicia com
        # DB_PROBLEM_EXIT e mostra a mensagem com a saída (db_recovery: restaurar a cópia ou banco novo).
        found = startup_problem or db_recovery.problem(args.db)
        if not running:
            engine_start.note(args.db, f"O motor não subiu: {type(error).__name__}\n{stack(error)}")
        if found is None:
            if unavailable(error):
                return DB_BUSY_EXIT  # não deixa gravar, e não está corrompido
            raise  # o banco abre: o erro é outro, segue o caminho de sempre (traceback e reinício)
        emit(found)
        emit({"type": "log", **{key: found[key] for key in ("code", "params", "message")}})
        return db_recovery.DB_PROBLEM_EXIT
    except Exception as error:
        if running:
            raise  # já registrado no truediv.log com a pilha; o Electron reinicia o motor
        engine_start.failed(args.db, error, emit)
        if isinstance(error, (ScreenShotError, OSError, ValueError)):
            return 1
        raise
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
