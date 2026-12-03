"""Escolha entre leituras do stack: a mais longa que estende a melhor com os mesmos glifos à frente.

A nota de uma leitura premia pouco cada dígito a mais (0,075). Quando o 0 encosta na arte (Exalted Orb "20"),
a leitura só do "2" sai quase perfeita e passa à frente de "20", que tem um glifo menos limpo. Se uma leitura
com mais dígitos começa pelos mesmos glifos da melhor (mesma posição) e perde no máximo MAX_EXTENSION_DROP de
nota, ela fica: o glifo a mais já passou pelo casamento de dígito.

Origem do limiar (na amostra de medição lotes 02/03, Exalted "20" lido 2): as leituras "20" ficaram 0,010 a 0,015 abaixo da
do "2" sozinho. Corte em 0,05; na paridade dos 439 inventários (12 nativos + 427 web) nenhuma leitura certa
mudou.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from truediv.stack_glyphs import Glyph

MAX_EXTENSION_DROP = 0.05
_SAME_EDGE_PX = 2  # mesma posição: bordas esquerda e direita a até 2 px


def _same_place(a: Glyph, b: Glyph) -> bool:
    return abs(a.x - b.x) <= _SAME_EDGE_PX and abs(a.right - b.right) <= _SAME_EDGE_PX


def extend_reading(
    quantity: int, score: float, glyphs: list[Glyph], readings: list[tuple[int, float, list[Glyph]]],
) -> tuple[int, float, list[Glyph]]:
    """(quantidade, nota, glifos) da leitura escolhida: a melhor, ou a extensão dela de maior nota."""
    size = len(str(quantity))
    longer = [
        (other, value, other_glyphs)
        for value, other, other_glyphs in readings
        if len(str(value)) > size and other >= score - MAX_EXTENSION_DROP and len(other_glyphs) > size
        and all(_same_place(a, b) for a, b in zip(glyphs[:size], other_glyphs[:size]))
    ]
    if not longer:
        return quantity, score, glyphs
    other, value, other_glyphs = max(longer, key=lambda r: r[0])
    return value, other, other_glyphs
