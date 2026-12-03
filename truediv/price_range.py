"""Faixa baixa/média/alta de cada cotação.

A média é sempre o valor do poe.ninja. A faixa vem de duas formas:

- **Confiança do poe.ninja** (`confidence_range`), para todo item:
  meia-largura ``d = min(MAX_WIDTH, base + volatilidade)``, com
  ``baixa = média * (1 - d)`` e ``alta = média * (1 + d)``.
  - ``base`` por listagens (únicos e tábuas, rota stash): >= 20 -> 10%,
    5 a 19 -> 25%, < 5 -> 40%.
  - ``base`` por volume negociado em divine (rota exchange): >= 50 -> 5%,
    5 a 50 -> 10%, 0,5 a 5 -> 20%, < 0,5 -> 35%.
  - Sem listagens nem volume: 25%.
  - ``volatilidade``: o sparkline do poe.ninja é a variação acumulada em % nos
    últimos 7 dias. Com ``r = [1] + [1 + p/100]``, a volatilidade é
    ``(max(r) - min(r)) / (2 * r_último)``, limitada a 50%.
- **Currency Exchange oficial da GGG** (`exchange_ranges`), só para moedas: a
  menor e a maior razão de cada hora contra divine ou exalted, convertidas em
  divine e com média ponderada pelo valor negociado (em divine) nas últimas
  horas. `widen` junta as duas: ``baixa = min(baixa GGG, baixa confiança)`` e
  ``alta = max(alta GGG, alta confiança)``. A GGG é descartada quando o meio da
  faixa dela fica fora de [média/2, média*2] e, quando vale, é limitada a esse
  intervalo.

Só biblioteca padrão: o servidor (requirements-feed.txt) importa este módulo.
"""

from dataclasses import dataclass
import math

SOURCE_EXCHANGE = "ggg_exchange"
SOURCE_CONFIDENCE = "ninja_confidence"
DIVINE_ID = "Metadata/Items/Currency/CurrencyModValues"
EXALTED_ID = "Metadata/Items/Currency/CurrencyAddModToRare"
MAX_WIDTH = 0.75
MAX_VOLATILITY = 0.5
UNKNOWN_WIDTH = 0.25
EXCHANGE_LIMIT = 2.0  # faixa da GGG aceita entre média/2 e média*2
_LISTING_STEPS = ((20, 0.10), (5, 0.25), (0, 0.40))
_VOLUME_STEPS = ((50.0, 0.05), (5.0, 0.10), (0.5, 0.20), (0.0, 0.35))


def _positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def base_width(listing_count: object = None, volume_divine: object = None) -> float:
    """Meia-largura pela quantidade de dados: listagens vencem o volume."""
    if isinstance(listing_count, int) and not isinstance(listing_count, bool) and listing_count >= 0:
        return next(width for minimum, width in _LISTING_STEPS if listing_count >= minimum)
    if _positive(volume_divine) is not None or (type(volume_divine) in (int, float) and volume_divine == 0):
        return next(width for minimum, width in _VOLUME_STEPS if float(volume_divine) >= minimum)
    return UNKNOWN_WIDTH


def volatility(sparkline: object) -> float:
    """Metade da oscilação de 7 dias, relativa ao último ponto (0 sem dados)."""
    data = sparkline.get("data") if isinstance(sparkline, dict) else None
    if not isinstance(data, list):
        return 0.0
    points = [1.0]
    for value in data:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > -100:
            points.append(1 + value / 100)
    return min(MAX_VOLATILITY, (max(points) - min(points)) / (2 * points[-1]))


def confidence_range(mid: float, *, listing_count: object = None, volume_divine: object = None,
                     sparkline: object = None) -> tuple[float, float] | None:
    value = _positive(mid)
    if value is None:
        return None
    width = min(MAX_WIDTH, base_width(listing_count, volume_divine) + volatility(sparkline))
    return value * (1 - width), value * (1 + width)


@dataclass(frozen=True)
class ExchangeRange:
    low: float
    high: float
    volume_divine: float
    hours: int


def market_prices(market: dict, exalted_per_divine: float) -> list[tuple[str, float, float, float]]:
    """(item, menor, maior, volume em divine) de um mercado contra divine ou exalted."""
    pair = market.get("pair") or market.get("market_pair")
    if not isinstance(pair, list) or len(pair) != 2:
        return []
    found = []
    for reference, scale in ((DIVINE_ID, 1.0), (EXALTED_ID, 1.0 / exalted_per_divine)):
        if reference not in pair:
            continue
        item = pair[1] if pair[0] == reference else pair[0]
        if item in (reference, DIVINE_ID):  # a divine é a unidade: não tem faixa
            continue
        try:
            low_ratio, high_ratio = market["lowest_ratio"], market["highest_ratio"]
            prices = [_positive(r[reference]) / _positive(r[item]) for r in (low_ratio, high_ratio)]
            volume = _positive(market["volume_traded"][reference])
        except (KeyError, TypeError, ZeroDivisionError):
            continue
        if volume is None or not all(math.isfinite(p) and p > 0 for p in prices):
            continue
        found.append((item, min(prices) * scale, max(prices) * scale, volume * scale))
    return found


def exchange_ranges(hours: list[list[dict]], exalted_per_divine: float) -> dict[str, ExchangeRange]:
    """Faixa por item (BaseItemTypeId), ponderada pelo valor negociado em cada hora."""
    rate = _positive(exalted_per_divine)
    if rate is None:
        return {}
    totals: dict[str, list[float]] = {}  # item -> [peso, soma baixa, soma alta, horas]
    for markets in hours:
        seen = set()
        for market in markets:
            for item, low, high, weight in market_prices(market, rate):
                total = totals.setdefault(item, [0.0, 0.0, 0.0, 0])
                total[0] += weight
                total[1] += low * weight
                total[2] += high * weight
                if item not in seen:
                    total[3] += 1
                    seen.add(item)
    return {item: ExchangeRange(low / weight, high / weight, weight, count)
            for item, (weight, low, high, count) in totals.items() if weight > 0}


def widen(mid: float, confidence: tuple[float, float], exchange: ExchangeRange | None) -> tuple[float, float, str]:
    """Junta a faixa da confiança com a da GGG (que só alarga e nunca vai além de 2x)."""
    low, high = confidence
    if exchange is None:
        return low, high, SOURCE_CONFIDENCE
    center = (exchange.low + exchange.high) / 2
    if not mid / EXCHANGE_LIMIT <= center <= mid * EXCHANGE_LIMIT:
        return low, high, SOURCE_CONFIDENCE
    exchange_low = max(exchange.low, mid / EXCHANGE_LIMIT)
    exchange_high = min(exchange.high, mid * EXCHANGE_LIMIT)
    return min(low, exchange_low), max(high, exchange_high), SOURCE_EXCHANGE


def by_name(ranges: dict[str, ExchangeRange], names: dict[str, str]) -> dict[str, ExchangeRange]:
    """BaseItemTypeId -> nome (RePoE) vira nome -> faixa, para casar com o poe.ninja."""
    return {names[item]: found for item, found in ranges.items() if item in names}
