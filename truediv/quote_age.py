"""Quando uma cotação ainda vale: a regra única do app, do catálogo em cache ao preço comunitário.

Só entra na soma a cotação com data legível, de até `MAX_QUOTE_AGE` e que não esteja à frente do relógio. Fora disso
o item está **sem cotação**: fica fora da soma, nunca entra como 0. A idade é conferida na hora do uso, não só na
abertura: um motor aberto há dias também vence.

A **leitura da imagem** não usa esta regra: o preço que ela usa para desempatar membros de mesma arte
(truediv/level_families.py) é o congelado quando o catálogo abriu ou o snapshot trocou (`FeedCatalog.get`,
`MoneyPrices.tie`). O que está na bolsa não muda porque o relógio andou.

A Divine Orb é a unidade: vale 1 div com ou sem cotação, em qualquer liga.

Relógio do PC: cotação com mais de `FUTURE_SLACK` à frente dele não tem idade que se possa conferir
(relógio atrasado ou data errada na fonte) e não vale. Só biblioteca padrão: o servidor de cotações
importa este módulo (por `catalog.py`).
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

MAX_QUOTE_AGE = timedelta(days=7)
# Preço comunitário: a validade do voto no servidor (community_prices.VOTE_TTL_SECONDS). Limite conhecido: a data
# (`updated_at`) é uma por liga, a do voto mais novo, e não uma por item; um voto novo em qualquer item mantém os outros.
MAX_COMMUNITY_AGE = timedelta(days=14)
FUTURE_SLACK = timedelta(days=1)  # relógio do PC no fuso errado, ou adiantado/atrasado em horas
UNIT_IDS = frozenset({"divine", "exchange:divine"})  # a unidade de preço
MAX_UNIT_DIVINE = 100_000.0  # nenhum item vale mais: acima disto é dado errado (o teto de costs.py e community.py)
MIN_RATE, MAX_RATE = 0.01, 1_000_000.0  # exalted por divine: fora disto é dado errado, e nada é convertido


def now() -> datetime:
    """Agora, em UTC. Um lugar só, para o relógio falso dos testes valer no app inteiro."""
    return datetime.now(UTC)


def parse(value: object) -> datetime | None:
    """Data com fuso, em UTC; None se ausente, ilegível ou sem fuso (sem fuso não dá para saber a idade)."""
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
        return date.astimezone(UTC) if date.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def price(value: object) -> float | None:
    """Preço em divine utilizável: número de 0 ao teto. Booleano, texto, NaN e infinito não são preço."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= MAX_UNIT_DIVINE else None


def rate(value: object) -> float:
    """Taxa exalted por divine utilizável; 0.0 = sem taxa."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if MIN_RATE <= value <= MAX_RATE else 0.0


def counts(at: datetime | None, moment: datetime | None, max_age: timedelta = MAX_QUOTE_AGE) -> bool:
    """A cotação de `at` vale em `moment`? `moment` None = o relógio não serve para medir idade nenhuma."""
    return at is not None and moment is not None and moment - max_age <= at <= moment + FUTURE_SLACK


def ahead(at: datetime | None, moment: datetime | None) -> bool:
    """A data está à frente do relógio além da tolerância, ou o relógio não serve: idade desconhecida."""
    return at is not None and (moment is None or at > moment + FUTURE_SLACK)


class AgedPrices:
    """Cotações por chave, com a data de cada uma: a menor que ainda vale e a menor conhecida.

    `at`: momento fixo (testes e medidas). `moment`: quem diz o momento a cada consulta (`FeedCatalog.moment`, o
    mesmo relógio das moedas; None = ele não serve). Sem os dois, o relógio do PC."""

    def __init__(self, at: datetime | None = None, moment: Callable[[], datetime | None] | None = None) -> None:
        self._moment = (lambda: at) if at is not None else moment or (lambda: now())
        self._rows: dict[str, list[tuple[float, datetime | None]]] = {}

    def add(self, key: str, value: object, fetched_at: object) -> None:
        number = price(value)
        if number is not None:
            self._rows.setdefault(key, []).append((number, parse(fetched_at)))

    def valid(self, key: str) -> float | None:
        moment = self._moment()
        return min((value for value, at in self._rows.get(key, ()) if counts(at, moment)), default=None)

    def last(self, key: str) -> float | None:
        return min((value for value, _ in self._rows.get(key, ())), default=None)

    def since(self, cutoff: datetime) -> dict[str, float]:
        """A menor cotação de cada chave entre as de `cutoff` em diante."""
        found = {key: min((value for value, at in rows if at is not None and at >= cutoff), default=None)
                 for key, rows in self._rows.items()}
        return {key: value for key, value in found.items() if value is not None}

    def all_valid(self) -> dict[str, float]:
        found = {key: self.valid(key) for key in self._rows}
        return {key: value for key, value in found.items() if value is not None}
