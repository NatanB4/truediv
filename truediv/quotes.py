"""Procedência do valor de cada pilha de loot: preço, fonte, data da cotação e taxa Ex/Div.

Um `Lot` é a parte de uma pilha avaliada com uma mesma cotação. A pilha lida agora tem
um lote; o loot de um mapa com reentradas pode ter vários (um por cotação), e cada um
guarda o que valia na hora da leitura. A quantidade acumulada nunca é reavaliada pela
última cotação.

- `Lot.unit` None = **sem cotação**, que não é cotação 0: o lote fica fora da soma e a
  pilha conta em `Stack.unpriced`.
- Pilha sem lotes = gravada antes da procedência ("não registrada"): vale
  `quantity * value_divine_unit`, e 0 nela é lido como sem cotação (a regra antiga).
- `Stack.value_divine_unit` continua existindo para as contas: é o valor da pilha
  dividido pela quantidade (os lotes sem cotação entram com 0).

No banco, o loot de uma run segue em `loot_json` (`{chave: [quantidade, unidade]}`) e a
procedência vai em `quotes_json` (`{chave: [lote, ...]}`). Ao ler, os lotes só valem se
baterem com a quantidade e o valor gravados; senão a pilha volta como "não registrada".
"""

from dataclasses import dataclass, replace
import json
import logging
import math
from typing import Iterable

from truediv.run_check import sound, sound_unit

_LOG = logging.getLogger(__name__)

SOURCE_NINJA = "ninja"  # cotação da poe.ninja vinda do feed
SOURCE_COMMUNITY = "community"  # preço comunitário em volta da poe.ninja
SOURCE_COMMUNITY_ONLY = "community_only"  # preço comunitário sem cotação da poe.ninja
SOURCE_MANUAL = "manual"  # preço fixo do catálogo extra do servidor
SOURCE_CATALOG = "catalog"  # catálogo local em cache, sem cotação nova do feed
SOURCE_NONE = "none"  # sem cotação
SOURCE_UNRECORDED = "unrecorded"  # gravado antes da procedência
SOURCE_MIXED = "mixed"  # só no payload: lotes de fontes diferentes
FIRM_SPREAD = 0.15  # preço firme: faixa de até ±15% em volta do valor usado
# Motivo pelo qual o preço de uma pilha não é firme (os mesmos códigos de `confidence.Reason`).
REASON_UNPRICED = "unpriced"
REASON_WIDE_RANGE = "wide_range"
_KEYS = (("quantity", "q"), ("unit", "u"), ("source", "s"), ("quoted_at", "t"), ("rate", "r"),
         ("low", "lo"), ("high", "hi"), ("range_source", "rs"), ("ninja", "n"))
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Lot:
    quantity: int
    unit: float | None  # divine por unidade; None = sem cotação
    source: str
    quoted_at: str | None = None  # data/hora da cotação usada (ISO com fuso)
    rate: float | None = None  # Exalted por Divine do snapshot usado
    low: float | None = None  # faixa baixa/alta por unidade, quando a fonte trouxe
    high: float | None = None
    range_source: str | None = None
    ninja: float | None = None  # valor da poe.ninja na hora, quando o usado foi outro (comunitário)

    @property
    def mid(self) -> float | None:
        """Centro da faixa: o valor da poe.ninja (o próprio `unit` quando ela é a fonte)."""
        return self.ninja if self.ninja is not None else self.unit

    def to_json(self) -> dict:
        return {short: getattr(self, name) for name, short in _KEYS if getattr(self, name) is not None}

    @classmethod
    def from_json(cls, data: dict) -> "Lot":
        values = {name: data.get(short) for name, short in _KEYS}
        quantity, source = values["quantity"], values["source"]
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0 or not isinstance(source, str):
            raise ValueError("lote de procedência inválido")
        for name in ("unit", "rate", "low", "high", "ninja"):
            value = values[name]
            if value is not None and not sound_unit(value):
                raise ValueError("número inválido no lote de procedência")
        for name in ("quoted_at", "range_source"):
            if values[name] is not None and not isinstance(values[name], str):
                raise ValueError("texto inválido no lote de procedência")
        return cls(**values)


@dataclass(frozen=True)
class Stack:
    quantity: int
    value_divine_unit: float
    lots: tuple[Lot, ...] = ()

    @property
    def value(self) -> float:
        """Valor em divine do que tem cotação."""
        if self.lots:
            return sum(lot.quantity * lot.unit for lot in self.lots if lot.unit is not None)
        return self.quantity * self.value_divine_unit

    @property
    def unpriced(self) -> int:
        """Unidades sem cotação (fora da soma)."""
        if self.lots:
            return sum(lot.quantity for lot in self.lots if lot.unit is None)
        return 0 if self.value_divine_unit else self.quantity


Inventory = dict[str, Stack]


def stamped(quantity: int, unit: float | None, source: str, quoted_at: str | None = None, rate: float | None = None,
            **extra) -> Stack:
    """Pilha lida agora, com a procedência do valor. `unit` None = sem cotação (cotação não finita também: um
    `Infinity` gravado no loot tiraria o mapa de todas as somas, truediv/run_check.py)."""
    if unit is None or not math.isfinite(unit):
        return Stack(quantity, 0.0, (Lot(quantity, None, SOURCE_NONE, None, rate),))
    return Stack(quantity, unit, (Lot(quantity, unit, source, quoted_at, rate, **extra),))


def _as_lots(stack: Stack) -> tuple[Lot, ...]:
    """Os lotes da pilha; a parte gravada antes da procedência vira um lote "não registrada"."""
    if stack.lots or stack.quantity <= 0:
        return stack.lots
    return (Lot(stack.quantity, stack.value_divine_unit or None, SOURCE_UNRECORDED),)


def _stack(lots: Iterable[Lot]) -> Stack:
    """Pilha a partir dos lotes: junta os de mesma cotação e recalcula quantidade e unidade."""
    merged: list[Lot] = []
    for lot in lots:
        if lot.quantity <= 0:
            continue
        same = next((i for i, other in enumerate(merged) if replace(other, quantity=lot.quantity) == lot), None)
        if same is None:
            merged.append(lot)
        else:
            merged[same] = replace(merged[same], quantity=merged[same].quantity + lot.quantity)
    quantity = sum(lot.quantity for lot in merged)
    if not merged:
        return Stack(0, 0.0)
    units = {lot.unit for lot in merged}
    if len(units) == 1:  # o caso comum: sem conta de ponto flutuante na unidade
        unit = next(iter(units)) or 0.0
    else:
        unit = sum(lot.quantity * lot.unit for lot in merged if lot.unit is not None) / quantity
    if all(lot.source == SOURCE_UNRECORDED for lot in merged):
        return Stack(quantity, unit)  # nada registrado: fica como pilha antiga
    return Stack(quantity, unit, tuple(merged))


def resized(stack: Stack, quantity: int) -> Stack:
    """`quantity` unidades da pilha, com a mesma procedência (dos lotes mais novos para os mais antigos)."""
    if not stack.lots:
        return Stack(quantity, stack.value_divine_unit)
    taken, left = [], quantity
    for lot in reversed(stack.lots):
        part = min(lot.quantity, left)
        if part > 0:
            taken.append(replace(lot, quantity=part))
            left -= part
    if left > 0:  # pediu mais do que a pilha tem: o resto segue a última cotação
        taken.append(replace(stack.lots[-1], quantity=left))
    return _stack(reversed(taken))


def combined(first: Stack, second: Stack) -> Stack:
    """Soma duas pilhas do mesmo item sem reavaliar nenhuma: cada lote guarda a sua cotação."""
    if not first.lots and not second.lots:
        quantity = first.quantity + second.quantity
        if first.value_divine_unit == second.value_divine_unit or quantity <= 0:
            return Stack(quantity, second.value_divine_unit)
        return Stack(quantity, (first.value + second.value) / quantity)
    return _stack((*_as_lots(first), *_as_lots(second)))


def removed(stack: Stack, part: Stack) -> Stack | None:
    """A pilha sem `part`: tira primeiro dos lotes de mesma cotação, depois dos mais novos. None se zerar."""
    if stack.quantity - part.quantity <= 0:
        return None
    if not stack.lots:
        return Stack(stack.quantity - part.quantity, stack.value_divine_unit)
    lots = list(stack.lots)
    left = 0
    for gone in _as_lots(part):
        need = gone.quantity
        for index, lot in enumerate(lots):
            if need and replace(lot, quantity=gone.quantity) == gone:
                cut = min(lot.quantity, need)
                lots[index] = replace(lot, quantity=lot.quantity - cut)
                need -= cut
        left += need
    for index in range(len(lots) - 1, -1, -1):
        cut = min(lots[index].quantity, left)
        lots[index] = replace(lots[index], quantity=lots[index].quantity - cut)
        left -= cut
    return _stack(lots)


def total(stacks: Iterable[tuple[str, Stack]]) -> Inventory:
    """Soma muitas pilhas por item de uma vez (loot da sessão): um lote por cotação diferente."""
    lots: dict[str, dict[Lot, int]] = {}
    for key, stack in stacks:
        found = lots.setdefault(key, {})
        for lot in _as_lots(stack):
            quote = replace(lot, quantity=1)
            found[quote] = found.get(quote, 0) + lot.quantity
    return {key: _stack(replace(quote, quantity=quantity) for quote, quantity in found.items())
            for key, found in lots.items() if found}


# Banco: `loot_json` guarda [quantidade, unidade]; a procedência vai à parte.
def dump_pairs(inventory: Inventory) -> str:
    """`loot_json` de um inventário: `{chave: [quantidade, unidade]}`."""
    return json.dumps({key: [stack.quantity, stack.value_divine_unit] for key, stack in inventory.items()})


def dump_quotes(inventory: Inventory) -> str | None:
    """`quotes_json` de um loot; None se nenhuma pilha tem procedência registrada."""
    quotes = {key: [lot.to_json() for lot in stack.lots] for key, stack in inventory.items() if stack.lots}
    return json.dumps(quotes) if quotes else None


def fully_recorded(inventory: Inventory) -> bool:
    """Há loot, e cada pilha tem a procedência gravada por inteiro. Num mapa de antes dela, o que o jogador mexe depois
    (único nomeado, célula rotulada, reentrada) ganha procedência, mas o resto do loot continua sem."""
    stacks = [stack for stack in inventory.values() if stack.quantity]
    return bool(stacks) and all(
        stack.lots and all(lot.source != SOURCE_UNRECORDED for lot in stack.lots) for stack in stacks)


def _matching(quantity: int, unit: float, raw: object) -> tuple[Lot, ...]:
    """Lotes gravados, se baterem com a quantidade e o valor da pilha; senão nenhum."""
    try:
        lots = tuple(Lot.from_json(row) for row in raw) if isinstance(raw, list) else ()
    except (ValueError, TypeError, AttributeError):
        return ()
    if not lots or sum(lot.quantity for lot in lots) != quantity:
        return ()
    value = sum(lot.quantity * lot.unit for lot in lots if lot.unit is not None)
    return lots if math.isclose(value, quantity * unit, rel_tol=1e-6, abs_tol=_TOLERANCE) else ()


def attach(pairs: dict, raw: str | None) -> Inventory:
    """Loot lido do banco (`{chave: [quantidade, unidade]}`) com a procedência de `quotes_json`."""
    try:
        quotes = json.loads(raw) if raw else {}
    except ValueError:
        quotes = {}
    if not isinstance(quotes, dict):
        quotes = {}
    return {key: Stack(qty, unit, _matching(qty, unit, quotes.get(key))) for key, (qty, unit) in pairs.items()}


def stack_json(stack: Stack) -> list:
    """Pilha num JSON só (leituras do inventário): [quantidade, unidade] e, se houver, os lotes."""
    base = [stack.quantity, stack.value_divine_unit]
    return [*base, [lot.to_json() for lot in stack.lots]] if stack.lots else base


def usable_unit(value: object) -> float | None:
    """O preço gravado, se é um número que dá para somar; não finito, negativo, booleano e texto são "sem preço" (nunca 0)."""
    return value if sound_unit(value) else None


def whole(value: object) -> bool:
    """A pilha gravada se lê inteira: quantidade e preço. O 0 que o app grava sem cotação conta como preço."""
    return isinstance(value, list) and len(value) > 1 and sound(value[0]) and usable_unit(value[1]) is not None


def _warn_unpriced() -> None:
    _LOG.warning("Pilha gravada com preço ilegível: fica sem cotação. Nada foi regravado.")


def stack_from_json(value: list) -> Stack:
    """Pilha gravada numa leitura. Sem a quantidade, a pilha não se lê (`ValueError`, recusada por `_legible`); com a
    quantidade e sem o preço, fica sem cotação. Nunca derruba a abertura por uma pilha curta."""
    if not isinstance(value, list) or not value:
        raise ValueError("pilha ilegível")
    quantity, unit = value[0], usable_unit(value[1]) if len(value) > 1 else None
    if not sound(quantity):
        raise ValueError("quantidade ilegível")
    if unit is None:
        _warn_unpriced()
        return stamped(quantity, None, SOURCE_NONE)
    return Stack(quantity, unit, _matching(quantity, unit, value[2]) if len(value) > 2 else ())


def dump_inventory(inventory: Inventory) -> str:
    """Dá a cada item quantidade, unidade e seus lotes, quando gravados."""
    return json.dumps({key: stack_json(stack) for key, stack in inventory.items()})


def inventory_from_json(raw: dict) -> Inventory:
    return {key: stack_from_json(value) for key, value in raw.items()}


# Payload: o que o overlay mostra de uma pilha, sempre com o que foi gravado.
def _weighted(lots: list[Lot], field) -> float:
    return sum(lot.quantity * field(lot) for lot in lots)


def describe(stack: Stack) -> dict:
    """Preço gravado da pilha: unidade (None sem cotação), total, fonte, data e faixa da época."""
    known = [lot for lot in stack.lots if lot.unit is not None]
    priced_quantity = stack.quantity - stack.unpriced
    unit = None
    if priced_quantity > 0:
        unit = stack.value_divine_unit if not stack.unpriced else stack.value / priced_quantity
    low = mid = high = range_source = None
    ranged = [lot for lot in known if lot.low is not None and lot.high is not None]
    if ranged and priced_quantity > 0:  # faixa da pilha: média pela quantidade; lote sem faixa entra pelo valor
        plain = [lot for lot in known if lot not in ranged]
        centre = _weighted(plain, lambda lot: lot.mid)
        low = (_weighted(ranged, lambda lot: lot.low) + centre) / priced_quantity
        high = (_weighted(ranged, lambda lot: lot.high) + centre) / priced_quantity
        mid = _weighted(known, lambda lot: lot.mid) / priced_quantity
        sources = {lot.range_source for lot in ranged}
        range_source = next(iter(sources)) if len(sources) == 1 else None
    sources = {lot.source for lot in stack.lots}
    reason = None
    if stack.unpriced:
        reason = REASON_UNPRICED
    elif low is not None and mid and (high - low) / 2 > FIRM_SPREAD * mid:
        reason = REASON_WIDE_RANGE
    return {
        "unit": unit,
        "total": stack.value,
        "unpriced": stack.unpriced,
        "recorded": bool(stack.lots),
        "source": (next(iter(sources)) if len(sources) == 1 else SOURCE_MIXED) if sources else None,
        "quotes": [{"quantity": lot.quantity, "unit": lot.unit, "source": lot.source, "quoted_at": lot.quoted_at,
                    "rate": lot.rate, "ninja": lot.ninja} for lot in stack.lots],
        "low": low, "mid": mid, "high": high, "range_source": range_source,
        "reason": reason,
    }
