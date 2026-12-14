"""Community price votes: the official quote (poe.ninja/poe2scout snapshot) is the anchor.

The install id is a UUID the client invents, so it is not an identity: anyone can mint thousands.
What counts is the network origin of the vote (the client IP behind our proxy, IPv6 by /64), kept
only as an HMAC with the community salt. Per item, each network is one voice (its latest vote).
A price is published only with a quorum of distinct networks, after dropping voices outside the
band around the official quote and trimming at least one voice from each end.

Limits of a single instance: the hourly rate limiters live in memory (two or more replicas count
separately and a restart clears them). The daily caps are read from SQLite and survive restarts.
"""

from datetime import UTC, datetime
from hashlib import sha256
import hmac
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time
from typing import Callable, Mapping
from urllib.parse import parse_qs

from .net_guard import RateLimiter, client_ip, network_of
from .price_feed import league_key

_LOG = logging.getLogger(__name__)

SALT_ENV = "TRUEDIV_COMMUNITY_SALT"
MIN_SALT_LENGTH = 32
MAX_BODY_BYTES = 1024
MAX_PRICE = 100_000
MIN_VOICES = 5  # distinct networks for an item with an official quote
ONLY_SOURCE_MIN_VOICES = 8  # without an official quote the voices decide alone: stricter quorum
ONLY_SOURCE_MAX_DIVINE = 100.0  # without an official quote, voices above this are dropped
ONLY_SOURCE_MAX_SPREAD = 4.0  # without an official quote, p75 / p25 above this is no consensus
TRIM_FRACTION = 0.2  # and never less than one voice from each end
BAND = 1.5  # voices outside [official / BAND, official * BAND] are dropped before the quorum
VOTE_TTL_SECONDS = 14 * 24 * 3600
INSTALL_LIMIT, NETWORK_LIMIT, LIMIT_WINDOW = 30, 120, 3600  # per hour, in memory
DAY = 24 * 3600
INSTALL_DAY_LIMIT, NETWORK_DAY_LIMIT = 150, 300  # votes touched per day, in SQLite
NETWORK_INSTALLS_DAY = 5  # distinct installs one network may present per day, in SQLite
PRICES_CACHE_SECONDS = 60
NON_VOTABLE = frozenset({"exchange:divine"})  # the unit of account: 1 Div is 1 Div
KINDS = frozenset({"sold", "estimate"})
FIELDS = frozenset({"install_id", "league", "item_id", "price_divine", "kind"})
_UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_JSON = [("Content-Type", "application/json; charset=utf-8")]


class InvalidVote(ValueError):
    """Expected client error: becomes a generic 400."""


def load_salt(environ: Mapping[str, str]) -> str | None:
    """Return the salt, or None (feature off) with a clear log. Never stops the boot."""
    salt = environ.get(SALT_ENV, "").strip()
    if not salt:
        _LOG.warning("Preço comunitário desligado: %s não configurado.", SALT_ENV)
        return None
    if len(salt) < MIN_SALT_LENGTH:
        _LOG.error("Preço comunitário desligado: %s precisa de pelo menos %s caracteres.", SALT_ENV, MIN_SALT_LENGTH)
        return None
    return salt


def _percentile(values: list[float], fraction: float) -> float:
    position = (len(values) - 1) * fraction
    low = math.floor(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def aggregate(voices: list[float], official: float | None) -> dict | None:
    """One value per network. Drops voices outside the band, needs the quorum, trims and takes the median."""
    if official is not None and official > 0:
        floor, ceiling, need = official / BAND, official * BAND, MIN_VOICES
    else:
        official, floor, ceiling, need = None, 0.0, ONLY_SOURCE_MAX_DIVINE, ONLY_SOURCE_MIN_VOICES
    inside = sorted(v for v in voices if floor <= v <= ceiling)
    if len(inside) < need:
        return None
    cut = max(1, int(len(inside) * TRIM_FRACTION))
    kept = inside[cut:len(inside) - cut]
    median, low, high = (_percentile(kept, f) for f in (0.5, 0.25, 0.75))
    if official is None and high > low * ONLY_SOURCE_MAX_SPREAD:
        return None
    # Last guarantee, whatever changes above: the published value never leaves the band.
    median, low, high = (min(max(v, floor), ceiling) for v in (median, low, high))
    return {
        "community_divine": round(median, 6), "votes": len(inside), "networks": len(inside),
        "low": round(low, 6), "high": round(high, 6), "ninja_divine": official,
        "clamped": len(inside) < len(voices), "only_source": official is None,
    }


class VoteStore:
    """SQLite on the volume; one connection guarded by a lock (waitress uses threads)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, check_same_thread=False, timeout=10, isolation_level=None)
        self.lock = Lock()
        with self.lock:
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA busy_timeout=10000")
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS votes (league TEXT NOT NULL, item_id TEXT NOT NULL,"
                " voter TEXT NOT NULL, price_divine REAL NOT NULL, kind TEXT NOT NULL,"
                " created_at REAL NOT NULL, network TEXT, PRIMARY KEY (league, item_id, voter))")
            columns = {row[1] for row in self.connection.execute("PRAGMA table_info(votes)")}
            if "network" not in columns:  # volume from before F7: old votes keep NULL and never count
                self.connection.execute("ALTER TABLE votes ADD COLUMN network TEXT")
                _LOG.info("Votos comunitários migrados: coluna network criada; votos antigos não contam.")
            self.connection.execute("CREATE INDEX IF NOT EXISTS votes_age ON votes (league, created_at)")
            self.connection.execute("CREATE INDEX IF NOT EXISTS votes_voter ON votes (voter, created_at)")
            self.connection.execute("CREATE INDEX IF NOT EXISTS votes_network ON votes (network, created_at)")

    def record(self, vote: dict, voter: str, network: str, now: float) -> str | None:
        """Check the daily caps and save the vote in one step; return the refusal reason or None."""
        since = now - DAY
        with self.lock:
            run = self.connection.execute
            if run("SELECT COUNT(*) FROM votes WHERE voter = ? AND created_at >= ?",
                   (voter, since)).fetchone()[0] >= INSTALL_DAY_LIMIT:
                return "install_day"
            if run("SELECT COUNT(*) FROM votes WHERE network = ? AND created_at >= ?",
                   (network, since)).fetchone()[0] >= NETWORK_DAY_LIMIT:
                return "network_day"
            if run("SELECT COUNT(DISTINCT voter) FROM votes WHERE network = ? AND created_at >= ? AND voter <> ?",
                   (network, since, voter)).fetchone()[0] >= NETWORK_INSTALLS_DAY:
                return "network_installs"
            run("INSERT INTO votes (league, item_id, voter, network, price_divine, kind, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (league, item_id, voter) DO UPDATE SET"
                " network = excluded.network, price_divine = excluded.price_divine, kind = excluded.kind,"
                " created_at = excluded.created_at",
                (vote["league"], vote["item_id"], voter, network, vote["price_divine"], vote["kind"], now))
            run("DELETE FROM votes WHERE created_at < ?", (now - VOTE_TTL_SECONDS,))
            return None

    def recent(self, league: str, since: float) -> list[tuple[str, str, float, float]]:
        """Votes with a network origin, oldest first within each item."""
        with self.lock:
            return self.connection.execute(
                "SELECT item_id, network, price_divine, created_at FROM votes WHERE league = ?"
                " AND created_at >= ? AND network IS NOT NULL ORDER BY item_id, created_at, rowid",
                (league, since)).fetchall()

    def close(self) -> None:
        with self.lock:
            self.connection.close()


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")


def _reject_constant(_name: str):
    raise InvalidVote("non-finite number")


class CommunityPrices:
    """WSGI handler for /community/v1/*. Reads the catalog and snapshots of the feed directory."""

    def __init__(self, directory: Path, salt: str, *, proxy_hops: int = 0,
                 clock: Callable[[], float] = time.time) -> None:
        self.directory, self.salt, self.proxy_hops, self.clock = directory, salt.encode(), proxy_hops, clock
        self.store = VoteStore(directory / "community.sqlite3")
        self.by_install = RateLimiter(INSTALL_LIMIT, LIMIT_WINDOW, clock)
        self.by_network = RateLimiter(NETWORK_LIMIT, LIMIT_WINDOW, clock)
        self._files: dict[Path, tuple[int, dict | None]] = {}
        self._prices_cache: dict[str, tuple[float, bytes, str]] = {}
        self._prices_lock = Lock()

    def _json_file(self, path: Path) -> dict | None:
        """Cached read keyed by mtime; None when the file does not exist."""
        try:
            stamp = path.stat().st_mtime_ns
        except FileNotFoundError:
            return None
        cached = self._files.get(path)
        if cached is None or cached[0] != stamp:
            cached = (stamp, json.loads(path.read_bytes()))
            self._files[path] = cached
        return cached[1]

    def _snapshot(self, league: str) -> dict | None:
        return self._json_file(self.directory / "leagues" / f"{league_key(league)}.json")

    def _catalog_has(self, item_id: str) -> bool:
        catalog = self._json_file(self.directory / "catalog.json") or {}
        return item_id in catalog.get("items", {})

    def _hash(self, value: str) -> str:
        return hmac.new(self.salt, value.encode(), sha256).hexdigest()

    def parse_vote(self, body: bytes) -> dict:
        try:
            data = json.loads(body, parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError) as error:
            raise InvalidVote("malformed json") from error
        if not isinstance(data, dict) or set(data) != FIELDS:
            raise InvalidVote("fields")
        install_id, league, item_id = data["install_id"], data["league"], data["item_id"]
        price, kind = data["price_divine"], data["kind"]
        if not isinstance(install_id, str) or not _UUID4.match(install_id.lower()):
            raise InvalidVote("install_id")
        if not isinstance(league, str) or not league or len(league) > 100 or self._snapshot(league) is None:
            raise InvalidVote("league")
        if not isinstance(item_id, str) or not item_id or len(item_id) > 200 or item_id in NON_VOTABLE \
                or not self._catalog_has(item_id):
            raise InvalidVote("item_id")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) \
                or not 0 < price <= MAX_PRICE:
            raise InvalidVote("price_divine")
        if kind not in KINDS:
            raise InvalidVote("kind")
        return {"install_id": install_id.lower(), "league": league, "item_id": item_id,
                "price_divine": float(price), "kind": kind}

    def prices(self, league: str) -> dict | None:
        snapshot = self._snapshot(league)
        if snapshot is None:
            return None
        official: dict[str, float] = {}
        for quote in snapshot.get("quotes", {}).values():
            if quote.get("variant") is None and not quote.get("corrupted") and quote.get("source") != "manual":
                official[quote["item_id"]] = quote["value_divine"]
        latest: dict[str, dict[str, float]] = {}  # item → network → its newest price
        newest = 0.0
        for item_id, network, price, created_at in self.store.recent(league, self.clock() - VOTE_TTL_SECONDS):
            if item_id not in NON_VOTABLE:
                latest.setdefault(item_id, {})[network] = price
                newest = max(newest, created_at)
        items = {}
        for item_id, by_network in latest.items():
            row = aggregate(list(by_network.values()), official.get(item_id))
            if row is not None:
                items[item_id] = row
        updated = _iso(newest) if newest else snapshot.get("fetched_at") or _iso(0)
        return {"league": league, "updated_at": updated, "items": items}

    def __call__(self, environ, start_response):
        try:
            return self._route(environ, start_response)
        except Exception:  # anything unexpected: generic 500, details only in the log
            _LOG.exception("Falha no preço comunitário | rota=%s", environ.get("PATH_INFO"))
            return _reply(start_response, "500 Internal Server Error", {"error": "erro interno"})

    def _route(self, environ, start_response):
        method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]
        if path == "/community/v1/votes":
            if method != "POST":
                return _reply(start_response, "405 Method Not Allowed", {"error": "método não permitido"},
                              [("Allow", "POST")])
            return self._vote(environ, start_response)
        if path == "/community/v1/prices.json":
            if method not in {"GET", "HEAD"}:
                return _reply(start_response, "405 Method Not Allowed", {"error": "método não permitido"},
                              [("Allow", "GET, HEAD")])
            return self._prices(environ, start_response, method)
        return _reply(start_response, "404 Not Found", {"error": "não encontrado"})

    def _vote(self, environ, start_response):
        network = network_of(client_ip(environ, self.proxy_hops))
        if network is None:  # no usable origin: the vote would have no voice, so it is not taken
            _LOG.warning("Voto sem endereço de origem válido. Confira TRUEDIV_PROXY_HOPS.")
            return _reply(start_response, "503 Service Unavailable", {"error": "indisponível"})
        wait = self.by_network.hit(network)
        if wait:
            return _too_many(start_response, wait)
        raw_length = environ.get("CONTENT_LENGTH") or ""
        if not raw_length.isdigit() or not 0 < int(raw_length) <= MAX_BODY_BYTES:
            return _invalid(start_response)
        try:
            vote = self.parse_vote(environ["wsgi.input"].read(int(raw_length)))
        except InvalidVote as error:
            _LOG.info("Voto rejeitado | motivo=%s", error)
            return _invalid(start_response)
        voter = self._hash(vote["install_id"])  # same format as before F7: old rows of an install get replaced
        wait = self.by_install.hit(voter)
        if wait:
            return _too_many(start_response, wait)
        refused = self.store.record(vote, voter, self._hash("net:" + network), self.clock())
        if refused:
            _LOG.info("Voto recusado | motivo=%s", refused)
            return _too_many(start_response, LIMIT_WINDOW)
        with self._prices_lock:
            self._prices_cache.pop(vote["league"], None)
        return _reply(start_response, "202 Accepted", {"ok": True})

    def _prices_body(self, league: str) -> tuple[bytes, str] | None:
        with self._prices_lock:
            now = self.clock()
            cached = self._prices_cache.get(league)
            if cached is not None and now < cached[0]:
                return cached[1], cached[2]
            self._prices_cache = {key: entry for key, entry in self._prices_cache.items() if now < entry[0]}
            data = self.prices(league)
            if data is None:
                return None
            body = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
            etag = '"' + sha256(body).hexdigest() + '"'
            self._prices_cache[league] = (self.clock() + PRICES_CACHE_SECONDS, body, etag)
            return body, etag

    def _prices(self, environ, start_response, method):
        league = parse_qs(environ.get("QUERY_STRING", "")).get("league", [""])[0]
        if not league or len(league) > 100:
            return _invalid(start_response)
        cached = self._prices_body(league)
        if cached is None:
            return _reply(start_response, "404 Not Found", {"error": "liga desconhecida"})
        body, etag = cached
        headers = [("ETag", etag), ("Cache-Control", f"public, max-age={PRICES_CACHE_SECONDS}")]
        if environ.get("HTTP_IF_NONE_MATCH") == etag:
            start_response("304 Not Modified", headers)
            return []
        start_response("200 OK", [*headers, *_JSON, ("Content-Length", str(len(body)))])
        return [body] if method == "GET" else []


def _reply(start_response, status: str, payload: dict, extra: list | None = None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    start_response(status, [*_JSON, ("Cache-Control", "no-store"), ("Content-Length", str(len(body))),
                            *(extra or [])])
    return [body]


def _invalid(start_response):
    return _reply(start_response, "400 Bad Request", {"error": "pedido inválido"})


def _too_many(start_response, wait: int):
    return _reply(start_response, "429 Too Many Requests", {"error": "muitas requisições"},
                  [("Retry-After", str(wait))])


def disabled(_environ, start_response):
    """Handler used when the salt is missing: the feature is off, the feed keeps running."""
    return _reply(start_response, "503 Service Unavailable", {"error": "preço comunitário desligado"})
