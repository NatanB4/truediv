"""Custo de um mapa: perfis de custo e consumo detectado no inventário.

Um perfil lista componentes:
- `catalog`: item do catálogo × quantidade, com a cotação atual (Exalt, Vaal,
  fragmentos de boss...);
- `manual`: item fora do catálogo com preço informado em div ou ex (waystone);
- `tablet`: preço ÷ número de usos (Precursor Tablet).

`manual` e `tablet` podem apontar para uma cotação do cache (`item_id` com prefixo
`tablet:` ou `waystone:`, do catálogo ampliado): com cotação, ela vale no lugar do preço
informado e a linha diz a fonte (`source`: catalog, cache ou manual).

Cada run congela o custo calculado na entrada. A sugestão híbrida é o que
sumiu do inventário entre a volta do mapa anterior e a entrada neste.
"""

from dataclasses import dataclass, field
from enum import StrEnum
import json
import logging
import math
from typing import Callable

from truediv.messages import message_text
from truediv.contracts import Catalog, CatalogItem

KINDS = ("catalog", "manual", "tablet")
UNITS = ("div", "ex")
SOURCES = ("catalog", "cache", "manual")
CACHE_PREFIXES = ("tablet:", "waystone:")  # cotações do cache aceitas em manual/tablet
# Tetos da estratégia (C2 do QA de 28/11): preço manual de 1e308 ex vezes 1e10 virava `Infinity`, e a tela
# congelava. O preço é conferido em div, no mesmo teto do "sugerir preço" (100.000 div): em exalted, depois da
# conversão pela taxa da liga (sem a taxa, até 100.000 × `MAX_EX_PER_DIV` ex). Com os tetos, o custo é finito.
MAX_PRICE = 100_000.0  # div por unidade
MAX_EX_PER_DIV = 1_000.0  # taxa mais alta que se aceita sem conhecer a da liga
MAX_QUANTITY = 10_000.0
MAX_USES = 1_000.0  # usos de um tablet
UNIT_CAP = MAX_PRICE * MAX_EX_PER_DIV  # div por unidade de uma linha gravada: acima disto é estouro, não preço
PRICE_CAPS = {"div": MAX_PRICE, "ex": MAX_PRICE * MAX_EX_PER_DIV}  # teto do valor digitado, por moeda
_LOG = logging.getLogger(__name__)
_WARNED: set = set()  # perfis e custos gravados com valor inválido já avisados nesta execução
# Cotação do cache por chave: (nome, valor em div) ou None sem cotação.
ExtraPrice = Callable[[str], tuple[str, float] | None]


@dataclass(frozen=True)
class CostLine:
    """Componente já precificado e congelado numa run."""

    label: str
    quantity: float
    unit_divine: float
    item_id: str | None = None
    source: str | None = None  # catalog, cache ou manual (None em custos gravados antes da fonte)
    use: int | None = None  # tablet: qual uso do tablet este mapa gastou (1..uses)
    uses: int | None = None
    # Sem cotação na entrada do mapa (ou preço em exalted sem a taxa Ex/Div da liga): a linha fica
    # fora do custo, com `unit_divine` 0, e o selo do lucro avisa. Não é o mesmo que custar 0.
    unpriced: bool = False

    @property
    def total(self) -> float:
        return self.quantity * self.unit_divine

    def to_dict(self) -> dict:
        return {"label": self.label, "quantity": self.quantity, "unit_divine": self.unit_divine,
                "item_id": self.item_id, "total": self.total, "source": self.source, "use": self.use,
                "uses": self.uses, "unpriced": self.unpriced}

    @classmethod
    def from_dict(cls, data: dict) -> "CostLine":
        """Linha gravada num mapa. Quantidade ou preço fora do teto, não finito ou ausente (banco de antes do
        teto) vira linha sem cotação, fora do total, com um aviso no log: nunca `Infinity` no estado."""
        source = data.get("source") if data.get("source") in SOURCES else None
        use, uses = _stored(data.get("use"), MAX_USES), _stored(data.get("uses"), MAX_USES)
        quantity, unit = _stored(data.get("quantity"), MAX_QUANTITY), _stored(data.get("unit_divine"), UNIT_CAP)
        label, bad = str(data.get("label", "")), quantity is None or unit is None
        if bad:
            _warn(("line",), "Custo de mapa gravado com valor inválido: a linha fica sem cotação.")
            quantity = unit = 0.0
        item_id = data.get("item_id") if isinstance(data.get("item_id"), str) else None
        return cls(label, quantity, unit, item_id, source, int(use) if use is not None else None,
                   int(uses) if uses is not None else None, bad or data.get("unpriced") is True)


@dataclass
class RunCost:
    source: str  # "profile", "suggestion" ou "custom"
    lines: list[CostLine] = field(default_factory=list)
    profile: str | None = None
    profile_id: int | None = None

    @property
    def total(self) -> float:
        return sum(line.total for line in self.lines)

    @property
    def unpriced(self) -> int:
        """Linhas sem cotação: ficaram fora de `total`."""
        return sum(1 for line in self.lines if line.unpriced)

    def to_dict(self) -> dict:
        return {"source": self.source, "profile": self.profile, "profile_id": self.profile_id, "total": self.total,
                "lines": [line.to_dict() for line in self.lines]}

    @classmethod
    def from_json(cls, text: str | None) -> "RunCost | None":
        """`cost_json` gravado: ilegível ou que não é um objeto vira "sem custo", com aviso, em vez de derrubar
        a leitura do histórico ou da sessão."""
        if not text:
            return None
        try:
            data = json.loads(text)
            return cls.from_dict(data) if isinstance(data, dict) else _unreadable_cost()
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return _unreadable_cost()

    @classmethod
    def from_dict(cls, data: dict | None) -> "RunCost | None":
        if not data:
            return None
        return cls(data.get("source", "custom"), [CostLine.from_dict(line) for line in data.get("lines", [])],
                   *(value if isinstance(value, (str, int)) else None for value in (data.get("profile"), data.get("profile_id"))))


class InvalidProfile(ValueError):
    """Perfil recebido da interface com campo fora do formato esperado."""


def _unreadable_cost() -> None:
    _warn(("cost",), "Custo de mapa gravado ilegível: o mapa aparece sem custo.")
    return None


def _positive(value, field: str, limit: float, unit: str = "") -> float:
    """Número de 0 até `limit`, finito. Booleano não é número."""
    try:
        number = float(value) if not isinstance(value, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        raise InvalidProfile(message_text("engine.cost.number_required", field=field)) from None
    if math.isnan(number):
        raise InvalidProfile(message_text("engine.cost.number_required", field=field))
    if number < 0:
        raise InvalidProfile(message_text("engine.cost.number_negative", field=field))
    if number > limit:  # inclui o infinito
        raise InvalidProfile(message_text("engine.cost.number_limit", field=field, limit=limit, unit=unit))
    return number


def _uses(value) -> int:
    """Usos digitados de um tablet: número inteiro de 1 a `MAX_USES`. Texto e booleano não são número."""
    number = _positive(value if isinstance(value, (int, float)) else None, "uses", MAX_USES)
    if number < 1:
        raise InvalidProfile(message_text("engine.cost.tablet_needs_use"))
    if not number.is_integer():
        raise InvalidProfile(message_text("engine.cost.uses_integer"))
    return int(number)


def whole_uses(component: dict) -> int:
    """Usos que um tablet da estratégia vale: a parte inteira (F16). Estratégia gravada antes da conferência pode
    ter decimal (2,5): o contador sempre contou em ciclos inteiros, e o preço segue o mesmo ciclo, para a soma
    dos mapas de um tablet dar o preço dele. O valor gravado fica como está até o jogador corrigir."""
    return int(component["uses"])


def _price(raw: dict, unit: str, catalog: Catalog | None) -> float:
    """Preço digitado, conferido em div: em exalted, pela taxa da liga quando ela já carregou."""
    price = _positive(raw.get("price"), "price", PRICE_CAPS[unit], unit)
    rate = _rate(catalog) if unit == "ex" else 1.0
    if rate and price / rate > MAX_PRICE:
        raise InvalidProfile(message_text("engine.cost.price_limit", limit=MAX_PRICE))
    return price


def _rate(catalog: Catalog | None) -> float | None:
    try:
        rate = catalog.snapshot().exalted_per_divine if catalog is not None else None
    except (AttributeError, TypeError):
        return None
    return rate if isinstance(rate, (int, float)) and math.isfinite(rate) and rate > 0 else None


def _stored(value, limit: float) -> float | None:
    """Número gravado no banco dentro do teto; None se ausente, não finito, negativo ou acima do teto."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0 <= number <= limit else None


def _warn(key, message: str, *args) -> None:
    """Aviso no log uma vez por execução (os perfis são relidos a cada estado da tela)."""
    if key not in _WARNED:
        _WARNED.add(key)
        _LOG.warning(message, *args)


def _finite_or_none(value):
    """O valor gravado como está se é um número finito (mesmo fora do teto); o resto (não finito, texto,
    booleano) vira None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def stored_profile(profile: dict) -> dict:
    """Perfil lido do banco, conferido de novo: um banco gravado antes dos tetos (ou mexido à mão) não pode
    congelar a tela. O componente com preço, quantidade ou usos fora do formato ou do teto fica marcado
    `invalid` e sai como linha sem cotação (fora do custo, não 0). O valor finito gravado fica como estava,
    para o jogador ver e corrigir no editor (salvar passa pela validação de novo); só o não finito vira None.
    Componente que nem é um objeto fica de fora, e o perfil fica marcado."""
    components, raw = [], profile.get("components")
    damaged = raw is not None and not isinstance(raw, list)  # nem é uma lista: nada para iterar
    for index, component in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(component, dict):
            damaged = True
            continue
        fixed, kind = dict(component), component.get("kind")
        bad = kind not in KINDS or (kind == "catalog" and not isinstance(fixed.get("item_id"), str)) or (
            kind != "catalog" and (fixed.get("unit") not in UNITS or not isinstance(fixed.get("label"), str)))
        limits = [("quantity", MAX_QUANTITY)] + (
            [("price", PRICE_CAPS.get(fixed.get("unit"), MAX_PRICE))] if kind in ("manual", "tablet") else []) + (
            [("uses", MAX_USES)] if kind == "tablet" else [])
        for key, limit in limits:
            number = _stored(fixed.get(key), limit)
            if number is None or (key == "uses" and number < 1):
                fixed[key], bad = _finite_or_none(fixed.get(key)), True
            else:
                fixed[key] = number
        if bad:
            fixed["invalid"] = True
            _warn(("profile", profile.get("id"), index), "Estratégia #%s: componente %d com valor inválido; fica "
                  "sem cotação até ser corrigido.", profile.get("id"), index)
        elif kind == "tablet" and not fixed["uses"].is_integer():
            _warn(("uses", profile.get("id"), index), "Estratégia #%s: componente %d com usos decimais; vale a parte "
                  "inteira (o ciclo que o contador já usa) até ser corrigido.", profile.get("id"), index)
        components.append(fixed)
    found = {**profile, "components": components}
    if damaged:
        found["invalid"] = True
    return found


def unreadable_profile(profile_id: int, name: str) -> dict:
    """Estratégia cujo JSON gravado nem é um objeto: continua na lista (para excluir ou recriar), sem custo."""
    _warn(("profile", profile_id), "Estratégia #%s gravada ilegível: aparece sem componentes até ser recriada.",
          profile_id)
    return {"id": profile_id, "name": name or "?", "components": [], "invalid": True}


def validate_profile(data: dict, catalog: Catalog) -> dict:
    """Allowlist de campos: o que vem da interface nunca entra cru no banco."""
    if not isinstance(data, dict) or not isinstance(data.get("components", []), list):
        raise InvalidProfile(message_text("engine.cost.profile_invalid"))
    name = str(data.get("name", "")).strip()[:60]
    if not name:
        raise InvalidProfile(message_text("engine.cost.profile_name_missing"))
    components = []
    for raw in data.get("components", [])[:40]:
        if not isinstance(raw, dict):
            raise InvalidProfile(message_text("engine.cost.component_invalid"))
        kind = raw.get("kind")
        if kind not in KINDS:
            raise InvalidProfile(message_text("engine.cost.component_unknown"))
        if kind == "catalog":
            item_id = str(raw.get("item_id", "")).strip()
            if not item_id:
                raise InvalidProfile(message_text("engine.cost.choose_item"))
            if catalog.get(item_id) is None:
                raise InvalidProfile(message_text("engine.cost.item_unknown", item_id=item_id))
            components.append({"kind": kind, "item_id": item_id,
                               "quantity": _positive(raw.get("quantity"), "quantity", MAX_QUANTITY)})
            continue
        label = str(raw.get("label", "")).strip()[:60]
        if not label:
            raise InvalidProfile(message_text("engine.cost.component_name_missing"))
        unit = raw.get("unit", "div")
        if unit not in UNITS:
            raise InvalidProfile(message_text("engine.cost.currency_invalid"))
        component = {"kind": kind, "label": label, "price": _price(raw, unit, catalog), "unit": unit,
                     "quantity": _positive(raw.get("quantity", 1), "quantity", MAX_QUANTITY)}
        cached = str(raw.get("item_id") or "").strip()
        if cached:
            if not cached.startswith(CACHE_PREFIXES) or len(cached) > 120:
                raise InvalidProfile(message_text("engine.cost.cache_unsupported"))
            component["item_id"] = cached
        if kind == "tablet":
            component["uses"] = _uses(raw.get("uses"))
        components.append(component)
    return {"name": name, "components": components}


def tablet_key(profile_id, component: dict) -> str:
    """Chave do contador de usos de um tablet do perfil (cotação do cache ou nome)."""
    return f"{profile_id}:{component.get('item_id') or component['label']}"


def price_now(catalog: Catalog, item: CatalogItem) -> float | None:
    """O valor do item que entra na soma agora; None = sem cotação. Só o catálogo com procedência sabe
    (`FeedCatalog.quote`); nos outros, o valor do item."""
    quote = getattr(catalog, "quote", None)
    found = quote(item.id) if quote else None
    return item.value_divine if found is None else found.value


def price_profile(profile: dict, catalog: Catalog, extra_price: ExtraPrice | None = None,
                  uses: dict[str, int] | None = None) -> RunCost:
    """Precifica o perfil agora; o resultado fica congelado na run.

    `extra_price`: cotação do cache dos tablets e waystones (sem ela, vale o preço informado).
    `uses`: uso de cada tablet neste mapa (chave de `tablet_key`), para a linha mostrar "uso 3 de 10".
    Item sem cotação, ou preço em exalted sem a taxa Ex/Div da liga (cotações ainda não carregadas),
    vira linha `unpriced`: fica fora do total em vez de entrar como 0 ou de ser convertido a 1 por 1."""
    exalted_per_divine = catalog.snapshot().exalted_per_divine
    lines = []
    if profile.get("invalid") and not profile.get("components"):  # estratégia ilegível: custo desconhecido
        return RunCost("profile", [CostLine(profile.get("name") or "?", 0.0, 0.0, None, "manual", unpriced=True)],
                       profile.get("name"), profile.get("id"))
    for component in profile["components"]:
        if component.get("invalid"):  # valor gravado inválido (stored_profile): fora do custo, sem cotação
            lines.append(CostLine(component.get("label") or component.get("item_id") or "?", 0.0, 0.0,
                                  component.get("item_id"), "manual", unpriced=True))
            continue
        if component["kind"] == "catalog":
            item = catalog.get(component["item_id"])
            if item is None:  # saiu do catálogo ou mudou de id na fonte: custo desconhecido, não ausente
                lines.append(CostLine(component["item_id"], component["quantity"], 0.0, component["item_id"],
                                      "manual", unpriced=True))
                continue
            value = price_now(catalog, item)
            lines.append(CostLine(item.name, component["quantity"], value or 0.0, item.id, "catalog",
                                  unpriced=value is None))
            continue
        quote = extra_price(component["item_id"]) if extra_price and component.get("item_id") else None
        unpriced = False
        if quote and 0 < quote[1] <= UNIT_CAP:  # acima do teto (ou infinita) não é cotação: vale o preço informado
            price, source = quote[1], "cache"
        elif component["unit"] == "ex" and not exalted_per_divine:
            price, source, unpriced = 0.0, "manual", True
        else:
            price, source = component["price"] / (exalted_per_divine if component["unit"] == "ex" else 1.0), "manual"
            # Componente ligado a uma cotação do cache, sem ela e sem preço digitado: custo desconhecido, não grátis.
            unpriced = bool(component.get("item_id")) and not price
        use = total_uses = None
        if component["kind"] == "tablet":
            total_uses = whole_uses(component)
            price /= total_uses
            use = (uses or {}).get(tablet_key(profile.get("id"), component))
        lines.append(CostLine(component["label"], component["quantity"], price, component.get("item_id"), source,
                              use, total_uses, unpriced))
    return RunCost("profile", lines, profile["name"], profile.get("id"))


class CostCheck(StrEnum):
    """Selo do custo de um mapa: o que a estratégia previa contra o que sumiu do inventário."""

    CONFIRMED = "confirmed"  # todos os itens de catálogo previstos sumiram (ao menos na quantidade)
    UNSEEN = "unseen"  # nenhum sumiu: base velha ou a estratégia não foi usada
    PARTIAL = "partial"  # só parte sumiu


def check_cost(cost: RunCost | None, consumed: dict[str, float]) -> CostCheck | None:
    """Selo do custo, ou None sem estratégia com item de catálogo (nada para conferir).

    `consumed`: quantidade que sumiu por item. Só informa; não ajusta o custo."""
    if cost is None or cost.source != "profile":
        return None
    expected: dict[str, float] = {}
    for line in cost.lines:
        # Só itens do catálogo de moedas: tablet com usos não some a cada mapa.
        if line.item_id and line.quantity > 0 and line.source in (None, "catalog"):
            expected[line.item_id] = expected.get(line.item_id, 0.0) + line.quantity
    if not expected:
        return None
    seen = {key: min(consumed.get(key, 0.0), quantity) for key, quantity in expected.items()}
    if all(seen[key] >= quantity for key, quantity in expected.items()):
        return CostCheck.CONFIRMED
    if not any(seen.values()):
        return CostCheck.UNSEEN
    return CostCheck.PARTIAL
