"""Contas de inventário das runs: soma por item, o que aumentou (loot), o que diminuiu (consumo) e o valor.

Separado de runs.py, que reexporta estes nomes (importe de lá ou daqui).

Peças que não empilham (únicos) podem vir com o contorno (`Spot`). O leitor dá a chave pela confiança da
leitura: o mesmo único parado na bolsa pode sair `unique_unidentified` na base e `unique:<nome>` na volta (ou
o contrário, ou com outro nome), porque um drop encostado ou o cursor mudam o recorte. Pela chave, isso vira
loot que não caiu. `held` casa as peças da base e da volta pelo contorno (depois pela posição, se o contorno
mudou) e tira os pares que só trocaram de chave antes do diff por chave: mesma pegada é a mesma peça.

O par só vale quando o diff por chave confirma a troca: a chave antiga perdeu uma unidade da base para a
volta e a nova ganhou uma. Sem isso, a peça antiga ainda está na bolsa em outro lugar (o jogador a moveu e
outra caiu no lugar dela): casar as duas tiraria o drop novo e deixaria a peça movida como loot. Limite
aceito, para menos: o único que saiu da bolsa com outro caindo exatamente no lugar dele não conta o novo.
"""

from collections.abc import Collection
from typing import NamedTuple

from truediv.contracts import SnapshotResult
from truediv.quotes import Inventory, Stack, combined, resized

Cells = frozenset[tuple[int, int]]


class Spot(NamedTuple):
    """Peça que não empilha (único, com ou sem nome) e as células que ela ocupa na grade 12x5."""

    cells: Cells
    key: str


def inventory_from(result: SnapshotResult) -> Inventory:
    """Soma as pilhas reconhecidas por item; células sem item são ignoradas."""
    totals: dict[str, list] = {}
    for item in result.items:
        if item.item_id is None:
            continue
        entry = totals.setdefault(item.item_id, [0, item.value_divine_unit])
        entry[0] += item.quantity
    return {key: Stack(qty, unit) for key, (qty, unit) in totals.items()}


def gained(before: Inventory, after: Inventory, pending: Collection[str] = ()) -> Inventory:
    """Só os aumentos confirmados; omite o item inteiro se faltar a quantidade de alguma pilha."""
    loot = {}
    for key, stack in after.items():
        if key in pending:
            continue
        extra = stack.quantity - (before[key].quantity if key in before else 0)
        if extra > 0:
            loot[key] = resized(stack, extra)  # com a procedência da leitura da volta
    return loot


def lost(before: Inventory, after: Inventory, pending: Collection[str] = ()) -> Inventory:
    """O que diminuiu: gasto no waystone/monólito ou guardado no baú."""
    return gained(after, before, pending)


def merge(total: Inventory, extra: Inventory) -> Inventory:
    """Soma por item sem reavaliar o que já estava lá: cada parte guarda a cotação da sua leitura."""
    merged = dict(total)
    for key, stack in extra.items():
        merged[key] = combined(merged[key], stack) if key in merged else stack
    return merged


def counted(loot: dict, excluded: list[str]) -> dict:
    """Loot que conta: sem os itens marcados como "não foi drop"."""
    return {key: stack for key, stack in loot.items() if key not in excluded} if excluded else loot


def value_of(inventory: Inventory) -> float:
    """Valor do que tem cotação (pilha sem cotação fica fora da soma, não entra como 0)."""
    return sum(stack.value for stack in inventory.values())


def _anchor(spot: Spot) -> tuple[int, int]:
    return min(spot.cells)


def _swapped(before: tuple[Spot, ...], after: tuple[Spot, ...]) -> list[tuple[Spot, Spot]]:
    """Pares (base, volta) da mesma peça com chaves diferentes: mesmo contorno, ou mesma posição (canto de
    cima à esquerda) quando o contorno mudou. Cada peça casa uma vez só."""
    left, pairs, pending = list(before), [], list(after)
    for same in (lambda a, b: a.cells == b.cells, lambda a, b: _anchor(a) == _anchor(b)):
        unmatched = []
        for spot in pending:
            match = next((i for i, old in enumerate(left) if same(old, spot)), None)
            if match is None:
                unmatched.append(spot)
                continue
            old = left.pop(match)
            if old.key != spot.key:
                pairs.append((old, spot))
        pending = unmatched
    return pairs


def _take_one(inventory: Inventory, key: str) -> None:
    stack = inventory.get(key)
    if stack is None:
        return
    if stack.quantity <= 1:
        del inventory[key]
    else:
        inventory[key] = resized(stack, stack.quantity - 1)


def held(before: Inventory, before_spots: tuple[Spot, ...], after: Inventory,
         after_spots: tuple[Spot, ...]) -> tuple[Inventory, Inventory]:
    """(base, volta) sem as peças que ficaram no mesmo lugar e só mudaram de chave na leitura, quando o diff
    por chave confirma a troca (a chave antiga diminuiu e a nova aumentou).

    Sem contornos de um dos lados, devolve as duas como estão (o diff fica só pela chave)."""
    pairs = _swapped(before_spots, after_spots) if before_spots and after_spots else []
    if not pairs:
        return before, after
    went, came = lost(before, after), gained(before, after)  # o que cada chave perdeu e ganhou
    left = {key: stack.quantity for key, stack in went.items()}
    arrived = {key: stack.quantity for key, stack in came.items()}
    before, after = dict(before), dict(after)
    for old, new in pairs:
        if left.get(old.key, 0) < 1 or arrived.get(new.key, 0) < 1:
            continue  # a chave antiga não sumiu (a peça só mudou de lugar) ou a nova não apareceu
        left[old.key], arrived[new.key] = left[old.key] - 1, arrived[new.key] - 1
        _take_one(before, old.key)
        _take_one(after, new.key)
    return before, after
