"""Leituras da releitura célula a célula (split_pieces) adiantadas num trabalhador, em paralelo com o NCC.

O `split_pieces.reread` roda no fim do caminho do motor, na thread principal: lê as células das peças
NOT_UNIQUE em linha (1x2, 1x3) no leitor de moedas e, as que ele não aceita, no MoneyReader (~22 ms por
captura nativa). Este módulo faz as mesmas leituras antes, num trabalhador da pool, enquanto a thread principal
identifica as peças: as peças em linha que a CNN já descarta como comuns (margem abaixo de SKIP_MARGIN: o NCC
nem roda, a peça sai NOT_UNIQUE) vão logo depois da lista curta, e as outras assim que o NCC as decide
(o `on_piece` do identify). Elas só enchem os caches por pixels que o reread já consulta (leitor de moedas, gêmeos,
líquidos e MoneyReader), então a releitura dá exatamente o mesmo resultado: quando ela roda, as leituras
saem do cache. Se o 2º passo do contorno refaz as peças, o que foi lido à toa só custou tempo do trabalhador.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import Future

from .footprint import SKIP_MARGIN, Piece
from .segmenter import Footprint
from .split_pieces import confident_coin, footprint_cells, in_line, is_candidate


def common_cells(footprints: list[Footprint], shortlists: Callable, margin: Callable) -> list[tuple[int, int]]:
    """Células das peças em linha que a CNN já descarta (sem candidata do tamanho ou margem abaixo de
    SKIP_MARGIN): o identify as dá como NOT_UNIQUE sem NCC. `shortlists(footprints)` e `margin(f)`: os do
    UniqueArt. É só uma previsão para adiantar leitura: errar custa tempo, não resultado."""
    line = [f for f in footprints if in_line(f)]
    if not line:
        return []
    return [rc for f, r in zip(line, shortlists(line)) if not r or margin(f) < SKIP_MARGIN
            for rc in footprint_cells(f)]


def candidate_cells(piece: Piece) -> list[tuple[int, int]]:
    """(linha, coluna) das células da peça, se o reread vai relê-la (NOT_UNIQUE em linha de 2 ou 3); senão []."""
    return footprint_cells(piece.footprint) if is_candidate(piece) else []


def warm(cells: list[tuple[int, int]], read_coins: Callable, read_money: Callable,
         twins: Callable | None = None) -> None:
    """As leituras do reread nessas células, na mesma ordem (catálogo de moedas, gêmeos e líquidos, e o
    MoneyReader nas que o catálogo não aceitou), só para encher os caches."""
    if not cells:
        return
    coins = read_coins(cells)
    confirmed = twins(coins.items) if twins is not None else {}
    read = {(i.row, i.col) for i in coins.items if confident_coin(i)}
    todo = [rc for rc in cells if rc not in read and rc not in confirmed]
    if todo:
        read_money([Footprint(c, r, 1, 1) for r, c in todo])


def settle(jobs: Iterable[Future]) -> None:
    """Antes do reread: adiantamento que nem começou sai da fila (o reread lê sozinho); o que começou,
    espera terminar, para não ler duas vezes. Erro no adiantamento não muda nada: o reread lê de novo."""
    running = [job for job in jobs if not job.cancel()]  # primeiro tira da fila todos os que não começaram
    for job in running:
        job.exception()
