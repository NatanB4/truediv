"""Coluna de moedas 1x1 que o contorno juntou numa peça só: volta a ser lida célula a célula.

O solver de contorno às vezes une duas ou três células 1x1 vizinhas (em geral uma coluna:
Scroll of Wisdom + Omen, waystones empilhadas) numa peça 1x2/1x3. Ela não é único (NOT_UNIQUE)
e, por ter mais de uma célula, não passava pelo leitor de moedas nem pelo MoneyReader: as moedas
sumiam (18 dos 27 monetários perdidos na amostra de medição).

Aqui só as peças NOT_UNIQUE em linha de 2 ou 3 células são relidas. Cada célula vale sozinha e só com
leitura confiante: o catálogo de moedas com confiança >= COIN_MIN ou, se ele não lê, o MoneyReader
com nota >= MONEY_MIN e folga >= MONEY_LEAD sobre a melhor arte não monetária. Depois de separar a peça,
células ocupadas sem identificação ficam para conferência. Peça sem nenhuma célula aceita fica como estava.

Waystones numa coluna seguem a mesma regra por célula. Se o painel esconde a arte e sobra o algarismo,
a célula ocupada fica para conferência.

Limiares tirados das peças NOT_UNIQUE multi-célula em uma amostra de desenvolvimento, conferidas à vista: as 111 leituras do catálogo eram moedas de verdade
(a menor com 0,87); no MoneyReader, as falsas eram todas Splinter of Esh em equipamento ou célula
vazia, com nota 0,65–0,69, e as verdadeiras tinham nota >= 0,75 e folga >= 0,245.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from .contracts import DetectedItem, SnapshotResult
from .footprint import Piece, Verdict
from .money_reader import MoneyHit
from .segmenter import Footprint
from .unique_money import common_gear

COIN_MIN = 0.85
MONEY_MIN = 0.75
MONEY_LEAD = 0.20
# Peça com texto ou caixa de tooltip por cima (a máscara que os únicos já usam): a caixa esconde a divisa e o
# contorno junta as células sem evidência, então a célula que mostra o fundo de célula ocupada num canto vale
# com a nota normal do MoneyReader (0,60 em vez de MONEY_MIN) e a mesma folga. Nas células de peças assim
# (amostras de medição) as três leituras novas são certas, com folga 0,21, 0,26 e 0,38
# (Exalted Orb sob o "ALT Inspect", Orb of Transmutation sob uma caixa, Artificer's Shard). Abaixo de
# MONEY_LEAD ficam 5 falsas ou duvidosas (0,06–0,13: ponta de um tapete, pedaços de equipamento, um orbe lido
# como outro) e 2 prováveis certas (0,17 e 0,19). Sem o fundo num canto fica de fora uma célula vazia debaixo
# das teclas do tooltip, que casava com Chaos Shard (0,62, folga 0,21).


def confident_coin(item: DetectedItem) -> bool:
    return item.art_read and item.confidence >= COIN_MIN


def reread(pieces: list[Piece], read_coins: Callable, read_money: Callable, is_money_hit: Callable,
           twins: Callable | None = None, covered: Callable | None = None,
           *, overlay_leftover: Callable | None = None):
    """Relê as peças candidatas: `read_coins(células)` -> SnapshotResult do leitor de moedas;
    `read_money(footprints 1x1)` -> leituras do MoneyReader; `twins(itens)` -> {(linha, coluna): MoneyHit}
    dos gêmeos de fora do catálogo confirmados (money_twins), aplicado às leituras do catálogo como no
    caminho normal. `covered(footprint)` devolve as células de peça coberta por texto ou tooltip que
    mostram o fundo de célula ocupada. Elas usam o piso normal e MONEY_LEAD. `overlay_leftover` exclui da
    conferência células explicadas pelo painel do tooltip.
    Mesmo retorno de split()."""
    cells = merged_cells(pieces)
    if not cells:
        return pieces, SnapshotResult(), {}
    coins = read_coins(cells)
    confirmed = twins(coins.items) if twins is not None else {}
    if confirmed:  # gêmeo de fora confirmado: a célula sai do catálogo e fica com a leitura do MoneyReader
        coins = replace(coins, items=[i for i in coins.items if (i.row, i.col) not in confirmed])
    read = {(i.row, i.col) for i in coins.items if confident_coin(i)}
    todo = [rc for rc in cells if rc not in read and rc not in confirmed]
    hits = dict(zip(todo, read_money([Footprint(c, r, 1, 1) for r, c in todo]))) if todo else {}
    hits.update(confirmed)
    loose = {rc for p in pieces if covered is not None and is_candidate(p) for rc in covered(p.footprint)}
    return split(pieces, coins, hits, is_money_hit, trusted=set(confirmed), loose=loose,
                 overlay_leftover=overlay_leftover)


def merged_cells(pieces: list[Piece]) -> list[tuple[int, int]]:
    """(linha, coluna) das células das peças NOT_UNIQUE com mais de uma célula."""
    return [(r, c) for p in pieces if is_candidate(p) for r, c in footprint_cells(p.footprint)]


def split(pieces: list[Piece], coins: SnapshotResult, hits: dict[tuple[int, int], MoneyHit | None],
          is_money_hit: Callable[[MoneyHit | None], bool], trusted: set[tuple[int, int]] = frozenset(),
          loose: set[tuple[int, int]] = frozenset(), *, overlay_leftover: Callable | None = None):
    """Peças relidas célula a célula. `coins`: leitor de moedas nas células de merged_cells; `hits`: MoneyReader
    nas células que o catálogo não aceitou (`trusted`: as que vêm do money_twins). Devolve (peças novas, leituras do
    catálogo aceitas e células para conferência, leituras do MoneyReader aceitas por Footprint 1x1).
    `loose`: células ocupadas de peças com texto ou tooltip por cima."""
    occupied = {(i.row, i.col): i for i in coins.items}
    accepted = {rc: i for rc, i in occupied.items() if confident_coin(i)}
    # `trusted`: gêmeos de fora já confirmados pelo money_twins (a regra deles vale, como no caminho normal)
    money = {rc: h for rc, h in hits.items() if rc not in accepted and is_money_hit(h)
             and (rc in trusted or (h.score >= MONEY_MIN and h.score - h.other >= MONEY_LEAD)
                  or (rc in loose and h.score - h.other >= MONEY_LEAD))}
    out, ready, unread = [], {}, {}
    for p in pieces:
        cells = footprint_cells(p.footprint) if is_candidate(p) else []
        if not any(rc in accepted or rc in money for rc in cells):
            out.append(p)
            continue
        for rc in cells:
            r, c = rc
            piece = Piece(Footprint(c, r, 1, 1), (), -1.0)
            if rc in money:
                out.append(piece)
                ready[piece.footprint] = money[rc]
            elif (rc in occupied and rc not in accepted and not common_gear(piece, hits.get(rc))
                  and (overlay_leftover is None or not overlay_leftover(rc))):
                # Mantém o recorte para conferência sem reaplicar o limiar normal do leitor monetário.
                unread[rc] = replace(occupied[rc], item_id=None, name=None, value_divine_unit=None,
                                     value_divine_total=None, value_exalted_total=None)
    items = accepted | unread
    priced = [i for i in accepted.values() if i.item_id]
    kept = replace(coins, items=[items[rc] for rc in sorted(items)], empty_cells=0,
                   unrecognized_cells=len(items) - len(priced),
                   total_divine=sum(i.value_divine_total for i in priced),
                   total_exalted=sum(i.value_exalted_total for i in priced))
    return out, kept, ready


def is_candidate(p: Piece) -> bool:
    """Peça em linha de 2 ou 3 células e não única."""
    return in_line(p.footprint) and p.verdict is Verdict.NOT_UNIQUE


def in_line(f: Footprint) -> bool:
    """Forma em linha de 2 ou 3 células (1x2, 1x3, 2x1, 3x1). Nas amostras de medição, todas as leituras
    aceitas vinham dessas formas; 2x2, 2x3, 2x4 e 1x4 (3.376 de 4.486 células relidas, quase tudo
    equipamento) não deram nenhuma e só custavam tempo."""
    return min(f.width, f.height) == 1 and max(f.width, f.height) in (2, 3)


def footprint_cells(f: Footprint) -> list[tuple[int, int]]:
    """(linha, coluna) das células de uma peça, linha a linha."""
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]
