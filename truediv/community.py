"""Community pricing in the app: quotes aggregated by the server and user suggestions.

The official quote (from poe.ninja/poe2scout, as returned by the reader) remains the anchor. In
"community" mode, use the server's `community_divine`, always within `BAND` of
this machine's official quote (this guard applies even if the server does not enforce its own).
An item with no official quote uses the community quote only when the server sets `only_source` and reports
the quorum of distinct networks (`networks`). An old payload without the field cannot determine prices.
The Divine is the unit of account and receives no votes. All network access stays here (the renderer does not talk to
the server). Identity is a randomly generated UUID v4 per installation, without personal data.
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
import logging
import math
from pathlib import Path
from queue import Empty, SimpleQueue
from sys import float_info
from threading import Thread
from typing import Callable
from urllib.parse import urlencode
import uuid

from . import quote_age
from .carried import Used
from .feed_http import ERRORS, get_json, post_json
from .feed_items import PriceItemIndex, item_id_is_valid
from .price_client import PolledFeed, _date, check_base_url, save_feed
from .quotes import SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY, SOURCE_NINJA
from .runs import Inventory, Stack
from .store import RunStore

from truediv.messages import MessageText, message_text, say
MODE_NINJA = "ninja"
MODE_COMMUNITY = "community"
MODES = (MODE_NINJA, MODE_COMMUNITY)
VOTE_KINDS = ("sold", "estimate")
MAX_PRICE_DIVINE = quote_age.MAX_UNIT_DIVINE  # Same upper limit as the server.
BAND = 1.5  # Same band as the server (community_prices.BAND) around the official quote.
ONLY_SOURCE_MIN_VOICES = 8  # Same quorum as the server for items without an official quote.
NON_VOTABLE = frozenset({"exchange:divine"})  # Unit of account: 1 Div is worth 1 Div.
MAX_ITEM_ID = 200
SETTING_MODE = "price_source"
SETTING_INSTALL_ID = "install_id"
COMMANDS = {"price_source", "suggest_price"}
_LOG = logging.getLogger(__name__)


class VoteError(ValueError):
    """Invalid suggestion. The message goes to the user."""


@dataclass(frozen=True)
class CommunityQuote:
    community_divine: float
    votes: int
    low: float | None
    high: float | None
    ninja_divine: float | None
    clamped: bool
    only_source: bool
    networks: int | None = None  # Distinct networks counted. None means a pre-F7 server.


def _positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= float_info.max:
        return None
    return float(value)


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_quotes(payload: dict) -> dict[str, CommunityQuote]:
    """Valid entries from the community prices.json. Malformed entries are skipped."""
    quotes = {}
    for item_id, row in payload["items"].items():
        if not item_id_is_valid(item_id) or not isinstance(row, dict):
            continue
        value, votes, networks = quote_age.price(row.get("community_divine")), row.get("votes"), row.get("networks")
        if not value or not _count(votes):
            continue
        quotes[item_id] = CommunityQuote(
            value, votes, _positive(row.get("low")), _positive(row.get("high")),
            _positive(row.get("ninja_divine")), row.get("clamped") is True, row.get("only_source") is True,
            networks if _count(networks) else None)
    return quotes


def server_ids(key: str, names: dict[str, str]) -> list[str]:
    """Server catalog IDs for an app key, most likely first.

    App currency: "chaos" → "exchange:chaos". Unique item or extra currency ("unique:Name",
    "tablet:Name") → feed IDs with that name, matching prefixes first."""
    if key.startswith("exchange:"):
        return [key]
    if ":" not in key:
        return [f"exchange:{key}"]
    prefix, name = key.split(":", 1)
    return sorted((i for i, n in names.items() if n == name), key=lambda i: (not i.startswith(prefix + ":"), i))


class Pricing:
    """Chooses each item's value for the current mode and describes both quotes.

    `names`: feed ID → name (uniques and extras), used to find the vote for an app key."""

    def __init__(self, mode: str = MODE_NINJA, names: Callable[[], dict[str, str]] = dict) -> None:
        self.mode = mode
        self.names = names
        self.quotes: dict[str, CommunityQuote] = {}
        self._by_key: dict[str, CommunityQuote] = {}  # App key → quote.
        self._ninja: dict[str, float] = {}  # poe.ninja value seen on the previous reading, per item.
        self._at: datetime | None = None  # Date of the community quotes. None means there is no date to check.
        # All three come from the provenance book (quote_book.QuoteBook.attach). Without it (tests, demo), use the reader's
        # value, and the stack carries only its value. `official` is the official value still in effect, based on
        # what the reader returned. `stamp` is the stack with its provenance (key, quantity, official value, value used, and source).
        # `current`: the current official quote for an item.
        self.official: Callable[[str, float], float] = lambda key, unit: unit
        self.stamp: Callable[[str, int, float, float, str], Stack] = (
            lambda key, quantity, ninja, value, source: Stack(quantity, value))
        self.current: Callable[[str], float | None] | None = None
        self.moment: Callable[[], datetime | None] = lambda: quote_age.now()  # Quote clock. None means it cannot be used.
        self._era = object()  # Current league. A stamp from another league is invalid.

    def set_quotes(self, quotes: dict[str, CommunityQuote], at: datetime | None = None) -> None:
        """`at`: date of the quotes. They expire after `quote_age.MAX_COMMUNITY_AGE`."""
        self.quotes, self._at, self._by_key = quotes, at, {}

    def forget(self) -> None:
        """Forgets values used in readings when switching leagues."""
        self._ninja.clear()
        self._era = object()

    @property
    def expired(self) -> bool:
        """The active community quotes have expired or are ahead of the clock."""
        return self._at is not None and not quote_age.counts(self._at, self.moment(), quote_age.MAX_COMMUNITY_AGE)

    def quote(self, key: str) -> CommunityQuote | None:
        if self.expired:
            return None
        if key not in self._by_key:
            ids = [i for i in server_ids(key, self._names()) if i not in NON_VOTABLE]
            found = [self.quotes[i] for i in ids if i in self.quotes]
            self._by_key[key] = max(found, key=lambda q: q.votes) if found else None
        return self._by_key[key]

    def _names(self) -> dict[str, str]:
        try:
            return self.names()
        except (RuntimeError, AttributeError):  # The catalog is still loading in a thread.
            return {}

    def choose(self, key: str, ninja: float) -> tuple[float, str]:
        quote = self.quote(key)
        if self.mode != MODE_COMMUNITY or quote is None:
            return ninja, SOURCE_NINJA
        if ninja > 0:  # Always stays within the band around this machine's official quote.
            return min(max(quote.community_divine, ninja / BAND), ninja * BAND), SOURCE_COMMUNITY
        if quote.only_source and quote.networks is not None and quote.networks >= ONLY_SOURCE_MIN_VOICES:
            return quote.community_divine, SOURCE_COMMUNITY_ONLY
        return ninja, SOURCE_NINJA

    def reprice(self, inventory: Inventory) -> Inventory:
        """Inventory with the value used and its provenance (source, quote date, Ex/Div rate).
        Keeps the poe.ninja quote so both can be displayed."""
        repriced = {}
        self._by_key = {}  # Names may have arrived since the last reading.
        for key, stack in inventory.items():
            unit = stack.value_divine_unit
            if isinstance(unit, Used):  # Piece carried over from the previous reading. It holds the value used instead of the official value.
                unit = unit.official if unit.era is self._era else float(unit)
            self._ninja[key] = ninja = self.official(key, unit)
            value, source = self.choose(key, ninja)
            found = self.stamp(key, stack.quantity, ninja, value, source)
            repriced[key] = replace(found, value_divine_unit=Used(found.value_divine_unit, ninja, self._era))
        return repriced

    def describe(self, key: str, unit: float) -> dict:
        """Pricing fields for a loot row: source, poe.ninja, and community quote with votes."""
        quote = self.quote(key)
        if self.current is not None:  # Use the current quote because the stored value (`unit`) and the last reading's value may have expired.
            ninja = self.current(key) or 0.0
        else:
            ninja = self._ninja.get(key, quote.ninja_divine if quote and quote.ninja_divine else unit)
        value, source = self.choose(key, ninja)
        if not math.isclose(unit, value):  # Read in another mode (history): the stored value is from poe.ninja.
            source = SOURCE_NINJA
        return {
            "source": source,
            "ninja_divine": ninja if ninja > 0 else None,
            "community_divine": quote.community_divine if quote else None,
            "votes": quote.votes if quote else 0,
        }


class CommunityPriceClient(PolledFeed):
    """Community prices.json for the current league, with an ETag, disk cache, and silent failures."""

    name = "Preço comunitário"
    max_bytes = 4 * 1024 * 1024
    quiet_statuses = frozenset({404, 503})  # League has no data or the feature is off. Keep using poe.ninja.

    def __init__(self, base_url: str, directory: Path, league: Callable[[], str] = lambda: "") -> None:
        super().__init__()
        base = check_base_url(base_url)
        self.base = base + "/community/v1"
        self._items = PriceItemIndex(base)
        self.directory = directory
        self.league = league
        self._etag_url: str | None = None

    def _url(self, league: str) -> str:
        return f"{self.base}/prices.json?" + urlencode({"league": league})

    def _path(self, league: str) -> Path:
        return self.directory / ".cache" / f"community-{sha256(self._url(league).encode()).hexdigest()}.json"

    @property
    def url(self) -> str:
        return self._url(self.league())

    @property
    def path(self) -> Path:
        return self._path(self.league())

    def sync(self) -> dict | None:
        league = self.league()  # The league can change mid-download. The URL, cache, and validation all use the requested league.
        if league in ("", "auto"):
            return None  # League is still unknown. Wait for the feed.
        url, path = self._url(league), self._path(league)
        if self._etag_url != url:  # The league changed. The other league's ETag does not apply.
            self.etag, self._etag_url = None, url
        payload, etag = get_json(url, self.max_bytes, etag=self.etag)
        if payload is None:
            return None  # 304: the cache remains valid.
        payload = self._validate(payload, league, download=True)
        save_feed(path, payload, etag)
        if self._etag_url == url:
            self.etag = etag
        return payload

    def cached(self) -> dict | None:
        if self.league() in ("", "auto"):
            return None
        self._etag_url = self.url
        return super().cached()

    def _validate(self, payload: dict, wanted: str | None = None, *, download: bool = False) -> dict:
        if payload["league"] != (wanted or self.league()):
            raise ValueError("Preço comunitário de outra liga")
        _date(payload["updated_at"])
        items = payload["items"]
        if not isinstance(items, dict):
            raise ValueError("Preço comunitário sem itens")
        ids = set(parse_quotes(payload))
        if download:
            ids -= self._items.unknown(ids - NON_VOTABLE)
        for item_id in items.keys() - ids:
            _LOG.warning("Cotação comunitária descartada para o item %.160r", item_id)
        if items and not ids - NON_VOTABLE:
            raise ValueError("Preço comunitário sem cotações válidas para itens votáveis")
        return {**payload, "items": {key: row for key, row in items.items() if key in ids}}


def install_id(store: RunStore) -> str:
    """Random UUID v4 for this installation, created once and saved in SQLite."""
    saved = store.setting(SETTING_INSTALL_ID)
    try:
        if saved and uuid.UUID(saved).version == 4:
            return str(uuid.UUID(saved))
    except ValueError:
        pass
    created = str(uuid.uuid4())
    store.set_setting(SETTING_INSTALL_ID, created)
    return created


def build_vote(install: str, league: str, item_id: object, price: object, kind: object) -> dict:
    """POST body (exactly the 5 contract fields), validated before any network access.
    `item_id` is already the server catalog ID (see `server_ids`)."""
    if not isinstance(item_id, str) or not item_id.strip() or len(item_id) > MAX_ITEM_ID:
        raise VoteError(message_text("engine.community.item_not_votable"))
    if item_id in NON_VOTABLE:
        raise VoteError(message_text("engine.community.divine_not_votable"))
    value = _positive(price)
    if value is None or value > MAX_PRICE_DIVINE:
        raise VoteError(message_text("engine.community.price_invalid", limit=MAX_PRICE_DIVINE))
    if kind not in VOTE_KINDS:
        raise VoteError(message_text("engine.community.vote_kind_invalid"))
    if not league or league == "auto" or len(league) > 100:
        raise VoteError(message_text("engine.community.league_unknown"))
    return {"install_id": install, "league": league, "item_id": item_id, "price_divine": round(value, 4),
            "kind": kind}


def vote_message(status: int, headers: dict[str, str]) -> tuple[bool, MessageText]:
    if status in (200, 201, 202):
        return True, message_text("engine.community.vote_sent")
    if status == 429:
        retry = next((v for k, v in headers.items() if k.lower() == "retry-after"), "")
        minutes = math.ceil(int(retry) / 60) if retry.isdigit() and int(retry) > 0 else 0
        text = (message_text("engine.community.rate_limited_wait", minutes=minutes) if minutes
                else message_text("engine.community.rate_limited"))
        return False, text
    if status == 400:
        return False, message_text("engine.community.vote_rejected")
    if status == 503:
        return False, message_text("engine.community.unavailable")
    return False, message_text("engine.community.vote_failed")


@dataclass
class CommunityDesk:
    """Configuration, quotes, and suggestion submission. The engine only forwards commands."""

    store: RunStore
    client: CommunityPriceClient | None
    league: Callable[[], str]
    names: Callable[[], dict[str, str]] = dict  # Feed ID → name (uniques and extras).
    post: Callable[[str, dict], tuple[int, dict[str, str]]] = post_json
    results: SimpleQueue = field(default_factory=SimpleQueue)

    def __post_init__(self) -> None:
        saved = self.store.setting(SETTING_MODE)
        self.pricing = Pricing(saved if saved in MODES else MODE_NINJA, self.names)
        self.reload()

    def reload(self) -> None:
        """Cached community pricing for the current league (at startup and when the player switches leagues).
        Prices from the previous league never carry over."""
        self.updated_at: str | None = None  # Date of the active community quote (ISO, with time zone).
        self.pricing.set_quotes({})
        self.pricing.forget()
        cached = self.client.cached() if self.client else None
        if cached:
            self._use(cached)

    def _use(self, payload: dict) -> None:
        self.pricing.set_quotes(parse_quotes(payload), _date(payload["updated_at"]))
        self.updated_at = payload["updated_at"]

    @property
    def mode(self) -> str:
        return self.pricing.mode

    def refresh(self) -> bool:
        """Replaces quotes if a new download arrived. The engine calls this only outside a map."""
        payload = self.client.take() if self.client else None
        if payload is None or payload["league"] != self.league():
            return False  # Discard when there is nothing new or the download was requested before the player switched leagues.
        try:
            self._use(payload)
        except ERRORS as error:
            _LOG.warning("Preço comunitário inválido (%s). Mantendo o anterior.", type(error).__name__)
            return False
        return True

    def handle(self, command: str, message: dict) -> dict:
        """Message for the overlay. A valid suggestion returns later through `drain`."""
        if command == "price_source":
            value = message.get("value")
            if value not in MODES:
                return {"type": "error", **say("engine.community.source_invalid")}
            self.store.set_setting(SETTING_MODE, value)
            self.pricing.mode = value
            text = say("engine.community.source_community") if value == MODE_COMMUNITY else say("engine.community.source_ninja")
            return {"type": "notice", **text}
        item_id = message.get("item_id")
        if self.client is None:
            return _vote_result(item_id, False, message_text("engine.community.disabled"))
        try:
            ids = server_ids(item_id, self.pricing._names()) if isinstance(item_id, str) and item_id else []
            vote = build_vote(install_id(self.store), self.league(), ids[0] if ids else None,
                              message.get("price"), message.get("kind"))
        except VoteError as error:
            return _vote_result(item_id, False, error.args[0])
        Thread(target=self._send, args=(vote, item_id), name="community-vote", daemon=True).start()
        return {"type": "notice", **say("engine.community.vote_sending")}

    def _send(self, vote: dict, item_id: str) -> None:
        ok, text = False, message_text("engine.community.vote_unexpected")  # The UI never waits.
        try:
            ok, text = vote_message(*self.post(f"{self.client.base}/votes", vote))
        except ERRORS as error:
            _LOG.warning("Envio da sugestão falhou (%s).", type(error).__name__)
            ok, text = False, message_text("engine.community.vote_offline")
        except Exception:  # noqa: BLE001 - Log the unexpected error with its stack trace (F8) and report the failure to the UI.
            _LOG.exception("Envio da sugestão falhou por erro inesperado.")
        finally:
            self.results.put(_vote_result(item_id, ok, text))

    def drain(self) -> list[dict]:
        found = []
        while True:
            try:
                found.append(self.results.get_nowait())
            except Empty:
                return found


def _vote_result(item_id: object, ok: bool, message: MessageText) -> dict:
    return {"type": "vote_result", "item_id": item_id if isinstance(item_id, str) else None, "ok": ok,
            **message.fields}
