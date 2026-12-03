"""Selo de qualidade de cada leitura do inventário: completa, parcial ou falha.

Só a leitura completa vira base ou conta loot (regras em `truediv/runs.py`). Parcial:
alguma célula ocupada sem arte (ícone que não carregou) ou uma peça que o leitor não
conseguiu classificar nem como item de valor nem como equipamento comum. Falha: a
captura não trouxe a grade.

Célula sem arte: fundo tingido (ocupada) e miolo liso, sem os cantos de texto (pilha no
alto à esquerda, tier embaixo à direita). Uma peça 1x1 nunca tem o miolo liso; numa peça
maior, partes lisas são normais (cabo de maça, borda de escudo): ela só conta como sem
arte quando todas as células estão lisas.

Peça incerta que já estava, com o mesmo recorte, na leitura anterior não deixa a leitura
parcial: o leitor é determinístico, então ela segue fora do inventário lido nas duas
pontas e não vira loot. Sem isso, um item desconhecido parado na bolsa travaria a base
para sempre. A peça incerta nova (primeira vez que aparece) deixa a leitura parcial; a
próxima leitura com a mesma grade já é completa.
"""

from dataclasses import dataclass, field
from enum import StrEnum

import cv2
import numpy as np

from truediv.contracts import SnapshotResult
from truediv.segmenter import Footprint

ROWS, COLS = 5, 12
_TINTED = 10  # fundo de célula ocupada é tingido (azul/vermelho/verde); o vazio é cinza
_FLAT = 10  # miolo com desvio padrão abaixo disso: célula sem arte
_THUMB = 24  # lado da miniatura por célula
SAME_DELTA = 6.0  # diferença média até a qual dois recortes são o mesmo item (como em unknown_cells)


class Quality(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True)
class Assessment:
    quality: Quality
    uncertain: int = 0  # peças que podem ser item de valor sem leitura
    blank: int = 0  # peças ocupadas sem arte
    gear: int = 0  # equipamento comum (não conta como não reconhecido)
    reason: str | None = None
    new_uncertain: int = 0  # incertas que não estavam na leitura anterior
    # Miniaturas das peças incertas desta leitura (para a próxima saber quais já estavam).
    thumbs: tuple = field(default=(), compare=False, repr=False)
    # Células que esta leitura não leu: sem arte sem explicação e peças incertas novas.
    unreadable: frozenset = field(default=frozenset(), compare=False)

    @property
    def complete(self) -> bool:
        return self.quality is Quality.COMPLETE


def failed(reason: str) -> Assessment:
    return Assessment(Quality.FAILED, reason=reason)


def flat_cells(frame: np.ndarray) -> set[tuple[int, int]]:
    """Células ocupadas (cantos tingidos) com o miolo liso, fora os cantos de texto."""
    h, w = frame.shape[:2]
    cw, ch = w / COLS, h / ROWS
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    out = set()
    for r in range(ROWS):
        for c in range(COLS):
            y0, y1, x0, x1 = round(r * ch), round((r + 1) * ch), round(c * cw), round((c + 1) * cw)
            cell = frame[y0:y1, x0:x1].astype(np.int16)
            a, b = max(1, int(cell.shape[0] * 0.06)), max(3, int(cell.shape[0] * 0.2))
            corners = np.concatenate([cell[a:b, a:b].reshape(-1, 3), cell[-b:-a, -b:-a].reshape(-1, 3)])
            color = np.median(corners, axis=0)
            if color.max() - color.min() < _TINTED:
                continue
            core = gray[y0:y1, x0:x1]
            height, width = core.shape
            m = max(2, int(height * 0.15))
            mask = np.zeros((height, width), bool)
            mask[m:height - m, m:width - m] = True
            mask[:round(height * 0.38), :round(width * 0.42)] = False
            mask[round(height * 0.62):, round(width * 0.55):] = False
            pixels = core[mask]
            if pixels.size and float(pixels.std()) < _FLAT:
                out.add((r, c))
    return out


def _cells(f: Footprint) -> list[tuple[int, int]]:
    return [(r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)]


def _with_art(f: Footprint, flat: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """Células lisas que a peça explica (peça maior que 1x1 com arte em outra célula).

    Não explica o que é marca de célula apagada que o segmentador juntou a um item vizinho:
    coluna inteira lisa; linha inteira lisa em peça de até 2 linhas; a linha de cima inteira
    lisa; e, em peça de 1 coluna, célula lisa fora da última linha. Nas 95 grades completas
    reais, linha lisa só aparece em itens de 3 ou 4 linhas (arco, cajado), nunca na linha de
    cima (em peça de 1 coluna, só na última), e coluna lisa nunca aparece."""
    cells = _cells(f)
    if len(cells) == 1 or all(cell in flat for cell in cells):
        return set()
    rows = range(f.row, f.row + f.height)
    cols = range(f.col, f.col + f.width)
    bottom = f.row + f.height - 1
    bare_cols = {c for c in cols if all((r, c) in flat for r in rows)}
    bare_rows = {r for r in rows if all((r, c) in flat for c in cols)
                 and (f.height <= 2 or r == f.row or (f.width == 1 and r != bottom))}
    return {(r, c) for r, c in cells if c not in bare_cols and r not in bare_rows}


def _thumb(frame: np.ndarray, f: Footprint) -> np.ndarray:
    h, w = frame.shape[:2]
    y0, y1 = round(f.row * h / ROWS), round((f.row + f.height) * h / ROWS)
    x0, x1 = round(f.col * w / COLS), round((f.col + f.width) * w / COLS)
    gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, (_THUMB * f.width, _THUMB * f.height), interpolation=cv2.INTER_AREA).astype(np.float32)


def _known(thumb: np.ndarray, known: list[np.ndarray]) -> bool:
    """Mesmo recorte numa leitura anterior (em qualquer posição); cada uma casa uma vez."""
    for i, old in enumerate(known):
        if old.shape == thumb.shape and float(np.abs(old - thumb).mean()) <= SAME_DELTA:
            known.pop(i)
            return True
    return False


def assess(frame: np.ndarray, result: SnapshotResult,
           others: tuple[tuple[Footprint, bool], ...] | None, known: tuple = (),
           values: tuple[Footprint, ...] = ()) -> Assessment:
    """Qualidade de uma grade lida.

    `others`: peças sem item de valor do leitor de únicos (contorno, é equipamento comum?);
    None quando só o leitor de moedas rodou. `known`: miniaturas das peças incertas da
    leitura anterior (`Assessment.thumbs`). `values`: contornos das peças que o leitor de
    únicos reconheceu como item de valor.

    `blank` conta células sem arte. Toda célula 1x1 lisa conta, mesmo "reconhecida": uma
    célula apagada pode casar com um monetário liso (caso real 134008, lida como Splinter of
    Esh) e o segmentador às vezes nem a vê como ocupada. Só não conta a célula lisa dentro de
    uma peça maior que tem arte em outra célula (`_with_art`): nas grades completas reais há equipamento
    com até 75% das células lisas (arco, cajado na diagonal), o mesmo que um capacete só com
    os soquetes desenhados (67%); esse caso fica para as outras células do quadro, que
    carregam juntas."""
    flat = flat_cells(frame)
    explained: set[tuple[int, int]] = set()
    for footprint in list(values) + [f for f, _ in others or ()]:
        explained.update(_with_art(footprint, flat))
    blank = len(flat - explained)
    if others is None:
        # Sem o leitor de únicos não há como separar equipamento de item de valor: só a
        # célula sem arte deixa a leitura parcial; as outras contam como incertas no log.
        uncertain = sum(1 for item in result.items if item.item_id is None and (item.row, item.col) not in flat)
        quality = Quality.PARTIAL if blank else Quality.COMPLETE
        return Assessment(quality, uncertain, blank, 0, "células sem arte" if blank else None,
                          unreadable=frozenset(flat - explained))
    uncertain = gear = 0
    left, thumbs, fresh, unread = list(known), [], 0, set(flat - explained)
    for footprint, common in others:
        cells = _cells(footprint)
        if all(cell in flat for cell in cells):
            continue  # sem arte: já contada em `blank`
        if common:
            gear += 1
        else:
            uncertain += 1
            thumb = _thumb(frame, footprint)
            thumbs.append(thumb)
            if not _known(thumb, left):
                fresh += 1
                unread.update(cells)
    reasons = [text for count, text in ((blank, "células sem arte"), (fresh, "itens sem leitura")) if count]
    quality = Quality.PARTIAL if reasons else Quality.COMPLETE
    return Assessment(quality, uncertain, blank, gear, " e ".join(reasons) or None, fresh, tuple(thumbs),
                      frozenset(unread))
