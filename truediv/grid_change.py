"""Mudança entre duas miniaturas `signature` (12x5 células de 4x4) para a leitura passiva."""

import numpy as np

from truediv.capture import STABLE_DELTA, cell_delta, stack_delta

_CELL_CHANGE_DELTA = 4.0  # 1 célula alterada muda ~35-65; ruído de célula parada fica <= 0,3
_STACK_CHANGE_DELTA = 5.0  # mudança só no dígito da pilha (ex.: 1->2, 20->1) muda 7-49 no canto


def differs(a: np.ndarray, b: np.ndarray, skip=()) -> bool:
    """Duas miniaturas `signature` com alguma célula (ou pilha) mudada fora das células `skip`."""
    if not skip:
        return cell_delta(a, b) > _CELL_CHANGE_DELTA or stack_delta(a, b) > _STACK_CHANGE_DELTA
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    keep = np.ones((5, 12), bool)
    for row, col in skip:
        keep[row, col] = False
    return bool((cells[keep] > _CELL_CHANGE_DELTA).any() or (stacks[keep] > _STACK_CHANGE_DELTA).any())


def fading(current: np.ndarray, previous: np.ndarray) -> bool:
    """Esmaecimento: contraste menor com o mesmo desenho e mudança espalhada pela grade."""
    cells = np.abs(current - previous).reshape(5, 4, 12, 4).mean(axis=(1, 3))
    if np.count_nonzero(cells > STABLE_DELTA) <= cells.size // 2 or np.ptp(previous) < 12:
        return False
    # Uma mudança de iluminação é comum à grade inteira. Um item ou número diferente deixa resíduo local.
    before = previous.ravel() - previous.mean()
    after = current.ravel() - current.mean()
    scale = np.dot(before, after) / np.dot(before, before)
    return bool(0 < scale <= 0.9 and np.max(np.abs(after - scale * before)) <= STABLE_DELTA)


# Ruído de célula parada fica <= 0,3. No fade do fechamento, entre duas checagens seguidas
# as células escuras ou vazias mudam pouco (< 4) mas mudam: exigir o resto <= 0,6 separa o
# fade (0 de 746 pares nos 77 PNGs reais) da mexida de mão (o resto fica parado).
_REST_NOISE = 0.6


def local_jump(a: np.ndarray, b: np.ndarray, busy: frozenset) -> bool:
    """Salto de mão: poucas células mudam, o resto fica parado, e a mudança alcança uma célula
    vazia na última leitura (`busy` = ocupadas) ou, numa ocupada, só o canto da pilha.

    O fade do fechamento escurece a grade inteira aos poucos (o resto não fica parado). O realce
    do item sob o mouse muda a célula ocupada inteira. O motor exclui as células sob o tooltip
    ao decidir se a base ficou suja. Um salto com mudança fora da caixa ainda pode sujar a base."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    # Fora do canto da pilha (12 dos 16 pixels da célula na miniatura): parado na mexida de pilha,
    # mexido no realce do hover (que clareia a célula inteira, mesmo num item escuro).
    outside = (diff.sum(axis=(1, 3)) - diff[:, :2, :, :2].sum(axis=(1, 3))) / 12
    stack_only = (stacks > _STACK_CHANGE_DELTA) & (outside <= _REST_NOISE)
    changed = (cells > _CELL_CHANGE_DELTA) | (stacks > _STACK_CHANGE_DELTA)
    whole = changed & ~stack_only
    n = int(changed.sum())
    if not 0 < n <= max(3, len(busy) // 3) or not bool((cells[~changed] <= _REST_NOISE).all()):
        return False
    occupied = np.zeros((5, 12), bool)
    for row, col in busy:
        occupied[row, col] = True
    return bool((changed & ~occupied).any() or (changed & occupied & ~whole).any())


def hand_cells(a: np.ndarray, b: np.ndarray, busy: frozenset) -> frozenset:
    """Células que um salto mexeu como mão: célula vazia na última leitura que mudou, ou ocupada
    em que só a pilha mudou. Realce do hover e tooltip sobre itens mudam a célula inteira e não
    entram (eles não alteram o que está na bolsa)."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    cells, stacks = diff.mean(axis=(1, 3)), diff[:, :2, :, :2].max(axis=(1, 3))
    outside = (diff.sum(axis=(1, 3)) - diff[:, :2, :, :2].sum(axis=(1, 3))) / 12
    changed = (cells > _CELL_CHANGE_DELTA) | (stacks > _STACK_CHANGE_DELTA)
    stack_only = (stacks > _STACK_CHANGE_DELTA) & (outside <= _REST_NOISE)
    occupied = np.zeros((5, 12), bool)
    for row, col in busy:
        occupied[row, col] = True
    mask = (changed & ~occupied) | (stack_only & occupied)
    return frozenset((int(r), int(c)) for r, c in zip(*np.nonzero(mask)))


def changed_set(a: np.ndarray, b: np.ndarray) -> frozenset:
    """(linha, coluna) das células (ou pilhas) que mudaram entre duas miniaturas."""
    diff = np.abs(a - b).reshape(5, 4, 12, 4)
    mask = (diff.mean(axis=(1, 3)) > _CELL_CHANGE_DELTA) | (diff[:, :2, :, :2].max(axis=(1, 3)) > _STACK_CHANGE_DELTA)
    return frozenset((int(r), int(c)) for r, c in zip(*np.nonzero(mask)))


def highlighted_cells(current: np.ndarray, previous: np.ndarray, cells) -> frozenset:
    """Realce de hover: a célula clareia por inteiro, com o mesmo desenho da arte e da pilha."""
    before, after = (image.reshape(5, 4, 12, 4) for image in (previous, current))
    highlighted = set()
    for row, col in cells:
        old, now = before[row, :, col, :], after[row, :, col, :]
        increase = np.median(now - old)
        if increase > STABLE_DELTA and np.max(np.abs(now - np.minimum(old + increase, 255))) <= STABLE_DELTA:
            highlighted.add((row, col))
    return frozenset(highlighted)
