"""Confere se os ícones do inventário terminaram de carregar (grade 12x5 recortada).

Depois de um loading o jogo desenha primeiro o fundo tingido das células ocupadas,
os encaixes de gema, o número da pilha e o texto de tier ("XIV"); a arte dos itens
chega depois, item a item. Uma célula ocupada conta como "com arte" quando sobra
desenho depois de tirar esses enfeites. Célula com texto e sem arte é item ainda
carregando. Célula lisa só é aceita como parte de um item grande (o cabo de um cajado
não cobre todas as células): o contorno dos itens (DividerModel) a põe na mesma peça de
uma célula com arte, ligada por divisas internas com logit > LINK_LOGIT, e a parte lisa
não pode ser uma faixa inteira da borda da peça (isso é um item sem ícone que o contorno
juntou ao vizinho com arte: 1x1 + 1x1 vira 1x2, 1x3 + 1x3 vira 2x3). O jogo desenha a
divisória da grade também dentro do item, então a divisória sozinha não separa itens.

Calibrado com inventários rotulados em 1080p: 66/66 completas aceitas e 0/11
incompletas. Incompletas sintéticas (peças inteiras do contorno trocadas por células
reais sem ícone, com o texto mantido): 0/1188 aceitas; com uma única peça apagada, 4/1040,
todas com a célula apagada sem tingido (igual a uma célula vazia, defeito do gerador).
"""

from dataclasses import dataclass
from functools import cache

import cv2
import numpy as np

from truediv.divider import DividerModel
from truediv.grid_shapes import Edge, Footprint
from truediv.segmenter import solve

REF_W, REF_H = 630, 262  # grade do inventário em 1080p: limiares em pixels desta escala
_MARGIN = 4  # divisórias e moldura da célula ficam fora da conta
_TINTED = 10  # fundo de célula ocupada é tingido (azul/vermelho); o vazio é cinza
_ART_DIFF = 25  # pixel de arte: canal a mais de 25 níveis do fundo (cabo escuro e fino ainda conta)
ART_MIN = 0.01  # célula sem arte: menos de 1% de pixels de arte (as sem ícone reais ficam abaixo)
MAX_BLANK = 0.30  # completas têm até 17% de células lisas; incompletas, de 65% a 100%
_GLYPH_AREA, _GLYPH_SIDE = 90, 16  # um algarismo ou letra do texto, não um pedaço de arte
_TEXT_PIXELS = 10  # pixels de letra alta numa célula sem arte: item ainda sem ícone
# Encaixe de gema vazio: aro claro e sem cor entre r=14 e 18 px, miolo escuro e cinza.
_RING_CONTRAST, _RING_CHROMA, _CORE_GRAY, _CORE_CHROMA = 35, 45, 22, 12
_SOCKET_RADIUS = 21
# Divisa interna que liga a célula lisa à arte do mesmo item: partes lisas reais de itens
# grandes ficam em 2,5-2,6; uma célula sem ícone colada a outro item, até ~1,8.
LINK_LOGIT = 1.0


def _disk(radius: int) -> np.ndarray:
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return (x * x + y * y <= radius * radius).astype(np.uint8)


def _annulus(r0: float, r1: float, size: int = 23) -> np.ndarray:
    y, x = np.mgrid[-size:size + 1, -size:size + 1]
    d = np.sqrt(x * x + y * y)
    kernel = ((d >= r0) & (d <= r1)).astype(np.float32)
    return kernel / kernel.sum()


_RING, _INNER, _OUTER, _CORE = _annulus(14, 18), _annulus(7, 11.5), _annulus(20, 23), _annulus(0, 10)


def _cell_bounds():
    for row in range(5):
        for col in range(12):
            yield (row, col), (round(row * REF_H / 5), round((row + 1) * REF_H / 5),
                               round(col * REF_W / 12), round((col + 1) * REF_W / 12))


def _text_zones() -> tuple[np.ndarray, np.ndarray]:
    """Cantos onde ficam o número da pilha (topo esquerdo) e o tier em algarismo romano."""
    stack = np.zeros((REF_H, REF_W), bool)
    tier = np.zeros_like(stack)
    for _, (y0, y1, x0, x1) in _cell_bounds():
        h, w = y1 - y0, x1 - x0
        stack[y0:y0 + round(h * 0.42), x0:x0 + round(w * 0.55)] = True
        tier[y1 - round(h * 0.42):y1, x1 - round(w * 0.5):x1] = True
    return stack, tier


_STACK_ZONE, _TIER_ZONE = _text_zones()
_ZONES = _STACK_ZONE | _TIER_ZONE


def _components(mask: np.ndarray, keep) -> np.ndarray:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    chosen = np.zeros(n, bool)
    chosen[1:] = keep(stats[1:])
    return chosen[labels]


def _glyphs(mask: np.ndarray) -> np.ndarray:
    return _components(mask, lambda s: (s[:, cv2.CC_STAT_AREA] <= _GLYPH_AREA)
                       & (s[:, cv2.CC_STAT_HEIGHT] <= _GLYPH_SIDE) & (s[:, cv2.CC_STAT_WIDTH] <= _GLYPH_SIDE))


def _tall(mask: np.ndarray) -> np.ndarray:
    return _components(mask, lambda s: (s[:, cv2.CC_STAT_HEIGHT] >= 7) & (s[:, cv2.CC_STAT_AREA] >= 10))


@dataclass(frozen=True)
class ArtReport:
    busy: int  # células ocupadas (fundo tingido)
    blank: int  # ocupadas sem arte, explicadas ou não
    missing: tuple[tuple[int, int], ...]  # (linha, coluna) das ocupadas sem arte e sem explicação
    stack_missing: int = 0  # células sem arte com contador branco visível

    @property
    def ratio(self) -> float:
        return self.blank / self.busy if self.busy else 0.0

    @property
    def ready(self) -> bool:
        return not self.missing and self.ratio <= MAX_BLANK


def _overlays(img: np.ndarray, i16: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Máscara dos enfeites (encaixes vazios, número da pilha, tier) e das letras altas."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    chroma = (i16.max(axis=2) - i16.min(axis=2)).astype(np.float32)
    contrast = cv2.filter2D(gray, -1, _RING) - np.maximum(cv2.filter2D(gray, -1, _INNER),
                                                          cv2.filter2D(gray, -1, _OUTER))
    sockets = ((contrast > _RING_CONTRAST) & (cv2.filter2D(chroma, -1, _RING) < _RING_CHROMA)
               & (cv2.filter2D(gray, -1, _CORE) < _CORE_GRAY) & (cv2.filter2D(chroma, -1, _CORE) < _CORE_CHROMA))
    blue, green, red = i16[..., 0], i16[..., 1], i16[..., 2]
    red_text = _glyphs((red > 140) & (red - np.maximum(blue, green) > 90))  # "XIV" em vermelho
    white_text = _glyphs((i16.min(axis=2) > 150) & _ZONES)  # pilha e tier em branco
    hidden = cv2.dilate(sockets.astype(np.uint8), _disk(_SOCKET_RADIUS)) > 0
    hidden |= cv2.dilate((red_text | white_text).astype(np.uint8), _disk(3)) > 0
    white_letters = _tall(white_text)
    return hidden, _tall(red_text) | white_letters, white_letters & _STACK_ZONE


@cache
def _divider() -> DividerModel:
    return DividerModel.load()


def _reference(frame: np.ndarray) -> np.ndarray:
    if frame.shape[:2] == (REF_H, REF_W):
        return frame
    shrink = frame.shape[1] > REF_W
    return cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)


def art_report(frame: np.ndarray) -> ArtReport:
    """Decide se a grade está completa: `ready` só sem célula ocupada sem arte explicada."""
    img = _reference(frame)
    busy, logits = _divider().predict(img)
    cells, stack_missing = _cell_art(img)
    return _explain(cells, solve(busy, logits), logits, stack_missing)


def cell_art(frame: np.ndarray) -> dict[tuple[int, int], tuple[int, bool, bool]]:
    """(linha, coluna) das células ocupadas -> (canal do tingido, tem arte, tem texto alto)."""
    return _cell_art(_reference(frame))[0]


def _cell_art(img: np.ndarray) -> tuple[dict[tuple[int, int], tuple[int, bool, bool]], int]:
    i16 = img.astype(np.int16)
    hidden, letters, stack_letters = _overlays(img, i16)
    cells = {}
    stack_missing = 0
    for key, (y0, y1, x0, x1) in _cell_bounds():
        cell = i16[y0:y1, x0:x1]
        corners = np.concatenate([cell[3:10, 3:10].reshape(-1, 3), cell[-10:-3, -10:-3].reshape(-1, 3)])
        color = np.median(corners, axis=0)
        if color.max() - color.min() < _TINTED:
            continue
        m = _MARGIN
        art = (np.abs(cell[m:-m, m:-m] - color).max(axis=2) > _ART_DIFF) & ~hidden[y0 + m:y1 - m, x0 + m:x1 - m]
        has_art = float(art.mean()) >= ART_MIN
        has_text = int(letters[y0:y1, x0:x1].sum()) >= _TEXT_PIXELS
        cells[key] = (int(np.argmax(color)), has_art, has_text)
        if not has_art and has_text:
            counter = stack_letters[y0:y1, x0:x1]
            # O contador fica afastado da borda, ao contrário de fragmentos de armas longas.
            if not (counter[:m].any() or counter[:, :m].any()) and int(counter.sum()) >= _TEXT_PIXELS:
                stack_missing += 1
    return cells, stack_missing


def _edge_strips(piece: Footprint) -> list[set[tuple[int, int]]]:
    """Faixas inteiras da borda da peça: n linhas de cima ou de baixo, n colunas de um lado."""
    rows = range(piece.row, piece.row + piece.height)
    cols = range(piece.col, piece.col + piece.width)
    strips = []
    for n in range(1, piece.height):
        strips += [{(r, c) for r in rows[:n] for c in cols}, {(r, c) for r in rows[-n:] for c in cols}]
    for n in range(1, piece.width):
        strips += [{(r, c) for r in rows for c in cols[:n]}, {(r, c) for r in rows for c in cols[-n:]}]
    return strips


def _explain(cells: dict[tuple[int, int], tuple[int, bool, bool]], pieces: list[Footprint],
             logits: dict[Edge, float], stack_missing: int = 0) -> ArtReport:
    """Célula sem arte fica sem explicação se tem texto ou se nenhuma célula com arte da
    mesma peça se liga a ela por divisas internas fortes."""
    blank = {k for k, v in cells.items() if not v[1]}
    missing = {k for k in blank if cells[k][2]}  # texto sem ícone: item carregando
    for piece in pieces:
        members = [(r, c) for r in range(piece.row, piece.row + piece.height)
                   for c in range(piece.col, piece.col + piece.width) if (r, c) in cells and (r, c) not in missing]
        parent = {k: k for k in members}

        def find(k):
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        for r, c in members:
            for kind, neighbor in (("v", (r, c + 1)), ("h", (r + 1, c))):
                if neighbor in parent and logits[(kind, r, c)] > LINK_LOGIT:
                    parent[find((r, c))] = find(neighbor)
        with_art = {find(k) for k in members if k not in blank}
        missing |= {k for k in members if k in blank and find(k) not in with_art}
        flat = {k for k in members if k in blank}
        if flat and flat in _edge_strips(piece):
            missing |= flat
    return ArtReport(len(cells), len(blank), tuple(sorted(missing)), stack_missing)


def blank_ratio(frame: np.ndarray) -> float:
    """Fração das células ocupadas sem arte (o leitor passivo compara com MAX_BLANK)."""
    return art_report(frame).ratio


def icons_ready(frame: np.ndarray) -> bool:
    """Nenhuma célula ocupada sem arte explicada e no máximo MAX_BLANK de células lisas."""
    return art_report(frame).ready
