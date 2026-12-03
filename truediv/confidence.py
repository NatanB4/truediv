"""Confiança do lucro de um mapa: quanto do valor tem leitura e preço firmes, e por quê.

Níveis:
- `firm`: nada a conferir;
- `approx` ("~"): o valor existe, mas parte é estimativa (base velha, item sem cotação no loot
  ou no custo, preço com faixa larga, liga em uso sem confirmação do jogador, aviso descartado);
- `unknown` ("?"): falta valor que não dá para estimar (inventário não lido antes do
  mapa, células não reconhecidas ainda à vista, mais da metade do loot sem preço: `mostly_unpriced`).

Preço firme: item com cotação e faixa de até ±15% em volta do valor usado (a faixa da
Sprint 4). Item sem faixa conhecida conta como firme se tiver cotação. A cotação e a faixa são
as gravadas com a pilha na hora da leitura (truediv/quotes.py): o selo de um mapa antigo não
muda quando as cotações de hoje mudam. Item sem cotação não vale 0: fica fora da soma e conta aqui.
"""

from enum import StrEnum

from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.quotes import FIRM_SPREAD, REASON_UNPRICED, REASON_WIDE_RANGE, Inventory, describe

# G3 (decisão do usuário, 30/11/2026): falta preço em MAIS desta parte do loot e o lucro do mapa vira "?"; até ela,
# inclusive, é "~". A parte é por linha de loot (uma por item), não por valor: o que está sem preço não tem valor para
# somar, e com tudo sem preço qualquer conta por valor daria "nada falta".
# - Linha sem preço: nenhuma unidade dela tem cotação. Com parte cotada ela conta como com preço, porque o preço por
#   unidade é conhecido e o que falta se estima (o mapa já fica "~").
# - Único a confirmar: cada peça é uma linha sem preço. São itens diferentes que só dividem a chave até ter nome.
# - Os itens "não foi drop" não contam, e sem loot nenhum não falta preço de nada.
UNPRICED_SHARE = 0.5


class Level(StrEnum):
    FIRM = "firm"
    APPROX = "approx"
    UNKNOWN = "unknown"


class Reason(StrEnum):
    UNREADABLE = "unreadable"  # mapas do conjunto que não dá para somar (run_check.py): o total é menor do que é
    UNKNOWN_CELLS = "unknown_cells"  # células não reconhecidas à vista
    NO_BASE = "no_base"  # entrada sem leitura antes do mapa: o loot dela ficou de fora
    CONSUMPTION_PENDING = "consumption_pending"  # parte do consumo saiu da conta por falta da quantidade
    MOSTLY_UNPRICED = "mostly_unpriced"  # falta preço em mais da metade do loot (`UNPRICED_SHARE`)
    STALE_BASE = "stale_base"  # leitura antiga: o loot pode incluir itens que já estavam lá
    DAMAGED = "damaged"  # campo secundário ilegível no banco, lido neutro (run_check.py)
    # Liga em uso sem escolha nem confirmação do jogador: os preços podem ser de outra economia.
    LEAGUE_UNCONFIRMED = "league_unconfirmed"
    UNPRICED = REASON_UNPRICED  # item sem cotação: fica fora da soma (não é o mesmo que valer 0)
    UNNAMED_UNIQUE = "unnamed_unique"  # único a confirmar: fora da soma até o jogador escolher o nome
    COST_UNPRICED = "cost_unpriced"  # item do custo sem cotação: o custo ficou menor do que é
    WIDE_RANGE = REASON_WIDE_RANGE  # cotação com faixa acima de ±15%
    DISMISSED = "dismissed"  # aviso descartado pelo usuário ("não conta")


_UNKNOWN = {Reason.UNKNOWN_CELLS, Reason.NO_BASE, Reason.CONSUMPTION_PENDING, Reason.MOSTLY_UNPRICED, Reason.UNREADABLE}


def item_firmness(item: dict) -> Reason | None:
    """None se o preço do item é firme; senão o motivo."""
    if "reason" in item:  # linha de `Payloads.items`: o motivo já veio do que foi gravado com a pilha
        return Reason(item["reason"]) if item["reason"] else None
    if not item.get("unit"):
        return Reason.UNPRICED
    low, high, mid = item.get("low"), item.get("high"), item.get("mid") or item.get("unit")
    if low is None or high is None or not mid:
        return None
    return Reason.WIDE_RANGE if (high - low) / 2 > FIRM_SPREAD * mid else None


def _unpriced(item: dict) -> bool:
    """Nada da linha tem cotação (cotação 0 gravada é preço). Linha sem `reason` é de antes da procedência: 0 é falta."""
    return item.get("unit") is None if "reason" in item else not item.get("unit")


def mostly_unpriced(items: list[dict]) -> bool:
    """Falta preço em mais da metade do loot? A regra única da G3 (`UNPRICED_SHARE`)."""
    lines = missing = 0
    for item in items:
        if not item.get("quantity", 1):
            continue  # linha sem nenhuma unidade não é loot
        if item.get("id") == UNIDENTIFIED_UNIQUE_KEY:
            pieces = int(item.get("quantity") or 1)
            lines, missing = lines + pieces, missing + pieces
        else:
            lines, missing = lines + 1, missing + _unpriced(item)
    return missing > UNPRICED_SHARE * lines


def map_confidence(loot: Inventory, **marks) -> dict:
    """`confidence` de um loot que não passou pelo `Payloads` (linha do banco, mapa do tracker): a mesma conta, com o
    que foi gravado com cada pilha."""
    return confidence([{"id": key, "quantity": stack.quantity, **describe(stack)} for key, stack in loot.items()], **marks)


def confidence(items: list[dict], *, missing: int = 0, stale: int = 0, pending: int = 0,
               dismissed: int = 0, manual_base: bool = False, league_unconfirmed: bool = False,
               cost_unpriced: int = 0, damaged: bool = False, consumption_pending: bool = False) -> dict:
    """`items`: linhas de `Payloads.items` (valor usado em `total`). Contagens por mapa."""
    counts: dict[Reason, int] = {}
    total = firm = 0.0
    for item in items:
        value = float(item.get("total") or 0.0)
        total += value
        if item.get("id") == UNIDENTIFIED_UNIQUE_KEY:  # conta por peça, separado do "sem cotação"
            counts[Reason.UNNAMED_UNIQUE] = counts.get(Reason.UNNAMED_UNIQUE, 0) + int(item.get("quantity") or 1)
            continue
        reason = item_firmness(item)
        if reason is None:
            firm += value
        else:
            counts[reason] = counts.get(reason, 0) + 1
    for reason, count in ((Reason.UNKNOWN_CELLS, pending), (Reason.NO_BASE, missing),
                          (Reason.CONSUMPTION_PENDING, int(consumption_pending)),
                          (Reason.STALE_BASE, stale), (Reason.DAMAGED, int(damaged)), (Reason.DISMISSED, dismissed),
                          (Reason.MOSTLY_UNPRICED, int(mostly_unpriced(items))),
                          (Reason.LEAGUE_UNCONFIRMED, int(league_unconfirmed)),
                          (Reason.COST_UNPRICED, cost_unpriced)):
        if count:
            counts[reason] = count
    level = Level.UNKNOWN if _UNKNOWN & counts.keys() else Level.APPROX if counts else Level.FIRM
    return {
        "level": level.value,
        "firm_share": firm / total if total > 0 else None,
        "loot_divine": total,
        "firm_divine": firm,
        "reasons": [{"code": reason.value, "count": counts[reason]} for reason in Reason if reason in counts],
        "manual_base": manual_base,
    }


def combine(parts: list[dict], unreadable: int = 0, lost_cells: int = 0) -> dict:
    """Confiança de vários mapas juntos (sessão ou período): soma valores e motivos. `unreadable`: mapas do conjunto
    que não dá para somar; `lost_cells`: células a conferir do conjunto cujo mapa não se lê. Com algum, falta valor no
    total, e o nível é "?" (a mesma regra da tela)."""
    lost = ((Reason.UNREADABLE, unreadable), (Reason.UNKNOWN_CELLS, lost_cells))
    counts: dict[str, int] = {reason.value: count for reason, count in lost if count}
    total = firm = 0.0
    maps = {level.value: 0 for level in Level}
    for part in parts:
        total += part["loot_divine"]
        firm += part["firm_divine"]
        maps[part["level"]] += 1
        for reason in part["reasons"]:
            counts[reason["code"]] = counts.get(reason["code"], 0) + reason["count"]
    unknown = maps[Level.UNKNOWN] or _UNKNOWN & counts.keys()
    level = Level.UNKNOWN if unknown else Level.APPROX if maps[Level.APPROX] else Level.FIRM
    return {
        "level": level.value,
        "firm_share": firm / total if total > 0 else None,
        "loot_divine": total,
        "firm_divine": firm,
        "reasons": [{"code": reason.value, "count": counts[reason.value]} for reason in Reason if reason.value in counts],
        "maps": maps,
    }
