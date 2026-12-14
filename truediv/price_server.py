"""Serves TrueDiv snapshots and refreshes the source in one worker."""

from hashlib import sha256
import json
from typing import Callable
import logging
import os
from pathlib import Path
import signal
from threading import TIMEOUT_MAX, Event, Thread
from time import monotonic
from urllib.parse import parse_qs

from . import app_version, community_prices, label_intake, net_guard
from .currency_exchange import CurrencyExchange
from .extra_catalog import fetch_repoe_uniques, load_extras, repoe_uniques
from .price_collector import PROBE_SECONDS, Collector
from .price_feed import MAX_LEAGUES, PoeNinja, _ERRORS, refresh
from .price_leagues import DEFAULT_GRACE_SECONDS, MAX_LISTED_IDS, league_key, read_index, read_index_health, valid_league
from .price_market import category_plan
from .price_storage import read_json
from .trade_static import TradeStatic

_REPOE_SECONDS = 24 * 3600  # Game data changes per patch. One query per day is enough.
# Memory limit per request (waitress defaults to a 1 GiB body). Intentionally generous so each route can
# reject oversized bodies with its own 400. This limit returns 413 only for extreme sizes. Waitress rejects at the
# exact limit and also counts chunk framing for chunked requests.
MAX_REQUEST_BODY = 4 * max(label_intake.MAX_BODY_BYTES, community_prices.MAX_BODY_BYTES)
MAX_REQUEST_HEADER = 64 * 1024
# Waitress options. `channel_timeout` keeps a slow body from holding the connection for 2 min.
# `clear_untrusted_proxy_headers=False`: by default waitress 3 strips X-Forwarded-For from anyone outside
# `trusted_proxy`, leaving nothing for TRUEDIV_PROXY_HOPS to read (everyone would get the proxy IP).
# `net_guard.client_ip` decides which entry to trust based on the proxy count.
SERVER_OPTIONS = {"threads": 4, "channel_timeout": 30, "clear_untrusted_proxy_headers": False,
                  "max_request_body_size": MAX_REQUEST_BODY, "max_request_header_size": MAX_REQUEST_HEADER}

_LOG = logging.getLogger(__name__)


def _listed_league(directory: Path, league: str) -> dict | None:
    return next((row for row in read_index(directory)["leagues"] if row["id"] == league), None)


def _waiting_body(row: dict) -> bytes:
    return json.dumps({
        "league": row["id"], "status": "waiting_for_data",
        "pending_categories": row["pending_categories"], "quotes": {},
    }, ensure_ascii=False).encode()


def application(directory: Path, diagnostics: Callable[[], dict] | None = None, community: Callable | None = None,
                exchange: Callable[[], dict] | None = None, labels: Callable | None = None, *,
                collector_alive: Callable[[], bool] | None = None, cycle_status: Callable[[], dict] | None = None):
    community = community or community_prices.disabled
    labels = labels or label_intake.disabled
    latest_app = app_version.release_version(app_version.APP_VERSION)

    def serve(environ, start_response):
        method = environ["REQUEST_METHOD"]
        path = environ["PATH_INFO"]
        if path.startswith("/community/"):
            return community(environ, start_response)
        if path == "/labels" or path.startswith("/labels/"):
            return labels(environ, start_response)
        if method not in {"GET", "HEAD"}:
            start_response("405 Method Not Allowed", [("Allow", "GET, HEAD")])
            return [b""]
        if path == "/health":
            alive = collector_alive is None or collector_alive()
            start_response("200 OK" if alive else "503 Service Unavailable", [("Content-Type", "text/plain")])
            return [b"ok\n" if alive else b"collector unavailable\n"] if method == "GET" else []
        if path == "/status.json" and (diagnostics is not None or collector_alive is not None):
            found = {"trade_static": diagnostics()} if diagnostics is not None else {}
            if exchange is not None:  # Shows whether Railway can download GGG's Currency Exchange.
                found["currency_exchange"] = exchange()
            if cycle_status is not None:
                found.update(cycle_status())
            if collector_alive is not None:
                found["collector_alive"] = collector_alive()
            body = json.dumps(found, ensure_ascii=False).encode()
            start_response("200 OK", [("Content-Type", "application/json; charset=utf-8"),
                                      ("Cache-Control", "no-store"), ("Content-Length", str(len(body)))])
            return [body] if method == "GET" else []
        if path not in {"/catalog.json", "/prices.json", "/leagues.json"}:
            start_response("404 Not Found", [])
            return [b""]

        target = directory / path[1:]
        leagues = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True).get("league", [])
        row = None
        cache_control = "public, max-age=300"
        try:
            if path == "/prices.json" and leagues:
                if len(leagues) == 1 and valid_league(leagues[0]):
                    row = _listed_league(directory, leagues[0])
                if row is None:
                    start_response("404 Not Found", [("Cache-Control", "no-store")])
                    return [b""]
                target = directory / "leagues" / f"{league_key(row['id'])}.json"
            if path == "/leagues.json":
                index, malformed = read_index_health(directory, require_file=True)
                if malformed and not index["leagues"]:
                    cache_control = "no-store"
                index["schema_version"] = 1
                if latest_app is not None:
                    index["latest_app"] = latest_app
                payload = json.dumps(index, ensure_ascii=False).encode()
            else:
                payload = target.read_bytes()
        except FileNotFoundError:
            cache_control = "no-store"
            if row is None or row.get("status") != "waiting_for_data":
                start_response("503 Service Unavailable", [("Cache-Control", cache_control)])
                return [b""]
            payload = _waiting_body(row)
        except OSError as error:
            _LOG.warning("Arquivo de preços indisponível (%s)", type(error).__name__)
            start_response("503 Service Unavailable", [("Cache-Control", "no-store")])
            return [b""]
        else:
            if row is not None and row.get("status") not in {"ok", "partial"}:
                snapshot = json.loads(payload)
                if "status" not in snapshot or snapshot["status"] == "ready":
                    # Files on a Railway volume can predate this response contract.
                    payload = json.dumps({**snapshot, "status": "ok"}, ensure_ascii=False).encode()
        etag = '"' + sha256(payload).hexdigest() + '"'
        headers = [("ETag", etag), ("Cache-Control", cache_control)]
        if environ.get("HTTP_IF_NONE_MATCH") == etag:
            start_response("304 Not Modified", headers)
            return []
        start_response("200 OK", [
            *headers, ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(payload))),
        ])
        return [payload] if method == "GET" else []

    return serve


class Extras:
    """Extra catalog (versioned file) and RePoE uniques absent from poe.ninja."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.repoe: dict | None = None
        self.fetched_at = -_REPOE_SECONDS

    def __call__(self) -> list[dict]:
        try:
            rows = load_extras()
        except (OSError, ValueError, KeyError, TypeError) as error:  # A malformed file does not stop collection.
            _LOG.error("extra_catalog.json inválido (%s): %s", type(error).__name__, error)
            rows = []
        if monotonic() - self.fetched_at >= _REPOE_SECONDS:
            try:
                self.repoe, self.fetched_at = fetch_repoe_uniques(), monotonic()
            except _ERRORS as error:  # Without RePoE, keep the last successful result.
                _LOG.warning("RePoE indisponível (%s)", type(error).__name__)
        if self.repoe:
            items = read_json(self.directory / "catalog.json", {"items": {}})["items"].values()
            known = {i["name"] for i in items if i.get("source") not in {"repoe", "manual"}}
            rows += repoe_uniques(self.repoe, known | {r["name"] for r in rows})
        return rows


def probe_leagues(source: PoeNinja, directory: Path) -> list[dict] | None:
    """Use the same eligible leagues as a full auto collection, reusing the probe response on a trigger."""
    listed = source.leagues(probe=True)
    index = read_index(directory)
    known = {row["id"] for row in index["leagues"]}
    previous_ids = index.get("listed_ids")
    if isinstance(previous_ids, list):
        known.update(league for league in previous_ids[:MAX_LISTED_IDS] if valid_league(league))
    if any(row["id"] not in known for row in listed[:MAX_LEAGUES]):
        return listed
    return None


def main() -> None:
    from waitress import create_server

    logging.basicConfig(level=logging.INFO)
    raw_directory = os.environ.get("TRUEDIV_DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or ".cache/prices"
    directory = Path(raw_directory)
    selection = os.environ.get("TRUEDIV_LEAGUE", "auto").strip()
    extra_categories = os.environ.get("TRUEDIV_PRICE_CATEGORIES", "")
    try:
        category_plan(extra_categories)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    try:
        interval = int(os.environ.get("TRUEDIV_REFRESH_SECONDS") or "3600")
        grace_seconds = int(os.environ.get("TRUEDIV_LEAGUE_GRACE_SECONDS", "").strip() or DEFAULT_GRACE_SECONDS)
        port = int(os.environ.get("PORT") or "8080")
    except ValueError:
        raise SystemExit("TRUEDIV_REFRESH_SECONDS, TRUEDIV_LEAGUE_GRACE_SECONDS e PORT exigem números inteiros.") from None
    user_agent = os.environ.get("TRUEDIV_USER_AGENT", "").strip() or app_version.USER_AGENT
    if not selection or not PROBE_SECONDS <= interval <= TIMEOUT_MAX or not 1 <= port <= 65535:
        raise SystemExit("Confira TRUEDIV_LEAGUE, TRUEDIV_REFRESH_SECONDS e PORT.")
    if grace_seconds < interval:
        raise SystemExit("TRUEDIV_LEAGUE_GRACE_SECONDS deve ser maior ou igual a TRUEDIV_REFRESH_SECONDS.")
    directory.mkdir(parents=True, exist_ok=True)
    proxy_hops = net_guard.load_proxy_hops(os.environ)
    salt = community_prices.load_salt(os.environ)
    community = community_prices.CommunityPrices(directory, salt, proxy_hops=proxy_hops) if salt else None
    labels = label_intake.LabelIntake(directory, salt, admin_token=label_intake.load_admin_token(os.environ),
                                      proxy_hops=proxy_hops) if salt else None
    collector = Collector(interval)
    source = PoeNinja(user_agent, observe_body_size=collector.observe_body_size)
    extras = Extras(directory)
    trade = TradeStatic(directory)  # Official GGG currency catalog: once per day and on league changes.
    exchange = CurrencyExchange(directory)  # Currency ranges: official Currency Exchange, once per hour.
    stop = Event()
    _LOG.info("Feed iniciado | seleção=%s | intervalo=%ss | porta=%s", selection, interval, port)

    def collect(listed):
        started = monotonic()
        _LOG.info("Coleta iniciada | seleção=%s", selection)
        result = refresh(source, selection, directory, extras(), trade, exchange, extra_categories=extra_categories,
                         listed=listed, grace_seconds=grace_seconds)
        if result.retry_error is not None:
            return result
        if result.changed and result.previous_league and result.previous_league != result.league:
            _LOG.info("Liga alterada | anterior=%s | atual=%s", result.previous_league, result.league)
        _LOG.info(
            "Coleta concluída | ligas=%s | sem coleta=%s | primeira=%s | status=%s | cotações=%s | itens=%s"
            " | snapshot=%s | duração=%.1fs",
            len(result.collected), ", ".join(result.failed) or "nenhuma", result.league,
            "atualizado" if result.changed else "sem mudanças",
            result.quote_count, result.item_count, result.fetched_at, monotonic() - started,
        )
        return result

    def run_collector():
        probe = (lambda: probe_leagues(source, directory)) if selection == "auto" else None
        try:
            collector.run(collect, stop.wait, probe)
        except BaseException:
            if stop.is_set():
                return
            _LOG.exception("Thread de coleta encerrou inesperadamente")
        else:
            if stop.is_set():
                return
            _LOG.error("Thread de coleta encerrou inesperadamente")
        # A thread's SystemExit would leave Waitress alive and prevent a platform restart.
        os._exit(1)

    def shutdown(_signum, _frame):
        stop.set()
        raise KeyboardInterrupt  # Waitress handles this in its own loop: stop the dispatcher and close sockets.

    worker = Thread(target=run_collector, daemon=True)
    app = application(directory, trade.status, community, exchange.status, labels,
                      collector_alive=lambda: worker.is_alive(), cycle_status=collector.status)
    http = create_server(app, host="0.0.0.0", port=port, **SERVER_OPTIONS)
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    worker.start()
    try:
        http.run()
    finally:
        stop.set()
        http.close()
        worker.join(timeout=10)
    _LOG.info("Encerrado")


if __name__ == "__main__":
    main()
