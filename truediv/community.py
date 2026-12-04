"""Preço comunitário no app: cotações agregadas pelo servidor e sugestões dos usuários.

A cotação oficial (poe.ninja/poe2scout, a que o leitor deu) continua sendo a âncora. No modo
"community", o valor usado é o `community_divine` do servidor, mas nunca fora da faixa de `BAND`
em volta da cotação oficial desta máquina (a trava vale mesmo se o servidor não aplicar a dele).
Item sem cotação oficial usa o comunitário só quando o servidor marca `only_source` e informa
o quórum de redes distintas (`networks`); payload antigo, sem esse campo, não decide preço.
A Divine é a unidade e não recebe voto. Toda a rede fica aqui (renderer não fala com o
servidor). A identidade é um UUID v4 aleatório por instalação, sem dado pessoal.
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
MAX_PRICE_DIVINE = quote_age.MAX_UNIT_DIVINE  # mesmo teto do servidor
BAND = 1.5  # mesma faixa do servidor (community_prices.BAND) em volta da cotação oficial
ONLY_SOURCE_MIN_VOICES = 8  # mesmo quórum do servidor para item sem cotação oficial
NON_VOTABLE = frozenset({"exchange:divine"})  # a unidade de preço: 1 Div vale 1 Div
MAX_ITEM_ID = 200
SETTING_MODE = "price_source"
SETTING_INSTALL_ID = "install_id"
COMMANDS = {"price_source", "suggest_price"}
_LOG = logging.getLogger(__name__)


class VoteError(ValueError):
    """Sugestão inválida: a mensagem vai para o usuário."""


@dataclass(frozen=True)
class CommunityQuote:
    community_divine: float
    votes: int
    low: float | None
    high: float | None
    ninja_divine: float | None
    clamped: bool
    only_source: bool
    networks: int | None = None  # redes distintas que contaram; None = servidor de antes da F7


def _positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= float_info.max:
        return None
    return float(value)


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_quotes(payload: dict) -> dict[str, CommunityQuote]:
    """Itens válidos do prices.json comunitário; entradas malformadas ficam de fora."""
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
    """Ids do catálogo do servidor para uma chave do app, o mais provável primeiro.

    Moeda do app: "chaos" → "exchange:chaos". Único e monetário extra ("unique:Nome",
    "tablet:Nome") → ids do feed com esse nome, os de mesmo prefixo primeiro."""
    if key.startswith("exchange:"):
        return [key]
    if ":" not in key:
        return [f"exchange:{key}"]
    prefix, name = key.split(":", 1)
    return sorted((i for i, n in names.items() if n == name), key=lambda i: (not i.startswith(prefix + ":"), i))


class Pricing:
    """Escolhe o valor de cada item conforme o modo e descreve as duas cotações.

    `names`: id do feed → nome (únicos e extras), para achar o voto de uma chave do app."""

    def __init__(self, mode: str = MODE_NINJA, names: Callable[[], dict[str, str]] = dict) -> None:
        self.mode = mode
        self.names = names
        self.quotes: dict[str, CommunityQuote] = {}
        self._by_key: dict[str, CommunityQuote] = {}  # chave do app → cotação
        self._ninja: dict[str, float] = {}  # valor do poe.ninja visto na última leitura, por item
        self._at: datetime | None = None  # data das cotações comunitárias; None = sem data para conferir
        # Os três vêm do livro de procedência (quote_book.QuoteBook.attach); sem ele (testes, demo), vale o que o
        # leitor deu e a pilha sai só com o valor. `official`: o valor oficial que ainda vale, a partir do que o
        # leitor deu. `stamp`: a pilha com a procedência (chave, quantidade, valor oficial, valor usado e fonte).
        # `current`: a cotação oficial de agora de um item.
        self.official: Callable[[str, float], float] = lambda key, unit: unit
        self.stamp: Callable[[str, int, float, float, str], Stack] = (
            lambda key, quantity, ninja, value, source: Stack(quantity, value))
        self.current: Callable[[str], float | None] | None = None
        self.moment: Callable[[], datetime | None] = lambda: quote_age.now()  # relógio das cotações; None: não serve
        self._era = object()  # a liga em uso: a marca de outra não vale

    def set_quotes(self, quotes: dict[str, CommunityQuote], at: datetime | None = None) -> None:
        """`at`: data das cotações. Passada a validade delas (`quote_age.MAX_COMMUNITY_AGE`), deixam de valer."""
        self.quotes, self._at, self._by_key = quotes, at, {}

    def forget(self) -> None:
        """Esquece o que foi usado nas leituras (troca de liga)."""
        self._ninja.clear()
        self._era = object()

    @property
    def expired(self) -> bool:
        """As cotações comunitárias em uso venceram, ou estão à frente do relógio."""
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
        except (RuntimeError, AttributeError):  # catálogo ainda carregando numa thread
            return {}

    def choose(self, key: str, ninja: float) -> tuple[float, str]:
        quote = self.quote(key)
        if self.mode != MODE_COMMUNITY or quote is None:
            return ninja, SOURCE_NINJA
        if ninja > 0:  # nunca sai da faixa em volta da cotação oficial desta máquina
            return min(max(quote.community_divine, ninja / BAND), ninja * BAND), SOURCE_COMMUNITY
        if quote.only_source and quote.networks is not None and quote.networks >= ONLY_SOURCE_MIN_VOICES:
            return quote.community_divine, SOURCE_COMMUNITY_ONLY
        return ninja, SOURCE_NINJA

    def reprice(self, inventory: Inventory) -> Inventory:
        """Inventário com o valor usado e a procedência dele (fonte, data da cotação, taxa Ex/Div).
        Guarda o do poe.ninja para mostrar as duas cotações."""
        repriced = {}
        self._by_key = {}  # os nomes podem ter chegado desde a última leitura
        for key, stack in inventory.items():
            unit = stack.value_divine_unit
            if isinstance(unit, Used):  # peça carregada da leitura anterior: traz o valor usado, não o oficial
                unit = unit.official if unit.era is self._era else float(unit)
            self._ninja[key] = ninja = self.official(key, unit)
            value, source = self.choose(key, ninja)
            found = self.stamp(key, stack.quantity, ninja, value, source)
            repriced[key] = replace(found, value_divine_unit=Used(found.value_divine_unit, ninja, self._era))
        return repriced

    def describe(self, key: str, unit: float) -> dict:
        """Campos de preço de uma linha de loot: fonte, poe.ninja e comunitário com votos."""
        quote = self.quote(key)
        if self.current is not None:  # a de agora: o valor gravado (`unit`) e o da última leitura podem ter vencido
            ninja = self.current(key) or 0.0
        else:
            ninja = self._ninja.get(key, quote.ninja_divine if quote and quote.ninja_divine else unit)
        value, source = self.choose(key, ninja)
        if not math.isclose(unit, value):  # lido em outro modo (histórico): o valor gravado é o do poe.ninja
            source = SOURCE_NINJA
        return {
            "source": source,
            "ninja_divine": ninja if ninja > 0 else None,
            "community_divine": quote.community_divine if quote else None,
            "votes": quote.votes if quote else 0,
        }


class CommunityPriceClient(PolledFeed):
    """prices.json comunitário da liga atual, com ETag, cache em disco e falha silenciosa."""

    name = "Preço comunitário"
    max_bytes = 4 * 1024 * 1024
    quiet_statuses = frozenset({404, 503})  # liga sem dados ou recurso desligado: segue com o poe.ninja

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
        league = self.league()  # a liga pode trocar no meio do download: URL, cache e conferência são os da pedida
        if league in ("", "auto"):
            return None  # liga ainda desconhecida: espera o feed
        url, path = self._url(league), self._path(league)
        if self._etag_url != url:  # liga trocou: o ETag da outra não vale
            self.etag, self._etag_url = None, url
        payload, etag = get_json(url, self.max_bytes, etag=self.etag)
        if payload is None:
            return None  # 304: o cache continua valendo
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
    """UUID v4 aleatório desta instalação, criado uma vez e guardado no SQLite."""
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
    """Corpo do POST (exatamente os 5 campos do contrato), validado antes de qualquer rede.
    `item_id` já é o id do catálogo do servidor (veja `server_ids`)."""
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
    """Configuração, cotações e envio de sugestões; o motor só repassa comandos."""

    store: RunStore
    client: CommunityPriceClient | None
    league: Callable[[], str]
    names: Callable[[], dict[str, str]] = dict  # id do feed → nome (únicos e extras)
    post: Callable[[str, dict], tuple[int, dict[str, str]]] = post_json
    results: SimpleQueue = field(default_factory=SimpleQueue)

    def __post_init__(self) -> None:
        saved = self.store.setting(SETTING_MODE)
        self.pricing = Pricing(saved if saved in MODES else MODE_NINJA, self.names)
        self.reload()

    def reload(self) -> None:
        """Preço comunitário em cache da liga em uso (na partida e quando o jogador troca de liga):
        o da liga anterior nunca fica valendo."""
        self.updated_at: str | None = None  # data da cotação comunitária em uso (ISO, com fuso)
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
        """Troca as cotações se chegou um download novo. O motor chama só fora do mapa."""
        payload = self.client.take() if self.client else None
        if payload is None or payload["league"] != self.league():
            return False  # nada novo, ou download pedido antes de o jogador trocar de liga: nunca entra
        try:
            self._use(payload)
        except ERRORS as error:
            _LOG.warning("Preço comunitário inválido (%s). Mantendo o anterior.", type(error).__name__)
            return False
        return True

    def handle(self, command: str, message: dict) -> dict:
        """Mensagem para o overlay. Sugestão válida volta depois por `drain`."""
        if command == "price_source":
            value = message.get("value")
            if value not in MODES:
                return {"type": "error", **say("engine.community.source_invalid")}
            self.pricing.mode = value
            self.store.set_setting(SETTING_MODE, value)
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
        ok, text = False, message_text("engine.community.vote_unexpected")  # a tela nunca fica esperando
        try:
            ok, text = vote_message(*self.post(f"{self.client.base}/votes", vote))
        except ERRORS as error:
            _LOG.warning("Envio da sugestão falhou (%s).", type(error).__name__)
            ok, text = False, message_text("engine.community.vote_offline")
        except Exception:  # noqa: BLE001 - não previsto: a pilha vai para o log (F8) e a tela recebe a falha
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
