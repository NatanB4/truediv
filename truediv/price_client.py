"""Local cache of feed quotes, separate from the image catalog."""

from datetime import datetime
from hashlib import sha256
from itertools import count
import json
import logging
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit

from . import app_version, quote_age
from .catalog import _atomic_write
from .engine_guard import keep_running
from .feed_catalog import NO_QUOTE, REJECTED_QUOTE_IDS, FeedCatalog, ItemQuote, category_dates  # noqa: F401 (reexportados)
from .feed_http import ERRORS as _ERRORS, get_json
from .feed_items import PriceItemIndex, item_id_is_valid

DEFAULT_URL = "https://truediv-production.up.railway.app"
MAX_LEAGUE_NAME = 100
_MAX_BYTES = 8 * 1024 * 1024
_CHECK_SECONDS = 900
_LEAGUES_RETRY_SECONDS = 60  # Without the league list the player cannot choose a league, so retry without waiting 15 min.
UPDATED, UNCHANGED, FAILED = "updated", "unchanged", "failed"
AWAITING_SNAPSHOT = "awaiting_snapshot"
WAITING_FOR_DATA = "waiting_for_data"
PARTIAL = "partial"
_REPLY_ORDER = count(1)  # The price and index threads can receive answers on the same clock tick.
_LOG = logging.getLogger(__name__)


def _date(value: str) -> datetime:
    date = datetime.fromisoformat(value)
    if date.utcoffset() is None:
        raise ValueError("Cotação sem fuso horário")
    return date


def _quote_key_id(key: str) -> str | None:
    # The server uses [item_id, variant, corrupted] as a key. Old caches also accept opaque keys.
    if key.startswith("["):
        try:
            parts = json.loads(key)
        except (ValueError, RecursionError):
            return None
        key = parts[0] if isinstance(parts, list) and len(parts) == 3 else None
    return key if item_id_is_valid(key) else None


def save_feed(path: Path, payload: dict, etag: str | None) -> None:
    """On-disk feed cache: validated payload and its ETag."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps({"etag": etag, "payload": payload}, allow_nan=False).encode())


class PolledFeed:
    """Downloads JSON in a thread every 15 min, with ETag/304 support and disk caching.

    The subclass defines `url`, `path`, and `_validate`. Network failures only go in the log.
    The cache stays valid and the main loop switches prices when it chooses (`take`)."""

    name = "feed"
    max_bytes = _MAX_BYTES
    quiet_statuses: frozenset[int] = frozenset()  # Expected responses: low-profile logging without a warning.

    def __init__(self) -> None:
        self.updates: SimpleQueue[dict] = SimpleQueue()
        self.stop = Event()
        self.etag: str | None = None
        self.last_status: str | None = None  # Result of the last download (None: not attempted).
        self.recovery_pending = False  # The queue includes a download that followed a failed attempt.
        self._lock = Lock()  # Loop downloads and manual requests do not run together.

    @property
    def url(self) -> str:
        raise NotImplementedError

    @property
    def path(self) -> Path:
        raise NotImplementedError

    def _validate(self, payload: dict) -> dict:
        raise NotImplementedError

    def cached(self) -> dict | None:
        try:
            saved = json.loads(self.path.read_bytes())
            payload = self._validate(saved["payload"])
            self.etag = saved.get("etag") if isinstance(saved.get("etag"), str) else None
            return payload
        except FileNotFoundError:
            return None
        except _ERRORS:
            _LOG.warning("Cache do %s inválido. Usando o que já está carregado.", self.name)
            return None

    def sync(self) -> dict | None:
        path = self.path  # The URL can change (automatic league). Cache and ETag follow that same URL.
        payload, etag = get_json(self.url, self.max_bytes, etag=self.etag)
        if payload is None:
            return None  # 304: the cache remains valid.
        observed_order = next(_REPLY_ORDER)
        payload = self._validate(payload)
        save_feed(path, payload, etag)
        self.etag = etag
        return self._received(payload, observed_order)

    def _received(self, payload: dict, observed_order: int) -> dict:
        return payload

    def start(self) -> None:
        Thread(target=self._run, name=self.name, daemon=True).start()

    def _run(self) -> None:
        while not self.stop.is_set():
            keep_running(self.fetch, self.name)  # Unexpected error: log the traceback and keep the thread running (F8).
            self.stop.wait(self.pause())

    def pause(self) -> float:
        """Seconds until the next loop download."""
        return _CHECK_SECONDS

    def _request_identity(self) -> object:
        return None

    def _http_status(self, error: HTTPError) -> str:
        return UNCHANGED if error.code in self.quiet_statuses else FAILED

    def _payload_status(self, payload: dict) -> str:
        return UPDATED

    def fetch(self) -> str:
        """Downloads now and queues the new payload for `take`.

        Returns UPDATED, UNCHANGED (304 or an expected empty response), AWAITING_SNAPSHOT, or FAILED.
        Network failures only go to the log, and the cache remains valid."""
        with self._lock:
            target = self._request_identity()
            try:
                payload = self.sync()
            except HTTPError as error:
                status = self._http_status(error)
                _LOG.log(logging.WARNING if status == FAILED else logging.INFO,
                         "%s indisponível (HTTP %s). Mantendo o cache.", self.name, error.code)
            except _ERRORS as error:
                _LOG.warning("%s indisponível (%s). Mantendo o cache.", self.name, type(error).__name__)
                status = FAILED
            else:
                if target is not self._request_identity():
                    return UNCHANGED
                status = UNCHANGED if payload is None else self._payload_status(payload)
                if status == UPDATED and target is self._request_identity():
                    self.recovery_pending = self.last_status in (FAILED, AWAITING_SNAPSHOT) or (
                        self.recovery_pending and not self.updates.empty())
                    self.updates.put(payload)
            if target is not self._request_identity():
                return UNCHANGED
            self.last_status = status
            return status

    def take(self) -> dict | None:
        try:
            return self.updates.get_nowait()
        except Empty:
            return None


def check_base_url(base_url: str) -> str:
    url = urlsplit(base_url)
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        raise ValueError("Configure uma URL HTTPS válida para o feed")
    return base_url.rstrip("/")


def league_name(league: object) -> str:
    """Valid league name to request from the server. "auto" is not a league (no one chooses for the player)."""
    name = league.strip() if isinstance(league, str) else ""
    if not name or name == "auto" or len(name) > MAX_LEAGUE_NAME:
        raise ValueError("Informe o nome da liga")
    return name


def legacy_auto_snapshot(base_url: str, directory: Path) -> dict | None:
    """Snapshot cached by the old automatic mode (`/prices.json` without a league). The app used
    its quotes without saying which league they came from. Used to show the player the previously active league
    (and ask for confirmation) and keep its quotes until the first download by name."""
    try:
        key = sha256((check_base_url(base_url) + "/prices.json").encode()).hexdigest()
        payload = json.loads((directory / ".cache" / f"feed-{key}.json").read_bytes())["payload"]
        league_name(payload["league"])
        return payload
    except (FileNotFoundError, *_ERRORS):
        return None


class PriceFeedClient(PolledFeed):
    """Price snapshot for a league, always requested by name (`/prices.json?league=`)."""

    name = "Feed de preços"

    def __init__(self, base_url: str, league: str | None, directory: Path) -> None:
        """`league` None means no league yet (the engine sets it after opening the database). No download before that."""
        super().__init__()
        self.base = check_base_url(base_url)
        self._items = PriceItemIndex(self.base)
        self._directory = directory
        self._target: tuple[str, str, Path] | None = None
        self.first_snapshot_published: Callable[[str, int | None], bool] = lambda _league, _since: False
        self.waiting_order: int | None = None
        if league is not None:
            self.set_league(league)

    def set_league(self, league: str | None) -> None:
        """Changes the requested league. If a download for the previous league still arrives, the consumer discards it."""
        target = None
        if league is not None:
            league = league_name(league)
            url = self.base + "/prices.json?" + urlencode({"league": league})
            path = self._directory / ".cache" / f"feed-{sha256(url.encode()).hexdigest()}.json"
            target = (league, url, path)
        self._target = target  # One assignment so the download thread reads all three together.
        self.etag, self.last_status = None, None
        self.waiting_order = None
        self.recovery_pending = False
        while self.take() is not None:
            pass

    @property
    def league(self) -> str | None:
        return self._target[0] if self._target else None

    @property
    def url(self) -> str:
        return self._target[1]

    @property
    def path(self) -> Path:
        return self._target[2]

    def _request_identity(self) -> object:
        return self._target

    def _payload_status(self, payload: dict) -> str:
        return AWAITING_SNAPSHOT if payload.get("status") == WAITING_FOR_DATA else UPDATED

    def cached(self) -> dict | None:
        return super().cached() if self._target else None

    def accept(self, payload: dict | None) -> dict | None:
        """Snapshot from somewhere else (the old automatic mode's cache), if it belongs to the requested league and
        passes the same checks as a download. Otherwise, None."""
        try:
            return self._validate(payload) if payload and self._target else None
        except _ERRORS:
            return None

    def sync(self) -> dict | None:
        target = self._target
        if target is None:
            return None  # No league selected, so there is nothing to request.
        league, url, path = target  # The league can change mid-download.
        payload, etag = get_json(url, self.max_bytes, etag=self.etag)
        if payload is None:
            # A matching 304 revalidates the snapshot already loaded from disk. Keep its ranges and quote dates.
            return None
        observed_order = next(_REPLY_ORDER)
        payload = self._validate(payload, league, download=True)
        if payload.get("status") == WAITING_FOR_DATA:
            if self._target is target:
                self.waiting_order = observed_order
            return payload  # Preserve the last usable snapshot and its ETag.
        save_feed(path, payload, etag)
        if self._target is target:
            self.etag = etag
        return payload

    def _validate(self, payload: dict, wanted: str | None = None, *, download: bool = False) -> dict:
        league = payload["league"]
        if not isinstance(league, str) or league != (wanted or self.league):
            raise ValueError("Snapshot incompatível com a liga configurada")
        status = payload.get("status", "ok")
        pending = _pending_categories(payload, status)
        if status == WAITING_FOR_DATA:
            if not download or payload["quotes"] != {}:
                raise ValueError("Estado de coleta pendente inválido")
            return {"league": league, "status": status, "pending_categories": pending, "quotes": {}}
        version = payload["schema_version"]
        if type(version) is not int or version != 1:
            raise ValueError("Versão de snapshot desconhecida")
        if not isinstance(payload["source"], str):
            raise ValueError("Fonte de preços inválida")
        _date(payload["fetched_at"])
        if not quote_age.rate(payload["exalted_per_divine"]):
            raise ValueError("Taxa Exalted/Divine inválida")
        quotes = payload["quotes"]
        if not isinstance(quotes, dict) or not quotes:
            raise ValueError("Snapshot sem cotações")
        saved = payload.get(REJECTED_QUOTE_IDS, [])
        rejected = {key for key in saved if item_id_is_valid(key)} if not download and isinstance(saved, list) else set()
        valid = {}
        for key, row in quotes.items():
            item_id = row.get("item_id") if isinstance(row, dict) else None
            expected = _quote_key_id(key)
            if (item_id_is_valid(item_id) and (expected is None or item_id == expected)
                    and quote_age.parse(row.get("fetched_at")) is not None
                    and quote_age.price(row.get("value_divine"))):
                valid[key] = row
                continue
            if item_id is None:
                item_id = expected
            _LOG.warning("Cotação descartada para o item %.160r", item_id if isinstance(item_id, str) else key)
            if item_id_is_valid(item_id):
                rejected.add(item_id)
        if download:
            unknown = self._items.unknown({row["item_id"] for row in valid.values()} - quote_age.UNIT_IDS)
            for key, row in list(valid.items()):
                if row["item_id"] in unknown:
                    _LOG.warning("Cotação descartada para o item %.160r", row["item_id"])
                    rejected.add(row["item_id"])
                    del valid[key]
        if not any(row["item_id"] not in quote_age.UNIT_IDS for row in valid.values()):
            raise ValueError("Snapshot sem cotações válidas fora da Divine")
        clean = {**payload, "quotes": valid}
        if status == PARTIAL:
            clean["pending_categories"] = pending
        clean.pop(REJECTED_QUOTE_IDS, None)
        if rejected:
            clean[REJECTED_QUOTE_IDS] = sorted(rejected)
        return clean


def _pending_categories(payload: dict, status: object) -> list[str]:
    pending = payload.get("pending_categories", [])
    if (status not in ("ok", PARTIAL, WAITING_FOR_DATA) or not isinstance(pending, list) or len(pending) > 100
            or any(not isinstance(name, str) or not 1 <= len(name) <= 100 or not name.strip() or not name.isprintable()
                   for name in pending)
            or (status == "ok" and pending) or (status == PARTIAL and not pending)
            or (status == WAITING_FOR_DATA and "pending_categories" not in payload)):
        raise ValueError("Categorias pendentes ou estado do snapshot inválidos")
    return list(dict.fromkeys(pending))


class LeagueIndexClient(PolledFeed):
    """Server `leagues.json`: leagues with quotes, so the player can choose theirs.

    With an old server (404) or no collection yet (503), the app continues without the list or with the latest one
    from disk and says so. Without any list, the league cannot be chosen or confirmed."""

    name = "Lista de ligas"
    max_bytes = 256 * 1024
    quiet_statuses = frozenset({404, 503})
    MAX_ROWS = 50

    def __init__(self, base_url: str, directory: Path) -> None:
        super().__init__()
        self._url = check_base_url(base_url) + "/leagues.json"
        self._path = directory / ".cache" / f"leagues-{sha256(self._url.encode()).hexdigest()}.json"
        self.observed_order: int | None = None

    @property
    def url(self) -> str:
        return self._url

    @property
    def path(self) -> Path:
        return self._path

    def _received(self, payload: dict, observed_order: int) -> dict:
        # Keep the receipt order with each response. The main loop may process it much later.
        return {**payload, "_observed_order": observed_order}

    def take(self) -> dict | None:
        payload = super().take()
        if payload is not None:
            self.observed_order = payload.pop("_observed_order", None)
        return payload

    def pause(self) -> float:
        return _LEAGUES_RETRY_SECONDS if self.last_status == FAILED else _CHECK_SECONDS

    def _validate(self, payload: dict) -> dict:
        if payload["schema_version"] != 1 or not isinstance(payload["leagues"], list):
            raise ValueError("Lista de ligas em formato desconhecido")
        rows = []
        for row in payload["leagues"][:self.MAX_ROWS]:
            league, name, fetched = league_name(row["id"]), row.get("name"), row.get("fetched_at")
            if fetched is not None:
                _date(fetched)
            shown = name.strip()[:MAX_LEAGUE_NAME] if isinstance(name, str) and name.strip() else league
            rows.append({"id": league, "name": shown, "fetched_at": fetched})
        validated = {"schema_version": 1, "leagues": rows}
        if latest := app_version.release_version(payload.get("latest_app")):
            validated["latest_app"] = latest
        return validated
