"""TrueDiv's single loop: log → runs, capture on return, and passive reading in the Hideout.

`python -m truediv.engine CLIENT_LOG --json` talks to the overlay over stdin/stdout,
one JSON message per line. Without `--json`, prints human-readable messages.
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
from truediv import community as community_prices, db_backup, db_recovery, dev_seed, engine_start, label_bridge, restore_stage, wire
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
from truediv.reading_records import PREVIEWS, ReadingRecords, developer_folder, ui_language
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
        """`store`: the already open database. If absent, opens `db`. If setup cannot finish, closes everything, including the database."""
        # Background threads keep the protocol's stdout clear by sending messages
        # through this queue for the main loop to log.
        self.background_logs = queue.SimpleQueue() if background_logs is None else background_logs
        route_logging(self.background_logs.put)  # Warnings from `logging` (feeds, threads) go to truediv.log.
        self.store = engine_start.open_store(db) if store is None else store
        self.opening = True  # If the database becomes locked now, the opener waits and rebuilds (engine_start).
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
        self.tail = ClientTail(client_log, live=True)
        self.health = Health(self.tail, offline)
        self.health.doctor.notify = self.log  # The player sees the reason once. After that it remains in the state.
        self.health.doctor.retract = self._take_back
        self._desktop = None
        self.out = out
        self.log_path = db.parent / "truediv.log"
        self.capture_log_path = db.parent / "capture_log.jsonl"  # One line per reading attempt.
        self.ui_language = ui_language(os.environ.get("TRUEDIV_UI_LANGUAGE"))
        self.reading_records = ReadingRecords(db.parent / PREVIEWS, developer_folder())
        developer = self.reading_records.developer
        self.developer_records_refused = developer is None and bool(os.environ.get("TRUEDIV_DEV_RECORDS", "").strip())
        if developer is not None:
            name = "".join(char for char in developer.name if char.isprintable())
            self.log(f"Developer mode recording readings in {name}", show=False)
        elif self.developer_records_refused:
            self.log("Developer mode folder refused: a separate local recording folder is required.", show=False)
        # Database locked by another program: each query waits at most this long instead of sqlite3's 5 s (A2).
        self.store.db.execute(f"PRAGMA busy_timeout = {DB_BUSY_MS}")
        # The active league comes from the database (the player's choice), and the catalog and quotes start in that league.
        # Offline mode (TRUEDIV_PRICE_FEED_URL=off): no price client, only the disk cache (`price_cache`).
        self.price_feed = price_feed
        saved_prices = self._open_league(cache, price_cache or price_feed, leagues, env_league)
        self.reader = InventoryReader(self.catalog)
        self.health.inventory_key = self.store.setting("inventory_key")
        self.quality = QualityStore(self.store.db)  # Readings and unrecognized cells (profit confidence).
        self.notices = NoticeDesk(self.store.db)  # Session inbox (W1).
        self.picks = UniquePicks(self.quality)  # Unidentified uniques and their selected names (v5).
        self.quality.prune(datetime.now().astimezone())
        self.recent_unknowns = RecentUnknowns()
        self.crops = db.parent / "unknown_cells"
        self.label_uploader = None  # Optional upload client, set up in main() when a server is configured.
        self.label_upload_on = self.store.setting("label_upload") == "on"
        self.emit = emit
        self.costs = CostDesk(self.store, self.catalog)
        self.stats = StatsDesk(self.store)
        self.payloads = Payloads(self.catalog)
        league = lambda: self.catalog.snapshot().league  # noqa: E731 - Use the feed's league here too.
        if community:
            community.league = league
        names = self._feed_names(uniques)
        self.community = community_prices.CommunityDesk(self.store, community, league, names)
        self.payloads.quote = self.community.pricing.describe
        self.ranges = QuoteRanges()  # Low/mid/high range for each item.
        # Provenance of each stack (price, source, date, rate) comes through `Pricing.reprice`, which every reading already calls.
        self.book = QuoteBook(self.catalog, names, self.payloads.name, self.ranges.describe,
                              lambda: self.community.updated_at, category=lambda key: self._feed_category(key, uniques))
        self.book.attach(self.community.pricing)
        if saved_prices:
            self.ranges.set_feed(saved_prices)
            self.book.set_feed(saved_prices)
        self.exchange = exchange
        if exchange:  # Currency Exchange on the PC only if the server did not provide currency ranges.
            exchange.needed, exchange.league = self.ranges.needed, league
            exchange.rate = lambda: self.catalog.snapshot().exalted_per_divine
        self.extra_arts = extra_arts  # Tablets, waystones, and gems from the feed (read on startup).
        self.gems = gems  # RePoE gem art: non-currency gems for the gem veto.
        self._init_money_art()
        self.unique_reader = self._unique_reader(uniques, models, saved_prices, cache)
        if self.unique_reader:  # Cached quotes for strategy tablets and waystones (N2).
            self.costs.extra_price = self._extra_price
        self.prices = PriceCycle(self.catalog, self.ranges, self.community, price_feed, community, exchange,
                                 self.log, self._update_unique_prices, cache_reader=self.price_cache)
        self.payloads.attach_price_reliability(
            self.store, lambda scope: self.book.effective_quote(scope[1], self.community.pricing) if league() == scope[0] else None)
        self._observe_price_reliability()
        self.tracker = RunTracker(self._map_cost, self._league_tag)
        self.history = HistoryCache(self.store, lambda record: self._with_quality(self.payloads.record(record)), lambda: (
            self.prices.version, self.community.mode, self.payloads.revision, len(names()), self.quality.version,
            self.payloads.reliability_revision))
        self.commands: queue.Queue[dict] = queue.Queue()
        self._passive = _Passive()
        self._backup_job = db_backup.DailyJob(self.store.db, db_backup.folder_for(self.store.path))
        self._message = WAITING_RETURN
        self._open_sessions()  # May replace the tracker with the maps from the resumed session.
        self._tag_session()
        self._apply_initial_location()
        self._restore_relog_capture()
        self.keep_first_state()

    def _feed_category(self, key: str, uniques: UniqueCatalog | None) -> str | None:
        for catalog in (self.extra_arts, uniques):
            item = catalog.items.get(key) if catalog is not None else None
            if item is not None and item.category:
                return item.category
        return None

    def _feed_names(self, uniques: UniqueCatalog | None) -> Callable[[], dict[str, str]]:
        """Feed ID → name for uniques and extras, mapping app keys to community prices."""
        # Called per loot item. Rebuild only when a catalog changes or grows (download threads).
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
        self.book.set_feed(prices)  # The provenance book and readers switch snapshots together.
        if self.unique_reader:
            self.unique_reader.update_prices(prices)

    def _observe_price_reliability(self) -> None:
        try:
            self.payloads.price_reliability.observe(self.catalog.snapshot().league, persist=not self.db_quiet())
        except sqlite3.Error as error:
            self.db_trouble(error)
            raise

    def _apply_initial_location(self) -> None:
        """Engine (re)started with the game already in an area. Inside the map of the open run, the
        current entry still has no baseline (the return is flagged and does not become loot or a stale-baseline reading). A map
        closed with the app continues if Client.txt shows the player is in it (RunTracker.replayed)."""
        watcher, times = self.tail.watcher, getattr(self.tail, "times", None)
        shift = self.tracker.clock_shift = times.shift if times is not None else timedelta(0)
        entries, since = getattr(watcher, "entries", ()), getattr(watcher, "first_at", None)
        if shift:  # The last map started before a clock jump. History goes on the map's timeline.
            entries, since = watcher.entries_in(shift, times.now()), min(since, since - shift) if since else None
        self.tracker.replayed(entries, since)
        now = times.now() if times is not None else datetime.now().astimezone()
        running = self.health.game_running
        instance = getattr(watcher, "instance", None)
        loaded_at = getattr(watcher, "loaded_at", None)
        if running is False and watcher.last_at is not None:
            run = self.tracker.current
            self.tracker.finish_replayed_map(now, watcher.last_at, instance if watcher.loaded else None, loaded_at)
            if run is not None:
                self.log("Processo do jogo já encerrado na abertura do motor.", show=False)
                self._persist()
            return
        if watcher.area and watcher.loaded:
            area, seed = watcher.area
            self.tracker.resume(area, seed, now, instance, loaded_at=loaded_at if running is True else None)

    def log(self, message: str, *, show: bool = True) -> None:
        if show and not isinstance(message, MessageText):
            raise TypeError("O log visível precisa de uma mensagem do catálogo.")
        at = datetime.now().astimezone()
        self._write_log(f"{at:%Y-%m-%d %H:%M:%S%z} {message}")
        if show:
            self._message = message
            self.emit({"type": "log", "at": at.isoformat(), **message.fields})

    def _take_back(self, text: str) -> None:
        """The reason has cleared. Remove its footer text and keep any newer message."""
        if self._message == text:
            self._message = WAITING_RETURN

    def _write_log(self, line: str) -> None:
        """History in data/truediv.log for understanding failed captures."""
        try:
            if self.log_path.exists() and self.log_path.stat().st_size > LOG_MAX_BYTES:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except OSError:
            return  # The log is diagnostic. Failure here cannot stop capture.

    def _flush_background_logs(self) -> None:
        while not self.background_logs.empty():
            self.log(self.background_logs.get_nowait(), show=False)

    def run(self, desktop: WindowsInventory) -> None:
        guard = self._engine_guard
        guard.run("pasta das capturas", lambda: self.out.mkdir(parents=True, exist_ok=True))
        guard.run("retenção das capturas", self._prune_captures)  # Default: keep everything.
        guard.run("exclusão de prévias pendentes", self._retry_preview_deletions)
        self._desktop = desktop
        self._apply_inventory_key()
        self._warn_reader_off()  # Unique reader disabled due to a corrupt model (engine_reading).
        self._warn_catalog()  # Item catalog missing or corrupt (engine_catalog).
        processed = None
        guard.run("estado da tela", lambda: self.publish(force=True))
        while True:
            if self._handle_commands():
                self._finish_focus_wait()
                self._flush_background_logs()  # Include the failure traceback for the last backup before closing.
                return
            guard.run("liga", self._league_tick)
            # F8: each return phase is guarded. Unexpected errors go to the log with tracebacks, and the engine continues.
            polled, self._spent_polled = self._spent_polled, self._db_spent
            arrival = guard.run("leitura do Client.txt", self.tail.poll)
            back = arrival is not None and arrival is not processed
            self._feed_log(save=not back)
            if guard.run("fim do processo do jogo", self._check_game_exit):
                processed, back = arrival, False
            if back:
                processed, self._spent_seen = arrival, polled  # The return was written after the previous log check.
                guard.run("captura da volta", self._arrival_guarded, arrival, desktop)
                guard.run("gravação da volta", self._persist)
            elif self._focus_wait is not None:  # Return waiting for the game to regain focus, including passive readings.
                guard.run("espera do foco", self._focus_tick, desktop)
            elif self.tracker.location is Location.HIDEOUT or self.tracker.relog_town:
                guard.run("leitura passiva", self._passive_check, desktop)
            guard.run("arte monetária", self._money_arts_tick)
            busy = self.tracker.location in {Location.MAP, Location.LOADING}
            guard.run("cópia diária do banco", self._daily_backup, busy or self._return_first())
            for result in guard.run("cotações", lambda: list(self.prices.tick(busy)), default=[]):
                self.emit(result)
            for result in guard.run("preço comunitário", lambda: list(self.community.drain()), default=[]):
                self.emit(result)
            guard.run("confirmações de preço", self._observe_price_reliability)
            guard.run("lista de cópias do banco", self._poll_backup_list)
            self._flush_background_logs()
            guard.run("verificação da tela", self.health.check_screen)
            guard.run("gravação pendente", self._retry_writes)
            if not busy and not self._return_first():
                guard.run("exclusão de prévias pendentes", self._retry_preview_deletions)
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
            print(wire.dumps(message), flush=True)  # Never Infinity/NaN. Electron would discard the line (C2).
        elif message["type"] == "log":
            print(f"[{datetime.now():%H:%M:%S}] {message['message']}", flush=True)

    install_thread_hook()  # A thread that dies due to an unexpected error leaves its traceback in the log (F8).
    lock = EngineLock()
    commands: queue.Queue[dict] = queue.Queue()
    running = False  # The loop has started. Errors from here on are beyond the "could not start" case.
    startup_problem = None
    try:
        if not lock.acquire():
            emit({"type": "log", **say("engine.startup.already_running")})
            return 1
        if args.json:  # Listen for the quit request right away, even while the database cannot open.
            threading.Thread(target=stdin_reader, args=(commands,), daemon=True).start()
        if restore_stage.clean(db_backup.folder_for(args.db)):
            emit({"type": "restore_interrupted"})
        # When running from the repository, fill in missing files in data/ before setting up the readers. The installed app skips this.
        seeded = dev_seed.complete(args.cache, lambda text: emit({"type": "log", **text.fields}))
        feed_url = os.environ.get("TRUEDIV_PRICE_FEED_URL", DEFAULT_URL).strip()
        # The league is the player's dashboard choice. The variable applies only until the player selects one.
        env_league = os.environ.get("TRUEDIV_PRICE_FEED_LEAGUE", "").strip()
        feeds = Feeds(feed_url, args.cache)
        gems = GemArtLibrary(args.cache)
        official = OfficialMoneyCatalog(args.cache)  # GGG trade2 static (feed_http User-Agent, with repository contact).

        copies: list[Path] = []
        background_logs: queue.SimpleQueue[str] = queue.SimpleQueue()
        route_logging(background_logs.put)  # Log database startup notices to truediv.log from the start.

        def build() -> "Engine | None":
            nonlocal startup_problem
            startup_problem = db_recovery.missing_problem(args.db)
            if startup_problem is not None:
                return None
            store, engine = engine_start.open_store(args.db, copies), None  # Wait here, before setting up the engine.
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
                read_attempts = 0  # If it is still unavailable, wait before repeating diagnostics.
                startup_problem = db_recovery.problem(args.db, verify_read=True)
            return startup_problem is not None

        engine = engine_start.open_when_possible(build, emit, commands, refuses=refuses)
        if engine is None:
            if startup_problem is not None:
                emit(startup_problem)
                return db_recovery.DB_PROBLEM_EXIT
            return 0  # The overlay closed while the database could not open. Nothing was read or written.
        engine.commands = commands
        closing = [("a lista de ligas e as cotações", feed.stop.set) for feed in (
            feeds.price_feed, feeds.leagues, feeds.uniques, feeds.extras, gems, feeds.community, feeds.exchange) if feed]
        if engine.label_uploader:
            closing.append(("o envio de recortes", engine.label_uploader.close))
        try:
            with WindowsInventory() as desktop:
                engine.log(message_text("engine.startup.reading", log_path=str(args.client_log),
                                        captures_path=str(args.out.resolve())))
                for message, show in seeded:  # After "Reading", which would overwrite the failure notice.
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
                    stop = daily_thread(engine._sync_money_art(official, args.cache), "Catálogo monetário oficial",
                                        engine.background_logs.put, retry_delays=(5 * 60, 15 * 60, 60 * 60))
                    closing.append(("o catálogo monetário", stop.set))
                running = True
                try:
                    engine.run(desktop)
                except Exception as error:
                    # Escaped the loop's safeguards. Save the traceback in truediv.log and tell the UI the engine will
                    # restart (Electron launches another one). The engine was already running, so the startup message does not apply.
                    engine.log(f"O motor parou por erro inesperado: {type(error).__name__}\n{stack(error)}", show=False)
                    emit({"type": "log", **say("engine.startup.restarting")})
                    raise
        finally:
            # `quit` already wrote everything. Close the database here, last, before the process dies.
            closing.append(("o banco", lambda: engine_start.close_store(engine.store)))
            engine_start.close_all(closing, lambda text: engine.log(text, show=False))
        return engine.exit_code  # RESTART_EXIT after restoring the database.
    except KeyboardInterrupt:
        return 0
    except (NewerSchemaError, sqlite3.DatabaseError, engine_start.MigrationBackupDamaged) as error:
        if startup_problem is None and held(error):  # The only exception is a reading already confirmed at startup.
            return DB_BUSY_EXIT  # Another program has it open. Electron waits and tries again.
        # F6: database does not open (corrupt or from a newer app). Exit without looping. Electron stops restarting on
        # DB_PROBLEM_EXIT and shows recovery instructions (db_recovery: restore the backup or start a new database).
        if isinstance(error, engine_start.MigrationBackupDamaged):
            found = db_recovery.migration_backup_problem(args.db)
        else:
            found = startup_problem or db_recovery.problem(args.db)
        if not running:
            engine_start.note(args.db, f"O motor não subiu: {type(error).__name__}\n{stack(error)}")
        if found is None:
            if unavailable(error):
                return DB_BUSY_EXIT  # Prevents writing without indicating corruption.
            raise  # Database opens. This is another error, so follow the normal path (traceback and restart).
        emit(found)
        emit({"type": "log", **{key: found[key] for key in ("code", "params", "message")}})
        return db_recovery.DB_PROBLEM_EXIT
    except Exception as error:
        if running:
            raise  # Already logged in truediv.log with the traceback. Electron restarts the engine.
        engine_start.failed(args.db, error, emit)
        if isinstance(error, (ScreenShotError, OSError, ValueError)):
            return 1
        raise
    finally:
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
