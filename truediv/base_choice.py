"""Base escolhida à mão para uma entrada de mapa: recalcula o loot só daquela entrada."""

from truediv.quality_store import BaseKind, EntryRead
from truediv.quotes import combined, removed, resized
from truediv.runs import Inventory, gained


def swap_entry_loot(run_loot: Inventory, old: Inventory, new: Inventory) -> Inventory:
    """Loot do mapa com o loot de uma entrada trocado (as outras entradas e os rótulos ficam).

    Sai o que a entrada tinha posto e entra o novo, cada parte com a cotação da sua leitura:
    o que veio das outras entradas não é reavaliado."""
    loot: Inventory = {}
    for key in dict.fromkeys([*run_loot, *new]):
        stack, gone, added = run_loot.get(key), old.get(key), new.get(key)
        quantity = (stack.quantity if stack else 0) - (gone.quantity if gone else 0) + (added.quantity if added else 0)
        if quantity <= 0:
            continue
        if stack and gone:
            stack = removed(stack, gone)
        if added:
            stack = combined(stack, added) if stack else added
        loot[key] = stack if stack.quantity == quantity else resized(stack, quantity)
    return loot


def entry_loot(entry: EntryRead, base: Inventory, pending: dict[str, str] | None = None) -> Inventory:
    return gained(base, entry.inventory, pending=entry.reviewed_quantities.union(pending or {}))


def marks_after(entry: EntryRead, missing: int, stale: list[int], manual: bool) -> tuple[int, list[int]]:
    """Marcas de "sem base" e "base velha" do mapa com a entrada na base escolhida (ou de volta à automática)."""
    stale = [number for number in stale if number != entry.entry]
    if entry.base_kind is BaseKind.NONE:
        missing = max(0, missing - 1) if manual else missing + 1
    elif entry.base_kind is BaseKind.STALE and not manual:
        stale = sorted([*stale, entry.entry])
    return missing, stale
