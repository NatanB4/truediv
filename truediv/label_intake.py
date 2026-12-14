"""POST /labels: receives labeled crops (raw 64x64 RGB pixels) to improve the reader.

There is no image parser here. The body is a small JSON object with a closed schema, and the server
saves only the 12288 bytes of pixels to SQLite on the volume, using a name it generates (sha256).
It never stores IPs, only the HMAC of the installation ID. Reading (/labels/count and /labels/export)
requires `Authorization: Bearer` with `TRUEDIV_LABELS_ADMIN_TOKEN`.

Single-instance limit: hourly rate limits and daily network quotas are in memory.
The per-installation daily quota and global quotas are enforced in SQLite."""

import base64
from hashlib import sha256
import hmac
import json
import logging
from math import ceil
from pathlib import Path
import shutil
import sqlite3
from threading import Lock
import time
from typing import Callable, Mapping
from urllib.parse import parse_qs

from .community_prices import MIN_SALT_LENGTH
from .label_format import MAX_BODY_BYTES, UPLOAD_FIELDS, UUID4, InvalidLabel, check_label, label_id, slugify
from .net_guard import RateLimiter, client_ip, network_of

_LOG = logging.getLogger(__name__)

ADMIN_TOKEN_ENV = "TRUEDIV_LABELS_ADMIN_TOKEN"
MAX_LABELS = 50_000  # ~600 MB of pixels
DISK_LIMIT = 0.8  # Rejects new uploads above 80% volume usage.
INSTALL_DAY_LIMIT = 300
NETWORK_DAY_LIMIT = 300
NETWORK_INSTALLS_DAY = 5
GLOBAL_DAY_LIMIT = 2_000
INSTALL_HOUR_LIMIT, IP_HOUR_LIMIT, ADMIN_HOUR_LIMIT, HOUR = 120, 240, 60, 3600
DAY = 24 * 3600
EXPORT_DEFAULT, EXPORT_MAX = 500, 1000
_JSON = [("Content-Type", "application/json; charset=utf-8")]


def load_admin_token(environ: Mapping[str, str]) -> str | None:
    """Admin token or None (read access disabled), with a clear log message. Never prevents startup."""
    token = environ.get(ADMIN_TOKEN_ENV, "").strip()
    if not token:
        _LOG.warning("Leitura dos rótulos desligada: %s não configurado.", ADMIN_TOKEN_ENV)
        return None
    if len(token) < MIN_SALT_LENGTH:
        _LOG.error("Leitura dos rótulos desligada: %s precisa de pelo menos %s caracteres.",
                   ADMIN_TOKEN_ENV, MIN_SALT_LENGTH)
        return None
    return token


class LabelStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, check_same_thread=False, timeout=10, isolation_level=None)
        self.lock = Lock()
        with self.lock:
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA busy_timeout=10000")
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS labels (id TEXT PRIMARY KEY, voter TEXT NOT NULL,"
                " item_id TEXT NOT NULL, quantity INTEGER NOT NULL, catalog_version TEXT NOT NULL,"
                " resolution TEXT NOT NULL, source TEXT NOT NULL, pixels BLOB NOT NULL, created_at REAL NOT NULL)")
            self.connection.execute("CREATE INDEX IF NOT EXISTS labels_voter ON labels (voter, created_at)")

    def submit(self, key: str, voter: str, label: dict, pixels: bytes, now: float, day_start: int,
               *, install_limit: int, storage_limit: int, disk_full: Callable[[], bool]) -> tuple[int | None, bool]:
        """Return (retry seconds, inserted). None means storage is full, and zero means accepted."""
        with self.lock, self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            if self.connection.execute("SELECT COUNT(*) FROM labels WHERE voter = ? AND created_at >= ?",
                                       (voter, now - DAY)).fetchone()[0] >= install_limit:
                return DAY, False
            today = self.connection.execute("SELECT COUNT(*) FROM labels WHERE created_at >= ? AND created_at < ?",
                                            (day_start, day_start + DAY)).fetchone()[0]
            if today >= GLOBAL_DAY_LIMIT:
                return ceil(day_start + DAY - now), False
            if self.connection.execute("SELECT COUNT(*) FROM labels").fetchone()[0] >= storage_limit or disk_full():
                return None, False
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO labels (id, voter, item_id, quantity, catalog_version, resolution, source,"
                " pixels, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, voter, label["item_id"], label["quantity"], label["catalog_version"], label["resolution"],
                 label["source"], pixels, now))
            inserted = cursor.rowcount == 1
        # Only the transaction crossing the threshold emits a warning, including after restarts.
        if inserted and today * 5 <= GLOBAL_DAY_LIMIT * 4 < (today + 1) * 5:
            _LOG.warning("Rótulos acima de 80%% da cota diária global (%s/%s)", today + 1, GLOBAL_DAY_LIMIT)
        return 0, inserted

    def count(self) -> int:
        with self.lock:
            return self.connection.execute("SELECT COUNT(*) FROM labels").fetchone()[0]

    def export(self, after: int, limit: int) -> list[tuple]:
        with self.lock:
            return self.connection.execute(
                "SELECT rowid, id, item_id, quantity, catalog_version, resolution, source, pixels FROM labels"
                " WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, limit)).fetchall()

    def close(self) -> None:
        with self.lock:
            self.connection.close()


class LabelIntake:
    """WSGI handler for /labels*. Reads the feed catalog (catalog.json) only to verify item_id."""

    def __init__(self, directory: Path, salt: str, *, admin_token: str | None = None, proxy_hops: int = 0,
                 clock: Callable[[], float] = time.time, max_labels: int = MAX_LABELS,
                 install_day_limit: int = INSTALL_DAY_LIMIT,
                 disk_usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage) -> None:
        self.directory, self.salt, self.admin_token = directory, salt.encode(), (admin_token or "").encode()
        self.proxy_hops, self.clock, self.max_labels = proxy_hops, clock, max_labels
        self.install_day_limit, self.disk_usage = install_day_limit, disk_usage
        self.store = LabelStore(directory / "labels.sqlite3")
        self.by_install = RateLimiter(INSTALL_HOUR_LIMIT, HOUR, clock)
        self.by_ip = RateLimiter(IP_HOUR_LIMIT, HOUR, clock)
        self.admin_by_ip = RateLimiter(ADMIN_HOUR_LIMIT, HOUR, clock)
        self._day_lock = Lock()
        self._day_start: int | None = None
        self._network_day: dict[str, tuple[int, set[str]]] = {}
        self._slugs: tuple[int, frozenset[str]] | None = None

    def _voter(self, install_id: str) -> str:
        return hmac.new(self.salt, b"labels:" + install_id.encode(), sha256).hexdigest()

    def _known_slugs(self) -> frozenset[str]:
        """Accepted item IDs: IDs from the server catalog in slug form (ID, ID without prefix, and name)."""
        path = self.directory / "catalog.json"
        try:
            stamp = path.stat().st_mtime_ns
        except FileNotFoundError:
            return frozenset()
        if self._slugs is None or self._slugs[0] != stamp:
            items = json.loads(path.read_bytes()).get("items", {})
            found = set()
            for key, item in items.items():
                found |= {slugify(key), slugify(key.split(":", 1)[-1]), slugify(str(item.get("name", "")))}
            self._slugs = (stamp, frozenset(found - {""}))
        return self._slugs[1]

    def __call__(self, environ, start_response):
        try:
            return self._route(environ, start_response)
        except Exception:  # Unexpected error: generic 500, details only in the log (without the request body).
            _LOG.exception("Falha no envio de rótulos | rota=%s", environ.get("PATH_INFO"))
            return _reply(start_response, "500 Internal Server Error", {"error": "erro interno"})

    def _route(self, environ, start_response):
        method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]
        if path == "/labels":
            if method != "POST":
                return _reply(start_response, "405 Method Not Allowed", {"error": "método não permitido"},
                              [("Allow", "POST")])
            return self._submit(environ, start_response)
        if path in {"/labels/count", "/labels/export"}:
            if method != "GET":
                return _reply(start_response, "405 Method Not Allowed", {"error": "método não permitido"},
                              [("Allow", "GET")])
            return self._admin(environ, start_response, path)
        return _reply(start_response, "404 Not Found", {"error": "não encontrado"})

    def _limit(self, limiter: RateLimiter, network: str | None, start_response):
        """Rate-limit rejection by origin (IPv4 or IPv6 /64, as for votes), or None to proceed."""
        if network is None:  # Reject without a valid origin because there is nothing to rate-limit, as with votes.
            _LOG.warning("Pedido de rótulos sem endereço de origem válido. Confira TRUEDIV_PROXY_HOPS.")
            return _reply(start_response, "503 Service Unavailable", {"error": "indisponível"})
        wait = limiter.hit(network)
        return _too_many(start_response, wait) if wait else None

    def _submit(self, environ, start_response):
        network = network_of(client_ip(environ, self.proxy_hops))
        refused = self._limit(self.by_ip, network, start_response)
        if refused:
            return refused
        raw_length = environ.get("CONTENT_LENGTH") or ""
        if not raw_length.isdigit() or not 0 < int(raw_length) <= MAX_BODY_BYTES:  # Before reading the request body.
            return _invalid(start_response)
        try:
            data = self._parse(environ["wsgi.input"].read(int(raw_length)))
            install_id = data.pop("install_id")
            label, pixels = check_label(data)
            if label["item_id"] not in self._known_slugs():
                raise InvalidLabel("item_id fora do catálogo")
        except InvalidLabel as error:
            _LOG.info("Rótulo rejeitado | motivo=%s", error)
            return _invalid(start_response)
        voter = self._voter(install_id)
        wait = self.by_install.hit(voter)
        if wait:
            return _too_many(start_response, wait)
        key = label_id(label, pixels)
        with self._day_lock:
            now = self.clock()
            day_start = int(now // DAY) * DAY  # UTC midnight.
            if day_start != self._day_start:
                self._network_day.clear()
                self._day_start = day_start
            count, installs = self._network_day.get(network, (0, set()))
            if count >= NETWORK_DAY_LIMIT or (voter not in installs and len(installs) >= NETWORK_INSTALLS_DAY):
                return _too_many(start_response, ceil(day_start + DAY - now))
            wait, inserted = self.store.submit(key, voter, label, pixels, now, day_start,
                                               install_limit=self.install_day_limit, storage_limit=self.max_labels,
                                               disk_full=self._disk_full)
            if inserted:
                installs.add(voter)
                self._network_day[network] = (count + 1, installs)
        if wait is None:
            _LOG.warning("Rótulos recusados | cota global ou volume cheio")
            return _reply(start_response, "503 Service Unavailable", {"error": "indisponível"},
                          [("Retry-After", str(HOUR))])
        if wait:
            return _too_many(start_response, wait)
        return _reply(start_response, "202 Accepted", {"ok": True})

    @staticmethod
    def _parse(body: bytes) -> dict:
        # Flat schema: a single object with no lists. Reject deeply nested JSON before decoding.
        if body.count(b"{") != 1 or b"[" in body:
            raise InvalidLabel("estrutura")
        try:
            data = json.loads(body, parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            raise InvalidLabel("json") from error
        if not isinstance(data, dict) or set(data) != UPLOAD_FIELDS:
            raise InvalidLabel("campos")
        install_id = data["install_id"]
        if not isinstance(install_id, str) or not UUID4.match(install_id):
            raise InvalidLabel("install_id")
        return data

    def _disk_full(self) -> bool:
        total, used, _free = self.disk_usage(self.directory)
        return total > 0 and used / total > DISK_LIMIT

    def _admin(self, environ, start_response, path: str):
        if not self.admin_token:
            return _reply(start_response, "404 Not Found", {"error": "não encontrado"})
        refused = self._limit(self.admin_by_ip, network_of(client_ip(environ, self.proxy_hops)), start_response)
        if refused:
            return refused
        query = parse_qs(environ.get("QUERY_STRING", ""))
        if {"token", "access_token", "key", "authorization"} & {name.lower() for name in query}:
            return _invalid(start_response)  # A secret in the query leaks in logs, so do not even check for it there.
        header = environ.get("HTTP_AUTHORIZATION", "")
        given = header[7:].encode() if header.startswith("Bearer ") else b""
        if not hmac.compare_digest(given, self.admin_token):
            return _reply(start_response, "401 Unauthorized", {"error": "não autorizado"},
                          [("WWW-Authenticate", "Bearer")])
        if path == "/labels/count":
            return _reply(start_response, "200 OK", {"total": self.store.count()})
        after, limit = _int(query, "after", 0, 2**62), _int(query, "limit", EXPORT_DEFAULT, EXPORT_MAX)
        if after is None or limit is None or limit < 1:
            return _invalid(start_response)
        rows = self.store.export(after, limit)
        lines = [json.dumps({
            "id": key, "item_id": item, "quantity": quantity, "catalog_version": version, "resolution": resolution,
            "source": source, "pixels_b64": base64.b64encode(pixels).decode()}, separators=(",", ":")) + "\n"
            for _row, key, item, quantity, version, resolution, source, pixels in rows]
        body = "".join(lines).encode()
        start_response("200 OK", [("Content-Type", "application/x-ndjson"), ("Cache-Control", "no-store"),
                                  ("Content-Length", str(len(body))),
                                  ("X-Next-After", str(rows[-1][0] if rows else after))])
        return [body]


def _int(query: dict, name: str, default: int, ceiling: int) -> int | None:
    raw = query.get(name, [str(default)])[0]
    return min(int(raw), ceiling) if raw.isdigit() and len(raw) < 19 else None


def _reject_constant(_name: str):
    raise InvalidLabel("número não finito")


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
    """Used without the salt. Label uploads stay disabled and the feed keeps running."""
    return _reply(start_response, "503 Service Unavailable", {"error": "envio de rótulos desligado"})
