"""De qual cotação saiu o valor de cada pilha, na hora da leitura (L7).

Os leitores devolvem só o valor por unidade. Aqui ele ganha a origem, que fica gravada
com o loot (truediv/quotes.py): a cotação do snapshot do feed de onde saiu (fonte e data
dela), o catálogo em cache ou o preço comunitário, mais a taxa Exalted/Divine e a faixa
daquele momento. Valor 0 sem cotação nenhuma vira "sem cotação", que não é cotado a 0.

O livro é refeito a cada troca de snapshot, no mesmo passo do laço principal em que os
leitores recebem os preços novos: os dois olham sempre para as mesmas cotações. A idade é
conferida na hora do carimbo (`quote_age`), e é o livro que decide: o valor que o leitor trouxe
só entra se a cotação dele ainda vale.
"""

from datetime import datetime
from typing import Callable

from truediv import quote_age
from truediv.carried import Official
from truediv.community import SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY, Pricing, server_ids
from truediv.feed_catalog import NO_QUOTE, REJECTED_QUOTE_IDS, UNIT_QUOTE, FeedCatalog, ItemQuote
from truediv.money_reader import exchange_id
from truediv.quotes import SOURCE_MANUAL, SOURCE_NINJA, SOURCE_NONE, Stack, stamped

_SAME = 1 + 1e-9  # folga de ponto flutuante ao comparar dois preços

Row = tuple[float, datetime, str, str, str]  # (valor, data lida, data como veio, fonte, chave no snapshot)


def _same(first: float, second: float) -> bool:
    return first <= second * _SAME and second <= first * _SAME


class QuoteBook:
    """`names`: id do feed → nome (únicos e extras); `name`: chave do app → nome do item;
    `ranges`: faixa baixa/alta de agora (`QuoteRanges.describe`); `community_at`: data do preço comunitário."""

    def __init__(self, catalog: FeedCatalog, names: Callable[[], dict[str, str]] = dict,
                 name: Callable[[str], str] = str,
                 ranges: Callable[[str, str, ItemQuote], dict] = lambda key, name, origin: {},
                 community_at: Callable[[], str | None] = lambda: None) -> None:
        self.catalog = catalog
        self.names = names
        self.name = name
        self.ranges = ranges
        self.community_at = community_at
        self._rows: dict[str, list[Row]] = {}  # id do feed → cotações, vencidas ou não
        self._rejected: set[str] = set()
        # Chave do app → cotações: a lista e o histórico perguntam milhares de vezes, e achar o id pelo nome varre
        # o catálogo. Vale enquanto o snapshot e o dicionário de nomes forem os mesmos.
        self._by_key: dict[str, list[Row]] = {}
        self._by_key_names: dict[str, str] | None = None

    def attach(self, pricing: Pricing) -> None:
        """Liga o livro ao modo de preço: o valor oficial, o carimbo, a cotação e o relógio de agora saem daqui."""
        pricing.official, pricing.stamp, pricing.current = self.official, self.stamp, self.current
        pricing.moment = self._moment

    def set_feed(self, payload: dict) -> None:
        """Cotações do snapshot em uso, as mesmas que os leitores usam (sem corrompidos nem ilegíveis)."""
        rows: dict[str, list[Row]] = {}
        for feed_key, row in payload.get("quotes", {}).items():
            item_id, value, at = row.get("item_id"), quote_age.price(row.get("value_divine")), row.get("fetched_at")
            date = quote_age.parse(at)
            if not isinstance(item_id, str) or row.get("corrupted") or value is None or date is None:
                continue
            source = SOURCE_MANUAL if row.get("source") == SOURCE_MANUAL else SOURCE_NINJA
            rows.setdefault(item_id, []).append((value, date, at, source, feed_key))
        self._rows, self._by_key_names = rows, None
        self._rejected = set(payload.get(REJECTED_QUOTE_IDS, ()))

    def _names(self) -> dict[str, str]:
        try:
            return self.names()
        except (RuntimeError, AttributeError):  # catálogo ainda carregando numa thread
            return {}

    def _ids(self, key: str, names: dict[str, str]) -> list[str]:
        if key in names:  # a chave já é o id do feed (tábua e waystone do catálogo extra): o leitor usa o menor
            # preço entre as raridades, que são ids diferentes com o mesmo nome
            return [item_id for item_id, name in names.items() if name == names[key]]
        ids = server_ids(key, names)
        if ":" in key and not key.startswith("exchange:"):  # monetário cotado pelo nome na rota de troca
            ids.append(exchange_id(key.split(":", 1)[1]))
        return ids

    def _known(self, key: str) -> list[Row]:
        """As cotações do snapshot de um item, vencidas ou não."""
        names = self._names()
        if names is not self._by_key_names:
            self._by_key, self._by_key_names = {}, names
        if key not in self._by_key:
            self._by_key[key] = [row for item_id in self._ids(key, names) for row in self._rows.get(item_id, ())]
        return self._by_key[key]

    def _moment(self) -> datetime | None:
        """O momento de medir a idade (None: o relógio do PC não serve); catálogo sem relógio próprio: agora."""
        return getattr(self.catalog, "moment", quote_age.now)()

    def _valid(self, rows: list[Row]) -> list[Row]:
        moment = self._moment()
        return [row for row in rows if quote_age.counts(row[1], moment)]

    def origin(self, key: str, unit: float) -> ItemQuote:
        """A cotação de onde saiu o valor `unit` que o leitor deu ao item `key` (0 = não achou preço).

        `unit` pode vir de uma leitura anterior (a peça sob o tooltip, truediv/covered_read.py), com o preço
        de outra hora. O preço de uma moeda vem sempre do catálogo; o de um único ou monetário nunca passa da
        menor cotação dele que vale agora (a que o leitor usaria), nem é o da cotação dele de que saiu, se
        ela já venceu (`Official.own`, que só a peça carregada traz). O leitor só dá preço de cotação que vale, do
        item ou de outro candidato da mesma arte: coincidir com uma vencida do item não quer dizer nada."""
        known = self.catalog.quote(key)
        if known is not None:  # moeda do catálogo do app: ele sabe de onde veio o valor em uso
            return known
        if key in quote_age.UNIT_IDS:  # a Divine lida pelo catálogo oficial (a do app sem ela): 1 div do mesmo jeito
            return UNIT_QUOTE
        rows = self._known(key)
        if not rows:
            if self._rejected and self._rejected.intersection(self._ids(key, self._names())):
                return NO_QUOTE
            return ItemQuote(float(unit), SOURCE_NINJA) if unit > 0 and self._moment() is not None else NO_QUOTE
        valid = self._valid(rows)
        if not valid:
            return NO_QUOTE  # só há cotação vencida: o valor do leitor é de antes disso
        value, _, at, source, feed_key = min(valid, key=lambda row: abs(row[0] - unit))
        if unit <= 0 < value:
            return NO_QUOTE  # há cotação no snapshot, mas o leitor não a usou para este item
        floor, _, floor_at, floor_source, floor_key = min(valid, key=lambda row: row[0])
        matches = any(_same(unit, row[0]) for row in valid)
        if not matches and self._rejected and self._rejected.intersection(self._ids(key, self._names())):
            return NO_QUOTE  # o valor anterior pode ser da variante descartada
        gone = not matches and any(_same(unit, row[0]) for row in rows)
        if (gone and getattr(unit, "own", False)) or unit > floor * _SAME:
            return ItemQuote(floor, floor_source, floor_at, floor_key)
        return ItemQuote(float(unit), source, at, feed_key if _same(unit, value) else None)

    def official(self, key: str, unit: float) -> Official:
        """O valor oficial que ainda vale para somar, a partir do que o leitor deu; 0 = sem cotação."""
        value = self.origin(key, unit).value or 0.0
        own = getattr(unit, "own", False) or any(_same(value, row[0]) for row in self._valid(self._known(key)))
        return Official(value, own)

    def current(self, key: str) -> float | None:
        """A cotação de agora de um item (a menor, como nos leitores); None se ele está sem cotação."""
        known = self.catalog.quote(key)
        if known is not None:
            return known.value
        if key in quote_age.UNIT_IDS:
            return 1.0
        return min((row[0] for row in self._valid(self._known(key))), default=None)

    def _range(self, key: str, origin: ItemQuote) -> dict:
        found = self.ranges(key, self.name(key), origin) if origin.value else {}
        if found.get("low") is None or found.get("high") is None:
            return {}
        return {"low": found["low"], "high": found["high"], "range_source": found.get("range_source")}

    def stamp(self, key: str, quantity: int, ninja: float, value: float, source: str) -> Stack:
        """Pilha com a procedência do valor usado. `ninja`: o que o leitor deu; `value` e `source`: o que
        o modo de preço escolheu (`community.Pricing.choose`)."""
        origin = self.origin(key, ninja)
        rate = self.catalog.snapshot().exalted_per_divine or None
        if source in (SOURCE_COMMUNITY, SOURCE_COMMUNITY_ONLY):
            return stamped(quantity, value, source, self.community_at(), rate, ninja=origin.value,
                           **self._range(key, origin))
        if origin.value is None:
            return stamped(quantity, None, SOURCE_NONE, None, rate)
        return stamped(quantity, origin.value, origin.source, origin.quoted_at, rate,
                       **self._range(key, origin))
