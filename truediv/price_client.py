"""Cache local de cotações do feed, separado do catálogo de imagens."""

from datetime import datetime
from hashlib import sha256
import json
import logging
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit

from . import quote_age
from .catalog import _atomic_write
from .engine_guard import keep_running
from .feed_catalog import NO_QUOTE, REJECTED_QUOTE_IDS, FeedCatalog, ItemQuote, category_dates  # noqa: F401 (reexportados)
from .feed_http import ERRORS as _ERRORS, get_json
from .feed_items import PriceItemIndex, item_id_is_valid

DEFAULT_URL = "https://truediv-production.up.railway.app"
MAX_LEAGUE_NAME = 100
_MAX_BYTES = 8 * 1024 * 1024
_CHECK_SECONDS = 900
_LEAGUES_RETRY_SECONDS = 60  # sem a lista de ligas o jogador não escolhe a dele: não espera 15 min para tentar de novo
UPDATED, UNCHANGED, FAILED = "updated", "unchanged", "failed"
_LOG = logging.getLogger(__name__)


def _date(value: str) -> datetime:
    date = datetime.fromisoformat(value)
    if date.utcoffset() is None:
        raise ValueError("Cotação sem fuso horário")
    return date


def _quote_key_id(key: str) -> str | None:
    # O servidor usa [item_id, variante, corrompido] como chave. Caches antigos também aceitam chaves opacas.
    if key.startswith("["):
        try:
            parts = json.loads(key)
        except (ValueError, RecursionError):
            return None
        key = parts[0] if isinstance(parts, list) and len(parts) == 3 else None
    return key if item_id_is_valid(key) else None


def save_feed(path: Path, payload: dict, etag: str | None) -> None:
    """Cache em disco de um feed: o payload já conferido e o ETag dele."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, json.dumps({"etag": etag, "payload": payload}, allow_nan=False).encode())


class PolledFeed:
    """JSON baixado numa thread a cada 15 min, com ETag/304 e cache em disco.

    A subclasse define `url`, `path` e `_validate`. Falha de rede só vai para o log:
    o cache continua valendo e o loop principal troca os preços quando quiser (`take`)."""

    name = "feed"
    max_bytes = _MAX_BYTES
    quiet_statuses: frozenset[int] = frozenset()  # respostas esperadas: log discreto, sem aviso

    def __init__(self) -> None:
        self.updates: SimpleQueue[dict] = SimpleQueue()
        self.stop = Event()
        self.etag: str | None = None
        self.last_status: str | None = None  # resultado do último download (None: ainda não tentou)
        self.recovery_pending = False  # a fila inclui um download que sucedeu uma tentativa com falha
        self._lock = Lock()  # download do laço e pedido manual não correm juntos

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
        path = self.path  # a URL pode mudar (liga automática): cache e ETag seguem a mesma
        payload, etag = get_json(self.url, self.max_bytes, etag=self.etag)
        if payload is None:
            return None  # 304: o cache continua valendo
        payload = self._validate(payload)
        save_feed(path, payload, etag)
        self.etag = etag
        return payload

    def start(self) -> None:
        Thread(target=self._run, name=self.name, daemon=True).start()

    def _run(self) -> None:
        while not self.stop.is_set():
            keep_running(self.fetch, self.name)  # erro não previsto: pilha no log e a thread segue (F8)
            self.stop.wait(self.pause())

    def pause(self) -> float:
        """Segundos até o próximo download do laço."""
        return _CHECK_SECONDS

    def fetch(self) -> str:
        """Baixa agora e põe o payload novo na fila de `take`.

        Devolve UPDATED, UNCHANGED (304 ou resposta esperada sem dados) ou FAILED.
        Falha de rede só vai para o log: o cache continua valendo."""
        with self._lock:
            try:
                payload = self.sync()
            except HTTPError as error:
                quiet = error.code in self.quiet_statuses
                _LOG.log(logging.INFO if quiet else logging.WARNING,
                         "%s indisponível (HTTP %s). Mantendo o cache.", self.name, error.code)
                status = UNCHANGED if quiet else FAILED
            except _ERRORS as error:
                _LOG.warning("%s indisponível (%s). Mantendo o cache.", self.name, type(error).__name__)
                status = FAILED
            else:
                status = UNCHANGED if payload is None else UPDATED
                if payload is not None:
                    self.recovery_pending = self.last_status == FAILED or (
                        self.recovery_pending and not self.updates.empty())
                    self.updates.put(payload)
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
    """Nome de liga válido para pedir ao servidor; "auto" não é liga (ninguém escolhe pelo jogador)."""
    name = league.strip() if isinstance(league, str) else ""
    if not name or name == "auto" or len(name) > MAX_LEAGUE_NAME:
        raise ValueError("Informe o nome da liga")
    return name


def legacy_auto_snapshot(base_url: str, directory: Path) -> dict | None:
    """Snapshot que o modo automático antigo deixou em cache (`/prices.json` sem liga): o app usava as
    cotações dele sem dizer de qual liga eram. Serve para mostrar ao jogador a liga que estava em uso
    (e pedir a confirmação) e para as cotações dela não sumirem até o primeiro download pelo nome."""
    try:
        key = sha256((check_base_url(base_url) + "/prices.json").encode()).hexdigest()
        payload = json.loads((directory / ".cache" / f"feed-{key}.json").read_bytes())["payload"]
        league_name(payload["league"])
        return payload
    except (FileNotFoundError, *_ERRORS):
        return None


class PriceFeedClient(PolledFeed):
    """Snapshot de preços de uma liga, sempre pedida pelo nome (`/prices.json?league=`)."""

    name = "Feed de preços"

    def __init__(self, base_url: str, league: str | None, directory: Path) -> None:
        """`league` None: ainda sem liga (o motor a define depois de abrir o banco); nada é baixado até lá."""
        super().__init__()
        self.base = check_base_url(base_url)
        self._items = PriceItemIndex(self.base)
        self._directory = directory
        self._target: tuple[str, str, Path] | None = None
        if league is not None:
            self.set_league(league)

    def set_league(self, league: str) -> None:
        """Troca a liga pedida. Download da liga anterior que ainda chegar é descartado por quem consome."""
        league = league_name(league)
        url = self.base + "/prices.json?" + urlencode({"league": league})
        path = self._directory / ".cache" / f"feed-{sha256(url.encode()).hexdigest()}.json"
        self._target = (league, url, path)  # uma atribuição só: a thread do download lê os três juntos
        self.etag, self.last_status = None, None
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

    def cached(self) -> dict | None:
        return super().cached() if self._target else None

    def accept(self, payload: dict | None) -> dict | None:
        """Um snapshot vindo de outro lugar (o cache do modo automático antigo), se for da liga pedida e
        passar na mesma validação de um download; senão None."""
        try:
            return self._validate(payload) if payload and self._target else None
        except _ERRORS:
            return None

    def sync(self) -> dict | None:
        if self._target is None:
            return None  # sem liga escolhida: não há o que pedir
        league, url, path = self._target  # a liga pode trocar no meio do download
        payload, etag = get_json(url, self.max_bytes, etag=self.etag)
        if payload is None:
            return None  # 304: o cache continua valendo
        payload = self._validate(payload, league, download=True)
        save_feed(path, payload, etag)
        if self._target[0] == league:
            self.etag = etag
        return payload

    def _validate(self, payload: dict, wanted: str | None = None, *, download: bool = False) -> dict:
        league = payload["league"]
        version = payload["schema_version"]
        if type(version) is not int or version != 1 or not isinstance(league, str) or league != (wanted or self.league):
            raise ValueError("Snapshot incompatível com a liga ou versão configurada")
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
        clean.pop(REJECTED_QUOTE_IDS, None)
        if rejected:
            clean[REJECTED_QUOTE_IDS] = sorted(rejected)
        return clean


class LeagueIndexClient(PolledFeed):
    """`leagues.json` do servidor: as ligas com cotação, para o jogador escolher a dele.

    Servidor antigo (404) ou ainda sem coleta (503): o app segue sem a lista (ou com a última, do
    disco) e diz isso; sem lista nenhuma não dá para escolher nem confirmar a liga."""

    name = "Lista de ligas"
    max_bytes = 256 * 1024
    quiet_statuses = frozenset({404, 503})
    MAX_ROWS = 50

    def __init__(self, base_url: str, directory: Path) -> None:
        super().__init__()
        self._url = check_base_url(base_url) + "/leagues.json"
        self._path = directory / ".cache" / f"leagues-{sha256(self._url.encode()).hexdigest()}.json"

    @property
    def url(self) -> str:
        return self._url

    @property
    def path(self) -> Path:
        return self._path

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
        return {"schema_version": 1, "leagues": rows}  # só os campos usados; o cache em disco revalida igual
