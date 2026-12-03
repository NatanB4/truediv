"""Catálogo de moedas com os preços da liga em uso: o valor para somar, o valor para desempatar e quantas
cotações venceram. A regra do que ainda vale está em `quote_age.py`."""

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime

from . import quote_age
from .catalog import LocalCatalog
from .contracts import CatalogItem, PriceSnapshot
from .quotes import SOURCE_CATALOG, SOURCE_MANUAL, SOURCE_NINJA, SOURCE_NONE

# Rótulo de cada categoria do feed na verificação das cotações (as demais aparecem com o nome da fonte).
CATEGORY_LABELS = {
    "Currency": "Moedas", "Fragments": "Fragmentos", "Runes": "Runas", "Essences": "Essências",
    "Breach": "Breach", "Ritual": "Ritual", "Abyss": "Abyss", "Delirium": "Delirium", "Expedition": "Expedition",
    "SoulCores": "Soul Cores", "Idols": "Ídolos", "Verisium": "Verisium", "LineageSupportGems": "Gemas Lineage",
    "UncutGems": "Gemas brutas", "UniqueWeapons": "Únicos: armas", "UniqueArmours": "Únicos: armaduras",
    "UniqueAccessories": "Únicos: acessórios", "UniqueFlasks": "Únicos: frascos", "UniqueCharms": "Únicos: amuletos",
    "UniqueJewels": "Únicos: joias", "UniqueSanctumRelics": "Únicos: relíquias", "UniqueTablets": "Únicos: tábuas",
    "PrecursorTablets": "Tábuas de precursor",
}
OF_THE_CATALOG = object()  # liga padrão do `FeedCatalog`: a do catálogo em cache (ferramentas e testes)
REJECTED_QUOTE_IDS = "rejected_quote_ids"  # metadado local, persistido com o snapshot filtrado


@dataclass(frozen=True)
class ItemQuote:
    """De onde veio o valor em uso de um item do catálogo de moedas."""

    value: float | None  # None = sem cotação (não é o mesmo que cotação 0)
    source: str  # quotes.SOURCE_*
    quoted_at: str | None = None
    feed_key: str | None = field(default=None, compare=False)  # chave da linha no snapshot de onde saiu o valor


NO_QUOTE = ItemQuote(None, SOURCE_NONE)
UNIT_QUOTE = ItemQuote(1.0, SOURCE_MANUAL)  # a Divine sem cotação que ainda vale: a unidade tem preço fixo, sem data


def category_dates(payload: dict) -> list[dict]:
    """`categories` do snapshot → linhas para a tela: a cotação mais nova de cada categoria.
    Snapshot de antes desse campo (servidor ou cache antigos): lista vazia, só a data geral vale."""
    found = payload.get("categories")
    rows = []
    for category, entry in found.items() if isinstance(found, dict) else ():
        fetched, quotes = (entry.get("fetched_at"), entry.get("quotes")) if isinstance(entry, dict) else (None, None)
        if quote_age.parse(fetched) is None:
            continue
        if isinstance(category, str) and isinstance(quotes, int) and not isinstance(quotes, bool):
            rows.append({"category": category, "label": CATEGORY_LABELS.get(category, category),
                         "fetched_at": fetched, "quotes": quotes})
    return sorted(rows, key=lambda row: row["label"])


def _rate_date(payload: dict, snapshot_at: datetime | None) -> datetime | None:
    if snapshot_at is None:
        return None
    if "rate_fetched_at" in payload:
        at = quote_age.parse(payload["rate_fetched_at"])
        return at if at is not None and at <= snapshot_at else None
    # Feed antigo: a taxa vinha de Currency. Antes das categorias, a cotação mais antiga
    # dá um limite conservador para a data da taxa, mesmo se outra categoria foi renovada.
    categories = payload.get("categories")
    currency = categories.get("Currency") if isinstance(categories, dict) else None
    at = quote_age.parse(currency.get("fetched_at")) if isinstance(currency, dict) else None
    if at is None:
        at = min((at for row in payload["quotes"].values()
                  if (at := quote_age.parse(row.get("fetched_at"))) is not None), default=None)
    return min(at, snapshot_at) if at is not None else None


@dataclass(frozen=True)
class _Known:
    """Uma cotação guardada, vencida ou não: o valor, de onde veio e a data já lida."""

    quote: ItemQuote
    at: datetime | None


class FeedCatalog:
    """Catálogo de moedas com os preços da liga em uso.

    A liga é sempre a que o jogador escolheu (ou a que está em uso até ele confirmar; None = nenhuma
    ainda): preço de outra liga nunca é reaproveitado.

    Duas perguntas, duas respostas:
    - `quote()` é o **valor para somar**, conferido na hora do uso: sem rede, a cotação vence com o motor aberto.
      É a ela que o livro de procedência, os custos e a tela perguntam;
    - `get()` e `items()` trazem o valor **congelado** quando o catálogo abriu, a liga trocou ou o snapshot entrou,
      o que a leitura da imagem usa para desempatar. Ele não muda com o relógio e não entra em soma nenhuma."""

    def __init__(self, local: LocalCatalog, league: object = OF_THE_CATALOG) -> None:
        self._local: PriceSnapshot = getattr(local, "stored_snapshot", local.snapshot)()  # como está no disco
        self._local_at = quote_age.parse(self._local.fetched_at)
        self._base = {item.id: item for item in local.items()}  # com o valor congelado na abertura
        tie = getattr(local, "tie_price", None)
        self._base_tie = {item.id: tie(item.id) if tie else item.value_divine for item in self._base.values()}
        last = getattr(local, "last_quote", None)
        self._cached: dict[str, _Known] = {}  # a última cotação do catálogo em cache
        for item in self._base.values():
            at = self._local.fetched_at if item.value_divine else None
            value, at = last(item.id) if last else (item.value_divine, at)
            self._cached[item.id] = _Known(ItemQuote(value, SOURCE_CATALOG, at), quote_age.parse(at))
        self.use_league(self._local.league if league is OF_THE_CATALOG else league)

    def use_league(self, league: str | None) -> None:
        """Passa a valer `league`, ainda sem snapshot do feed dela: só o catálogo em cache, se for da mesma
        liga. Sem liga (None), nada tem cotação, fora a Divine, que é a unidade."""
        self._same_league = bool(league) and league == self._local.league
        self._snapshot = self._local if self._same_league else PriceSnapshot(league or "", "", 0.0, "")
        self._feed_at: datetime | None = None  # data do snapshot do feed em uso; None = não há
        self._feed_rate_at: datetime | None = None
        self._feed: dict[str, _Known] = {}
        self._rejected: set[str] = set()
        self._others: dict[str, datetime] = {}  # fora do catálogo de moedas (únicos, tábuas): a data mais nova
        self.categories: list[dict] = []  # data das cotações por categoria do snapshot em uso
        self._freeze({}, self._same_league or not league, self._local.exalted_per_divine)

    def _freeze(self, fresh: dict[str, float], from_cache: bool, rate: float) -> None:
        """O valor que a leitura usa até a próxima troca: o do snapshot e, sem ele, o do catálogo em cache. Sem
        liga escolhida vale o do cache, só para desempatar: nenhum preço dele entra em soma (`quote`)."""
        self._items: dict[str, CatalogItem] = {}
        self._tie_prices: dict[str, float] = {}
        for item in self._base.values():
            cached = self._base_tie[item.id] if from_cache and item.id not in self._rejected else None
            value = fresh.get(item.id, cached)
            if item.id in quote_age.UNIT_IDS:
                value = 1.0
            if value is not None:
                self._tie_prices[item.id] = value
            unit = 0.0 if value is None else value
            self._items[item.id] = replace(item, value_divine=unit, value_exalted=unit * rate)

    def apply(self, payload: dict) -> None:
        feed: dict[str, _Known] = {}
        others: dict[str, datetime] = {}
        for feed_key, row in payload["quotes"].items():
            key, value, at = row["item_id"], quote_age.price(row["value_divine"]), quote_age.parse(row["fetched_at"])
            if value is None or at is None or row.get("corrupted"):
                continue
            item_id = key.removeprefix("exchange:")
            if item_id == key or item_id not in self._base:
                others[key] = max(at, others.get(key, at))
            elif item_id not in feed or at >= feed[item_id].at:
                source = SOURCE_MANUAL if row.get("source") == SOURCE_MANUAL else SOURCE_NINJA
                feed[item_id] = _Known(ItemQuote(value, source, row["fetched_at"], feed_key), at)
        self._same_league = payload["league"] == self._local.league
        self._feed, self._others, self._feed_at = feed, others, quote_age.parse(payload["fetched_at"])
        self._feed_rate_at = _rate_date(payload, self._feed_at)
        self._rejected = {key.removeprefix("exchange:") for key in payload.get(REJECTED_QUOTE_IDS, ())
                          if key.startswith("exchange:")}
        self._snapshot = PriceSnapshot(payload["league"], payload["fetched_at"],
                                       quote_age.rate(payload["exalted_per_divine"]), payload["source"])
        self.categories = category_dates(payload)
        cutoff = quote_age.now() - quote_age.MAX_QUOTE_AGE
        fresh = {item_id: known.quote.value for item_id, known in feed.items() if known.at >= cutoff}
        self._freeze(fresh, self._same_league, self._snapshot.exalted_per_divine)

    # Idade
    def moment(self) -> datetime | None:
        """O momento de medir a idade das cotações: agora, ou a data do snapshot do feed se ela passar do
        relógio em até `FUTURE_SLACK`. Além disso o relógio do PC está atrasado e não mede nada: None."""
        current = quote_age.now()
        if self._feed_at is None:
            return current
        return None if quote_age.ahead(self._feed_at, current) else max(current, self._feed_at)

    def _cache_moment(self, moment: datetime | None) -> datetime | None:
        """Como `moment`, para o catálogo em cache: se a data dele está à frente do relógio, as dos itens
        também não dizem nada (None)."""
        return None if quote_age.ahead(self._local_at, moment) else moment

    def _sources(self, item_id: str, moment: datetime | None) -> list[tuple[_Known, datetime | None]]:
        """As cotações guardadas de um item, na ordem em que valem (feed, catálogo em cache), com o momento
        que mede a idade de cada uma."""
        found = [(self._feed[item_id], moment)] if item_id in self._feed else []
        if self._same_league and item_id not in self._rejected:
            found.append((self._cached[item_id], self._cache_moment(moment)))
        return found

    def _quote(self, item_id: str, moment: datetime | None) -> ItemQuote:
        found = next((known.quote for known, at in self._sources(item_id, moment)
                      if quote_age.counts(known.at, at)), NO_QUOTE)
        if item_id in quote_age.UNIT_IDS:  # 1 Divine = 1 div, com ou sem cotação
            return UNIT_QUOTE if found.value is None else replace(found, value=1.0)
        return found

    def quote(self, item_id: str) -> ItemQuote | None:
        """Procedência do valor em uso agora; None se o item não é do catálogo de moedas."""
        return self._quote(item_id, self.moment()) if item_id in self._base else None

    def _rated(self) -> tuple[float, str | None]:
        """(exalted por Divine que ainda vale ou 0.0, data dele). Taxa vencida não converte nada."""
        moment = self.moment()
        rated_at = self._feed_rate_at.isoformat() if self._feed_rate_at is not None else None
        if quote_age.counts(self._feed_rate_at, moment):
            return self._snapshot.exalted_per_divine, rated_at
        if self._same_league and quote_age.counts(self._local_at, self._cache_moment(moment)):
            return quote_age.rate(self._local.exalted_per_divine), self._local.fetched_at
        return 0.0, rated_at if self._feed_at is not None else self._snapshot.fetched_at or None

    # O que o motor e os leitores usam
    def snapshot(self) -> PriceSnapshot:
        """Liga e data das cotações em uso; `exalted_per_divine` 0.0 = sem taxa que ainda vale."""
        return replace(self._snapshot, exalted_per_divine=self._rated()[0])

    def items(self) -> list[CatalogItem]:
        return list(self._items.values())

    def get(self, item_id: str) -> CatalogItem | None:
        return self._items.get(item_id)

    def tie_price(self, item_id: str) -> float | None:
        return self._tie_prices.get(item_id)

    # O que vai no estado
    def _age(self, dates: list[tuple[datetime, datetime | None]]) -> str:
        """Situação de um item pelas datas das cotações dele (cada uma com o momento que a mede)."""
        if any(quote_age.counts(at, moment) for at, moment in dates):
            return "valid"
        if not dates:
            return "missing"
        return "unverified" if all(quote_age.ahead(at, moment) for at, moment in dates) else "expired"

    def validity(self) -> dict:
        """`state.prices.quotes`: quantas cotações valem, venceram ou faltam, e desde quando.

        Conta as moedas do catálogo (menos a Divine, que é a unidade) e o resto do snapshot (únicos, tábuas,
        gemas). `state`: `ok`, `partial` (só parte vale), `expired` (nenhuma vale mais), `missing` (nunca
        houve), `clock` (o relógio do PC está atrás das cotações) ou `no_league`. `unverified`: cotações à
        frente do relógio. `expired_since`: quando a primeira das que estão vencidas venceu."""
        moment = self.moment()
        rows = [[(known.at, at) for known, at in self._sources(item_id, moment) if known.at is not None]
                for item_id in self._base if item_id not in quote_age.UNIT_IDS]
        rows += [[(at, moment)] for at in self._others.values()]
        counts, newest, since = Counter(), None, None
        for dates in rows:
            kind = self._age(dates)
            counts[kind] += 1
            latest = max((at for at, _ in dates), default=None)
            if latest is not None:
                newest = latest if newest is None else max(newest, latest)
            if kind == "expired":
                since = latest if since is None else min(since, latest)
        rate, rated_at = self._rated()
        return {
            "state": self._state(counts, rate), "total": len(rows), "valid": counts["valid"],
            "expired": counts["expired"], "missing": counts["missing"], "unverified": counts["unverified"],
            "expired_since": (since + quote_age.MAX_QUOTE_AGE).isoformat() if since else None,
            "newest_at": newest.isoformat() if newest else None,
            "max_age_days": quote_age.MAX_QUOTE_AGE.days,
            "rate": "ok" if rate else "expired" if quote_age.rate(self._snapshot.exalted_per_divine) else "missing",
            "rate_at": rated_at,
        }

    def _state(self, counts: Counter, rate: float) -> str:
        if not self._snapshot.league:
            return "no_league"
        if self.moment() is None or (counts["unverified"] and not counts["valid"]):
            return "clock"
        if counts["valid"]:
            return "ok" if rate and counts["valid"] == counts.total() else "partial"
        return "expired" if counts["expired"] else "missing"
