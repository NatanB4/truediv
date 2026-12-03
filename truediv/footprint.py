"""Experimento: se cada item recortado da grade é único, qual e quanto vale.

1. Lista curta e evidência por pixel (NCC alinhado com o ícone de cada candidata): `unique_art.UniqueArt`,
   reexportada aqui com as constantes dela.
2. Decisão pelo NCC absoluto da melhor candidata: >= UNIQUE_MIN único;
   >= UNIQUE_MIN − AMBIGUOUS_BAND ambíguo; abaixo, não é único. Itens comuns ficam
   bem abaixo porque a lista só tem artes de único e a arte do único é exclusiva.
3. Nomes candidatos: artes com NCC até SAME_ART_GAP da melhor (tábuas únicas só
   mudam o desenho do meio); o preço é o menor entre elas.
4. Nome confiável (Piece.named): o único continua único, mas sai sem nome e sem valor ("único não
   identificado") quando a arte não é forte (NCC < NAME_MIN) e uma arte de OUTRO nome fica a menos de
   RIVAL_GAP. É a parte comum às duas que casou (a pedra das tábuas únicas), não o desenho.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

import cv2
import numpy as np

from .quote_age import AgedPrices
from .segmenter import COLS, ROWS, DividerModel, Footprint
from .unique_art import (  # noqa: F401  (reexportados: a lista curta e o NCC moram em unique_art.py)
    CASCADE_MARGIN, CASCADE_MIN_CELLS, ENSEMBLE_CASCADE, ENSEMBLE_CASCADE_MIN, FEATURE_CACHE_SIZE, FILL_RADIUS,
    FUSED_CACHE_SIZE, OPEN_BELOW, RECALL_BLOCKED, SCORED_CACHE_SIZE, SKIP_MARGIN, TOOLTIP_COVER, TOOLTIP_MARGIN, TOP,
    WIDE, UniqueArt)
from .unique_match import Calibration

__all__ = ["Footprint", "Piece", "UniqueArt", "UniquePrices", "Verdict", "draw", "identify", "segment"]

UNIQUE_MIN = Calibration.load().unique_min  # NCC absoluto; calibrado no gabarito (unique_calibration.json)
AMBIGUOUS_BAND = 0.05  # Com o veto monetário, 0,05 mostra menos dúvidas sem perder único
SAME_ART_GAP = 0.02
# Nome não confiável: as duas condições juntas. Medido nas 599 peças com veredito de único dos conjuntos de
# desenvolvimento e nos 439 inventários da paridade (2026-11-27): as 6 aparições da tábua única de arte fora do
# catálogo (espiral com três pontos vermelhos; uma delas confirmada única pelo usuário no nativo inv11) têm NCC
# 0,747–0,774 e rival a 0,000–0,032, e saíam como Wraeclast Besieged, Cruel Hegemony ou The Grand Project. Os
# únicos certos com rival perto têm arte forte: Cruel Hegemony 0,842 (rival a 0,049) e Guiding Palm of the Heart
# 0,898 (rival "Guiding Palm" a 0,033); só a regra da rival, sem o NCC, derrubava os dois (tentativa do r3).
NAME_MIN = 0.80  # arte forte: o mesmo valor de hypotheses.STRONG_MIN
RIVAL_GAP = 0.05
SUGGESTIONS = 4  # nomes sugeridos para o único não identificado


class Verdict(Enum):
    UNIQUE = "único"
    AMBIGUOUS = "ambíguo"
    NOT_UNIQUE = "não é único"


@dataclass(frozen=True)
class Piece:
    footprint: Footprint
    names: tuple[str, ...]  # nomes de único candidatos (artes quase empatadas), do mais parecido
    score: float  # NCC alinhado da melhor arte de único (−1 se não há candidata)
    rival: float = -1.0  # NCC da melhor arte de único de outro nome (−1 se não há)
    suggestions: tuple[str, ...] = ()  # nomes das artes avaliadas, da mais parecida (para o não identificado)

    @property
    def named(self) -> bool:
        """O nome da melhor arte é confiável (ver NAME_MIN e RIVAL_GAP). Só faz sentido com veredito de único."""
        return self.score >= NAME_MIN or self.score - self.rival >= RIVAL_GAP

    @property
    def verdict(self) -> Verdict:
        if not self.names or self.score < UNIQUE_MIN - AMBIGUOUS_BAND:
            return Verdict.NOT_UNIQUE
        return Verdict.UNIQUE if self.score >= UNIQUE_MIN else Verdict.AMBIGUOUS

    @property
    def name(self) -> str:
        return self.names[0] if self.names else ""


def identify(grid: np.ndarray, found: list[Footprint], art: UniqueArt, on_piece=None) -> list[Piece]:
    """`on_piece(peça)`: chamado assim que cada peça é decidida (o leitor dispara a 2ª
    evidência dos candidatos a único em paralelo com o NCC das peças seguintes)."""
    art.shortlists(grid, found)  # uma chamada da CNN para todos
    pieces = []
    for f in found:
        scored = art.best(grid, f)
        if not scored:
            pieces.append(Piece(f, (), -1.0))
            continue
        top = scored[0][0]
        near = [k for v, k in scored if v >= top - SAME_ART_GAP]
        names = tuple(dict.fromkeys(n for k in near for n in art.head.names[k]))
        best_names = set(art.head.names[scored[0][1]])
        rival = max((v for v, k in scored[1:] if not best_names & set(art.head.names[k])), default=-1.0)
        suggestions = tuple(dict.fromkeys(n for _, k in scored for n in art.head.names[k]))[:SUGGESTIONS]
        pieces.append(Piece(f, names, top, rival, suggestions))
        if on_piece is not None:
            on_piece(pieces[-1])
    return pieces


def segment(grid: np.ndarray, art: UniqueArt, divider: DividerModel | None = None,
            skip: frozenset = frozenset()) -> list[Piece]:
    """Contorno (com a arte corrigindo itens partidos) e identificação. Células 1x1 em
    `skip` (já reconhecidas pelo leitor de moedas) não passam pelo teste de único."""
    divider = divider or DividerModel.load()

    def tested(found: list[Footprint]) -> list[Footprint]:
        return [f for f in found if not (f.width * f.height == 1 and (f.row, f.col) in skip)]

    found = divider.segment(grid, art=lambda cands, pieces: art.scores(grid, cands, also=tested(pieces)),
                            art_min=UNIQUE_MIN)
    return identify(grid, tested(found), art)


class UniquePrices:
    """Cotação de cada nome de único a partir do feed (o menor preço entre as bases e
    variantes com o mesmo nome; corrompidos e cotações velhas ficam de fora, `quote_age`)."""

    def __init__(self, payload: dict, unique_names: dict[str, str], now: datetime | None = None,
                 moment: Callable[[], datetime | None] | None = None) -> None:
        self._prices = AgedPrices(now, moment)
        for row in payload.get("quotes", {}).values():
            name = unique_names.get(row.get("item_id", ""))
            if name and not row.get("corrupted"):
                self._prices.add(name, row.get("value_divine"), row.get("fetched_at"))

    @property
    def by_name(self) -> dict[str, float]:
        """As cotações que valem agora."""
        return self._prices.all_valid()

    def value(self, piece: Piece) -> float | None:
        """Menor cotação entre os candidatos de um único confirmado; None se não houver, ou se o candidato
        mais barato é um cuja cotação venceu (o preço de outro, mais caro, não vale por ele)."""
        if piece.verdict is not Verdict.UNIQUE or not piece.named:
            return None  # sem nome confiável não há cotação: o único não identificado fica sem valor
        quotes = {n: self._prices.valid(n) for n in piece.names}
        best = min((v for v in quotes.values() if v is not None), default=None)
        expired = (self._prices.last(n) for n, v in quotes.items() if v is None)
        return None if best is None or any(v is not None and v < best for v in expired) else best


def draw(grid: np.ndarray, pieces: list[Piece]) -> np.ndarray:
    """Imagem de conferência: magenta = único, laranja = ambíguo, verde = outro item
    grande, amarelo = 1x1. Cada item ganha um número (na ordem de `pieces`)."""
    colors = {Verdict.UNIQUE: (255, 0, 255), Verdict.AMBIGUOUS: (0, 140, 255)}
    out = grid.copy()
    h, w = grid.shape[:2]
    cw, ch = w / COLS, h / ROWS
    for n, p in enumerate(pieces, 1):
        f = p.footprint
        color = colors.get(p.verdict, (60, 255, 60) if f.width * f.height > 1 else (0, 220, 255))
        p0 = (round(f.col * cw) + 1, round(f.row * ch) + 1)
        p1 = (round((f.col + f.width) * cw) - 1, round((f.row + f.height) * ch) - 1)
        cv2.rectangle(out, p0, p1, color, 2)
        scale = max(0.4, ch / 80)
        org = (p0[0] + 4, p0[1] + round(22 * scale / 0.6))
        cv2.putText(out, str(n), org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 4)  # contorno preto: legível em qualquer arte
        cv2.putText(out, str(n), org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2)
    return out
