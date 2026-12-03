"""Leitura do catálogo em cache no disco (`catalog.json`), sem rede. Quem o atualiza é `catalog.py`."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path

from . import quote_age
from .contracts import Catalog, CatalogItem, PriceSnapshot

CATALOG_FILE = "catalog.json"
# Data de quem não tem cotação nenhuma nesta liga. É uma data de verdade (e não nula) para o motor de antes desta
# regra também abrir o arquivo; lá e aqui, a cotação com ela não vale.
NO_QUOTE_DATE = "1970-01-01T00:00:00+00:00"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CachedQuote:
    """A última cotação de um item no cache, vencida ou não. `at` None = sem data que se possa conferir."""

    value: float | None  # None: o registro não tem preço utilizável
    exalted: float
    at: datetime | None
    updated_at: str | None  # a data como está no arquivo


class LocalCatalog(Catalog):
    """Catálogo em cache no disco, sem rede.

    `get` e `items` dão o valor **congelado na abertura**, que é o que a leitura da imagem usa para desempatar:
    cotação que já tinha mais de `stale_after_days` dias (a regra do app, 7) ou sem data legível vale zero em
    Divine e Exalted para as somas antigas. `tie_price` preserva a ausência para o desempate.
    O item e o ícone continuam disponíveis para reconhecimento. Se a cotação ainda vale **agora**
    é outra pergunta: `price_at`, `last_quote` e, no motor, `FeedCatalog.quote`. A Divine vale 1 sempre. Registros
    antigos usam a data do snapshot.

    Registro sem os campos de identidade fica de fora; o que só tem o preço ruim fica sem cotação."""

    def __init__(self, cache_dir: str | Path, stale_after_days: float | None = None) -> None:
        directory = Path(cache_dir)
        cache = json.loads((directory / CATALOG_FILE).read_bytes())
        if not isinstance(cache, dict) or not isinstance(cache.get("items"), list):
            raise ValueError("Catálogo em cache em formato desconhecido")
        self._max_age = quote_age.MAX_QUOTE_AGE if stale_after_days is None else timedelta(days=stale_after_days)
        self._stored = _stored_snapshot(cache.get("snapshot"))
        self._at = quote_age.parse(self._stored.fetched_at)
        self._items: dict[str, CatalogItem] = {}
        self._quotes: dict[str, _CachedQuote] = {}
        self._tie_prices: dict[str, float | None] = {}
        opened = quote_age.now()
        for row in cache["items"]:
            item = _cached_identity(directory, row)
            if item is not None:
                self._quotes[item.id] = quote = _cached_quote(row, self._stored)
                value = quote.value if quote.at is not None and quote.at >= opened - self._max_age else None
                self._tie_prices[item.id] = 1.0 if item.id in quote_age.UNIT_IDS else value
                self._items[item.id] = self._frozen(item, quote, value)
        if len(self._items) < len(cache["items"]):
            _LOGGER.warning("Catálogo em cache: %s registros ilegíveis ou repetidos ficaram de fora.",
                            len(cache["items"]) - len(self._items))

    def items(self) -> list[CatalogItem]:
        return list(self._items.values())

    def get(self, item_id: str) -> CatalogItem | None:
        return self._items.get(item_id)

    def tie_price(self, item_id: str) -> float | None:
        return self._tie_prices.get(item_id)

    def snapshot(self) -> PriceSnapshot:
        """Dados da cotação em cache; `exalted_per_divine` 0.0 = a taxa venceu ou é ilegível."""
        valid = quote_age.counts(self._at, self._moment(), self._max_age)
        return self._stored if valid else replace(self._stored, exalted_per_divine=0.0)

    def stored_snapshot(self) -> PriceSnapshot:
        """Os mesmos dados como estão no disco, sem olhar a idade."""
        return self._stored

    def price_at(self, item_id: str) -> str | None:
        """Data da cotação em cache do item; None se ele não tem cotação que ainda vale (sem cotação)."""
        quote = self._quotes.get(item_id)
        return quote.updated_at if quote is not None and self._counts(quote) else None

    def last_quote(self, item_id: str) -> tuple[float | None, str | None]:
        """(último valor, data) do item, vencido ou não. Data None: sem data que se possa conferir."""
        quote = self._quotes.get(item_id)
        return (quote.value, quote.updated_at) if quote is not None else (None, None)

    def _moment(self) -> datetime | None:
        """Agora; None se a data do próprio cache está à frente do relógio (aí nenhuma idade se confere)."""
        current = quote_age.now()
        return None if quote_age.ahead(self._at, current) else current

    def _counts(self, quote: _CachedQuote) -> bool:
        return quote_age.counts(quote.at, self._moment(), self._max_age)

    def _frozen(self, item: CatalogItem, quote: _CachedQuote, value: float | None) -> CatalogItem:
        exalted = quote.exalted if value is not None else 0.0
        if item.id in quote_age.UNIT_IDS:
            value, exalted = 1.0, exalted or self._stored.exalted_per_divine
        return replace(item, value_divine=0.0 if value is None else value, value_exalted=exalted)


def _stored_snapshot(data: object) -> PriceSnapshot:
    """`snapshot` do cache; campo ausente ou ilegível fica vazio (sem liga, sem data, sem taxa)."""
    found = data if isinstance(data, dict) else {}
    league, fetched, source = (value if isinstance(value, str) else ""
                               for value in (found.get("league"), found.get("fetched_at"), found.get("source")))
    return PriceSnapshot(league, fetched, quote_age.rate(found.get("exalted_per_divine")), source)


def _cached_identity(directory: Path, row: object) -> CatalogItem | None:
    """O item de um registro, ainda sem preço; None se falta o que o identifica."""
    if not isinstance(row, dict):
        return None
    item_id, name, category, icon = (row.get(key) for key in ("id", "name", "category", "icon_path"))
    if not all(isinstance(value, str) and value for value in (item_id, name, category, icon)):
        return None
    return CatalogItem(item_id, name, category, directory / icon, 0.0, 0.0)


def _cached_quote(row: dict, snapshot: PriceSnapshot) -> _CachedQuote:
    value = quote_age.price(row.get("value_divine"))
    if value is None:
        return _CachedQuote(None, 0.0, None, None)
    updated_at = row.get("price_updated_at", snapshot.fetched_at)
    at = quote_age.parse(updated_at) if updated_at != NO_QUOTE_DATE else None
    exalted = row.get("value_exalted", value * snapshot.exalted_per_divine)
    usable = (isinstance(exalted, (int, float)) and not isinstance(exalted, bool)
              and 0 <= exalted <= quote_age.MAX_UNIT_DIVINE * quote_age.MAX_RATE)
    return _CachedQuote(value, float(exalted) if usable else 0.0, at, updated_at if at is not None else None)
