"""Estoque para N mapas: quantos mapas a estratégia ativa ainda paga com o inventário lido.

Cruza os itens de catálogo do perfil ativo (quantidade por mapa) com a última leitura
completa do inventário. Só lê dados que o motor já tem: nada de captura nova nem tecla.

- Sem leitura completa e fresca (leitura parcial, inventário mexido, mapa em andamento):
  nenhum número (`maps` e `have` ficam None), para não mostrar estoque velho como atual.
- Item fora do catálogo (waystone e tablet com preço manual) não é contado: vai para
  `unchecked`, nunca vira "0".
- Só o inventário: o que está no baú não entra.
"""

from datetime import UTC, datetime
import math

from truediv.contracts import Catalog
from truediv.runs import Inventory

_EPSILON = 1e-9  # 3 ÷ 1,5 não pode virar 1,999... mapas


def map_stock(profile: dict | None, catalog: Catalog, inventory: Inventory | None, fresh: bool,
              read_at: datetime | None) -> dict | None:
    """`state.map_stock`, ou None sem perfil ativo com item de catálogo para contar."""
    if not profile:
        return None
    needs: dict[str, float] = {}
    unchecked: list[str] = []
    for component in profile.get("components", []):
        if component.get("invalid"):  # valor gravado inválido (costs.stored_profile): não dá para conferir
            unchecked.append(str(component.get("label") or component.get("item_id") or "item"))
            continue
        quantity = float(component.get("quantity") or 0)
        if quantity <= 0:
            continue
        item_id = component.get("item_id") if component.get("kind") == "catalog" else None
        if item_id and catalog.get(item_id) is not None:
            needs[item_id] = needs.get(item_id, 0.0) + quantity
        else:
            unchecked.append(str(component.get("label") or item_id or "item"))
    if not needs:
        return None
    known = fresh and inventory is not None
    items = []
    for item_id, need in needs.items():
        have = inventory[item_id].quantity if known and item_id in inventory else 0
        items.append({"id": item_id, "name": catalog.get(item_id).name, "need": need,
                      "have": have if known else None,
                      "maps": math.floor(have / need + _EPSILON) if known else None})
    maps = min(item["maps"] for item in items) if known else None
    # Itens que acabam primeiro: com 0 mapas, os que faltam; senão, os que limitam a conta.
    short = [item["name"] for item in items if known and item["maps"] == maps]
    return {
        "profile": profile.get("name"),
        "maps": maps,
        "short": short,
        "items": items,
        "unchecked": unchecked,
        "read_at": read_at.astimezone(UTC).isoformat() if known and read_at else None,
    }
