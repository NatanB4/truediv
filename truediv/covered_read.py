"""Leitura com o mouse parado sobre um item: o tooltip cobre parte da grade e o teste de ícones
nunca passa (teste ao vivo de 2026-11-26 13:01: a base ficou suja até o mapa).

O resto da grade é lido normalmente. As células escondidas (`covered_cells`: sob a caixa escura
do tooltip, ou ocupadas na última leitura e agora sem arte) reaproveitam as peças da última
leitura completa, desde que nenhuma mexida real vista desde ela tenha passado por essas células
(mexida de mão fora da caixa do tooltip nos dois quadros do salto) e que as peças, de agora e de
antes, fiquem inteiras dentro ou inteiras fora da área escondida. Se não der, o overlay pede
para tirar o mouse de cima dos itens.
"""

import numpy as np

from truediv.return_view import Piece
from truediv.runs import Inventory, Stack

ROWS, COLS = 5, 12
_TINTED = 10  # fundo de célula ocupada é tingido; o vazio e a caixa do tooltip, não
_EMPTY_STD = 8.0  # célula vazia: fundo cinza liso (desvio ~3); caixa do tooltip com texto passa de 20
_BOX_MAX_MEAN = 70  # a caixa do tooltip é escura (texto do mapa na 115000: média 20-39 por célula)


def _cell(frame: np.ndarray, r: int, c: int) -> np.ndarray:
    h, w = frame.shape[:2]
    return frame[round(r * h / ROWS):round((r + 1) * h / ROWS), round(c * w / COLS):round((c + 1) * w / COLS)]


def is_box(frame: np.ndarray, cell: tuple[int, int]) -> bool:
    """Célula sob a caixa do tooltip: escura, sem fundo de ocupada e com textura (texto)."""
    return _state(frame, cell) == "box"


def flips(before: np.ndarray, after: np.ndarray, cells) -> frozenset:
    """Células que trocaram de ocupação entre dois quadros (com fundo de ocupada ↔ vazia lisa, nos
    dois sentidos), fora da caixa do tooltip: tirar um item ou pôr um onde não havia."""
    out = set()
    for cell in cells:
        a, b = _state(before, cell), _state(after, cell)
        if {a, b} == {"tinted", "empty"}:
            out.add(cell)
    return frozenset(out)


def since_first(first: np.ndarray, read: np.ndarray) -> tuple[str | None, frozenset]:
    """O primeiro quadro de uma abertura contra a leitura completa que veio depois: entre os dois só
    ícone pode chegar. Devolve (motivo, células).

    Motivo, quando a leitura não prova que a bolsa é a do primeiro quadro: `item_after_open` (célula
    vazia que agora tem item), `item_gone_after_open` (ocupada que esvaziou) ou `hidden_at_open`
    (célula coberta por tooltip ou texto no primeiro quadro e que agora mostra um item: não dá para
    saber se ele já estava lá). Sem motivo, as células são as ocupadas nos dois quadros: a pilha
    delas ainda precisa ser a mesma (`stack_changes`). Parte sem tingido de um item grande fica
    igual nos dois quadros e não conta; o tingido da ocupada aparece antes da arte."""
    both = set()
    for cell in ((r, c) for r in range(ROWS) for c in range(COLS)):
        before, after = _state(first, cell), _state(read, cell)
        if before == "empty" and after != "empty":
            return "item_after_open", frozenset({cell})
        if before == "tinted" and after == "empty":
            return "item_gone_after_open", frozenset({cell})
        if before in ("box", "other") and after == "tinted":
            return "hidden_at_open", frozenset({cell})
        if before == "tinted":
            both.add(cell)
    return None, frozenset(both)


def stack_changes(first: np.ndarray, read: np.ndarray, cells, quantity) -> frozenset:
    """Células cuja pilha no primeiro quadro não é a da leitura. `quantity(recorte)` lê o número do
    canto (o jogo o desenha antes da arte); sem leitor, a célula que mudou não tem como ser provada."""
    out = set()
    for cell in cells:
        before, after = _cell(first, *cell), _cell(read, *cell)
        if np.array_equal(before, after):
            continue  # a mesma imagem: o mesmo número
        before_count, after_count = (None, None) if quantity is None else (quantity(before), quantity(after))
        if before_count is None or after_count is None or before_count != after_count:
            out.add(cell)
    return frozenset(out)


def loading_stack_changes(frame: np.ndarray, cells, pieces: list[Piece], quantity) -> frozenset:
    """Confere o número das pilhas cujo ícone carrega. Contador ilegível também pede releitura."""
    if quantity is None or not cells:
        return frozenset()
    changed = set()
    for piece in pieces:
        if piece.key is None or len(piece.cells) != 1 or piece.quantity is None:
            continue
        for cell in piece.cells & cells:
            if quantity(_cell(frame, *cell)) != piece.quantity:
                changed.add(cell)
    return frozenset(changed)


def _state(frame: np.ndarray, cell: tuple[int, int]) -> str:
    patch = _cell(frame, *cell).astype(np.int16)
    a, b = max(1, int(patch.shape[0] * 0.06)), max(3, int(patch.shape[0] * 0.2))
    corners = np.concatenate([patch[a:b, a:b].reshape(-1, 3), patch[-b:-a, -b:-a].reshape(-1, 3)])
    color = np.median(corners, axis=0)
    if color.max() - color.min() >= _TINTED:
        return "tinted"
    m = max(2, patch.shape[0] // 6)
    core = patch[m:-m, m:-m].mean(axis=2)
    if float(core.std()) < _EMPTY_STD:
        return "empty"
    return "box" if float(core.mean()) < _BOX_MAX_MEAN else "other"


def covered_cells(frame: np.ndarray, read_busy: frozenset, missing=(), changed=None) -> frozenset:
    """Células escondidas: sob a caixa do tooltip (ocupadas ou não na última leitura) e as ocupadas
    na última leitura que estão sem arte, entre as que mudaram desde ela (`changed`; None = todas).
    Parte escura e sem tingido de um item grande (armadura, soquetes) fica igual à última leitura e
    não é tooltip: nas capturas reais, 54 de 89 têm células assim. Célula vazia lisa não é escondida."""
    cells = changed if changed is not None else {(r, c) for r in range(ROWS) for c in range(COLS)}
    box = {cell for cell in cells if is_box(frame, cell)}
    return frozenset(box | (set(missing) & read_busy & set(cells)))


def compose(now: list[Piece], last: list[Piece], covered: frozenset, unreadable: frozenset) -> list[Piece] | None:
    """Peças da grade com as cobertas vindas da última leitura; None se não der para montar."""
    if not unreadable <= covered:
        return None  # há célula ilegível fora do tooltip: leitura parcial de verdade
    pieces = []
    for piece in now:
        if piece.cells & covered:
            if not piece.cells <= covered:
                return None  # peça cruza a borda do tooltip: não dá para separar
            continue  # o que está sob o tooltip agora não é lido
        pieces.append(piece)
    for piece in last:
        if piece.cells & covered:
            if not piece.cells <= covered:
                return None
            pieces.append(piece)
    return pieces


def inventory_of(pieces: list[Piece], *units: Inventory) -> Inventory:
    """Inventário das peças, com o valor unitário da primeira fonte que conhece cada item."""
    counts: dict[str, int] = {}
    for piece in pieces:
        if piece.key is not None:
            counts[piece.key] = counts.get(piece.key, 0) + piece.quantity
    out = {}
    for key, quantity in counts.items():
        unit = next((source[key].value_divine_unit for source in units if key in source), 0.0)
        out[key] = Stack(quantity, unit)
    return out
