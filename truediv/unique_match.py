"""Comparação por pixel alinhada entre o recorte do inventário e o ícone de uma arte.

O ícone do catálogo é redimensionado como o jogo o desenha (escala calibrada por
tamanho em `unique_calibration.json`) e comparado por correlação normalizada (NCC)
em meia resolução, com deslocamento de ±1 px. Ficam fora da comparação: os sockets
(círculos escuros que cobrem a arte) e, nos frascos 1x2, o líquido (o ícone vem
cheio; no inventário o nível varia).
"""

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .image_file import read_image
from .segmenter import COLS, ROWS, Footprint

CALIBRATION_PATH = Path(__file__).with_name("unique_calibration.json")
# Só armas e armaduras têm sockets (3+ células). Em anéis e amuletos (1x1), cintos (2x1)
# e frascos (1x2) o detector de círculos pegava o próprio item redondo e apagava a arte
# (Stone of Lazhwar: sobravam 25 px e o NCC virava −1).
SOCKET_MIN_CELLS = 3
# Fração da peça coberta em que ainda vale comparar só a arte visível.
TOOLTIP_COVER = (0.02, 0.5)


@dataclass(frozen=True)
class Calibration:
    pixels_per_cell: float
    half: float
    pad: int
    scales: dict
    default_scale: float
    alpha_min: int
    min_mask_pixels: int
    socket_votes: int
    mask_rune_sockets: bool
    flask_liquid: bool
    unique_min: float  # limite do NCC para "é único" (calibrado no gabarito nativo)

    @classmethod
    def load(cls, path: Path = CALIBRATION_PATH) -> "Calibration":
        d = json.loads(path.read_text(encoding="utf-8"))
        scales = {tuple(int(v) for v in k.split("x")): float(s) for k, s in d["scales"].items()}
        return cls(d["pixels_per_cell"], d["half"], d["pad"], scales, d["default_scale"], d["alpha_min"],
                   d["min_mask_pixels"], d["socket_votes"], d["mask_rune_sockets"], d["flask_liquid"],
                   d["unique_min"])

    def scale(self, size: tuple[int, int]) -> float:
        return self.scales.get(size, self.default_scale)


@dataclass
class Region:
    """Recorte de um retângulo da grade, pronto para o NCC."""
    pixels: np.ndarray  # meia resolução, float32
    blocked: np.ndarray  # bool, mesma forma: pixels fora da comparação (sockets)
    windows: dict = field(default_factory=dict)  # (altura, largura) → (janelas, janelas²), montadas 1x
    free: dict = field(default_factory=dict)  # (altura, largura) → pixels livres da janela central (x3, float32), 1x


BORDER_MEMO = 4  # grades com borda guardadas (a grade, a máscara de tooltip...)
_bordered: list[tuple[np.ndarray, int, np.ndarray]] = []  # (grade, folga, com borda), mais recente primeiro
_border_lock = threading.Lock()


def _with_border(grid: np.ndarray, pad: int) -> np.ndarray:
    """A grade com a borda replicada, feita uma vez por grade (antes: a cada retângulo, ~210
    vezes por captura no inventário cheio). Pela identidade do objeto: a grade não é alterada
    depois de lida (cada captura é um array novo)."""
    with _border_lock:
        for g, p, big in _bordered:
            if g is grid and p == pad:
                return big
    big = cv2.copyMakeBorder(grid, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    with _border_lock:
        _bordered.insert(0, (grid, pad, big))
        del _bordered[BORDER_MEMO:]
    return big


def padded_crop(grid: np.ndarray, f: Footprint, pad: int) -> np.ndarray:
    cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
    big = _with_border(grid, pad)
    y0, x0 = round(f.row * ch), round(f.col * cw)
    y1, x1 = round((f.row + f.height) * ch) + 2 * pad, round((f.col + f.width) * cw) + 2 * pad
    return big[y0:y1, x0:x1]


def tooltip_mask(grid: np.ndarray) -> np.ndarray:
    """Caixas de tooltip ("ALT Inspect / SHIFT Compare", qualquer idioma) na grade de
    referência, como máscara bool do tamanho da grade (~3 ms).

    Assinatura: duas teclas bege empilhadas (20–32 x 4–9 px, área >= 50, mesma coluna
    ±3 px, 16–26 px de distância); a caixa vai até o fim do texto claro à direita."""
    g = grid.astype(np.int16)
    b, gg, r = g[:, :, 0], g[:, :, 1], g[:, :, 2]
    tan = (r > 120) & (r < 235) & (gg > 95) & (b > 60) & (r - b > 30) & (r - b < 95) & (r > gg) & (gg > b)
    _, _, stats, _ = cv2.connectedComponentsWithStats(tan.astype(np.uint8))
    badges = [tuple(int(v) for v in s[:4]) for s in stats[1:] if 20 <= s[2] <= 32 and 4 <= s[3] <= 9 and s[4] >= 50]
    mask = np.zeros(grid.shape[:2], bool)
    if len(badges) < 2:
        return mask
    gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY)
    for i, (x1, y1, w1, h1) in enumerate(badges):
        for x2, y2, w2, h2 in badges[i + 1:]:
            if abs(x1 - x2) > 3 or not 16 <= abs(y2 - y1) <= 26:
                continue
            top, bottom, x0 = min(y1, y2), max(y1 + h1, y2 + h2), min(x1, x2)
            band = gray[max(0, top - 2):bottom + 2]
            end = right = x0 + max(w1, w2)
            gap = 0
            for x in range(right, min(grid.shape[1], right + _TOOLTIP_TEXT)):
                if (band[:, x] > 110).any():
                    end, gap = x, 0
                else:
                    gap += 1
                    if gap > 14:
                        break
            mask[max(0, top - 8):min(grid.shape[0], bottom + 8), max(0, x0 - 6):min(grid.shape[1], end + 6)] = True
    return mask


_TOOLTIP_TEXT = 110  # px de texto, no máximo, à direita das teclas

# Faixas de texto por cima do item (rótulo, tooltip, linhas de propriedade), na grade de referência.
TEXT_HEIGHT = (5, 16)  # px de altura de uma linha (com acentos e descendentes)
TEXT_MIN_WIDTH = 28  # px: ao menos ~4 letras (números de pilha e "XV" ficam de fora)
TEXT_STROKE = 45  # top-hat mínimo de um traço claro e fino
TEXT_GRAY = 100  # cinza mínimo do traço (o texto do tooltip do jogo fica em ~120-130)
TEXT_BACKGROUND = (70, 26)  # fundo da caixa: mediana e desvio máximos fora dos traços (escuro; a caixa do jogo é translúcida)
TEXT_PAD = (3, 4)  # px de folga em volta da linha (vertical, horizontal)
TEXT_ROW_FILL = 0.7  # nenhuma linha de pixels quase toda preenchida (as letras deixam vãos)
TEXT_LETTER = 12  # px por traço vertical, no máximo, no meio da linha (letras ~6 px com 1-2 traços)


def text_mask(grid: np.ndarray) -> np.ndarray:
    """Linhas de texto claro sobre caixa escura e lisa (rótulo ou tooltip por cima do item) na
    grade de referência, como máscara bool do tamanho da grade.

    Traços claros e finos (top-hat branco), juntados na horizontal em linhas; fica a linha com
    altura de letra, largura de várias letras, densidade de traço de texto e fundo escuro e liso
    (a arte do item é texturizada). A máscara é a caixa da linha com uma folga."""
    gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    strokes = (cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel) > TEXT_STROKE) & (gray > TEXT_GRAY)
    mask = np.zeros(gray.shape, bool)
    if not strokes.any():
        return mask
    lines = cv2.morphologyEx(strokes.astype(np.uint8), cv2.MORPH_CLOSE,
                             cv2.getStructuringElement(cv2.MORPH_RECT, (7, 3)))
    _, _, stats, _ = cv2.connectedComponentsWithStats(lines)
    near = cv2.dilate(strokes.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    for x, y, w, h, _ in stats[1:]:
        if not (TEXT_HEIGHT[0] <= h <= TEXT_HEIGHT[1] and w >= TEXT_MIN_WIDTH and w >= 2.5 * h):
            continue
        box = (slice(y, y + h), slice(x, x + w))
        density = float(strokes[box].mean())
        background = gray[box][~near[box]]
        if not 0.06 <= density <= 0.55 or background.size < 0.15 * w * h:
            continue
        if strokes[box].mean(axis=1).max() > TEXT_ROW_FILL:  # linha reta contínua: borda de célula, não letra
            continue
        middle = strokes[box][h // 3:max(h // 3 + 1, 2 * h // 3)].astype(np.int8)
        crossings = float(np.abs(np.diff(middle, axis=1)).sum(axis=1).mean()) / 2  # traços cruzados por linha
        if crossings < max(4.0, w / TEXT_LETTER):  # letras: muitos traços verticais; arco ou faixa: poucos
            continue
        if np.median(background) > TEXT_BACKGROUND[0] or background.std() > TEXT_BACKGROUND[1]:
            continue
        py, px = TEXT_PAD
        mask[max(0, y - py):y + h + py, max(0, x - px):x + w + px] = True
    return mask


def sockets(region: np.ndarray, votes: int, with_runes: bool) -> np.ndarray:
    """Círculos de socket (vazios; com runa se `with_runes`) como máscara 0/1."""
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    blocked = np.zeros(gray.shape, np.uint8)
    circles = cv2.HoughCircles(cv2.medianBlur(gray, 3), cv2.HOUGH_GRADIENT, dp=1, minDist=20,
                               param1=80, param2=votes, minRadius=11, maxRadius=17)
    if circles is not None:
        for x, y, r in circles[0]:
            inside = gray[max(0, int(y - r * 0.5)):int(y + r * 0.5), max(0, int(x - r * 0.5)):int(x + r * 0.5)]
            if inside.size and (inside.mean() < 45 or with_runes):
                cv2.circle(blocked, (int(x), int(y)), int(r) + 3, 1, -1)
    return blocked


class ArtMatcher:
    def __init__(self, icon_files: list[Path | None], sizes: np.ndarray, calibration: Calibration | None = None):
        self.files, self.sizes = icon_files, sizes
        self.cal = calibration or Calibration.load()
        self._templates: dict[int, tuple[np.ndarray, np.ndarray] | None] = {}
        # pesos do NCC (máscara x3, molde centrado e normalizado, nº de pixels) da arte k sem nada bloqueado na
        # janela (o caso comum): só dependem do molde, então são feitos uma vez; False = máscara pequena demais
        self._unblocked: dict[int, tuple[np.ndarray, np.ndarray, float] | bool] = {}
        self._alpha3: dict[int, np.ndarray] = {}  # máscara da arte k repetida nos 3 canais (float32), feita 1x

    def region(self, grid: np.ndarray, f: Footprint, extra: np.ndarray | None = None) -> Region:
        """`extra`: máscara bool do tamanho da grade a somar aos sockets (tooltip)."""
        cal = self.cal
        full = padded_crop(grid, f, cal.pad)
        if f.width * f.height >= SOCKET_MIN_CELLS:
            blocked = sockets(full, cal.socket_votes, cal.mask_rune_sockets)
        else:
            blocked = np.zeros(full.shape[:2], np.uint8)
        pixels = cv2.resize(full, None, fx=cal.half, fy=cal.half, interpolation=cv2.INTER_AREA).astype(np.float32)
        if extra is not None:
            blocked = blocked | (padded_crop(extra.astype(np.uint8), f, cal.pad) > 0)
        small = cv2.resize(blocked.astype(np.uint8), (pixels.shape[1], pixels.shape[0]),
                           interpolation=cv2.INTER_NEAREST) > 0
        return Region(pixels, small)

    def _template(self, k: int):
        if k not in self._templates:
            path = self.files[k]
            rgba = read_image(path, cv2.IMREAD_UNCHANGED) if path else None
            if rgba is None or rgba.ndim != 3 or rgba.shape[2] != 4:
                self._templates[k] = None
            else:
                cal = self.cal
                w, h = (int(v) for v in self.sizes[k])
                s = cal.pixels_per_cell * cal.scale((w, h)) * cal.half
                t = cv2.resize(rgba, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
                alpha = t[:, :, 3] > cal.alpha_min
                if cal.flask_liquid and (w, h) == (1, 2):
                    hsv = cv2.cvtColor(np.ascontiguousarray(t[:, :, :3]), cv2.COLOR_BGR2HSV)
                    alpha &= ~((hsv[:, :, 1] > 115) & (hsv[:, :, 2] > 60))  # líquido muito saturado
                self._templates[k] = (t[:, :, :3].astype(np.float32), alpha)
        return self._templates[k]

    def ncc(self, region: Region, k: int) -> float:
        """Melhor NCC mascarado do ícone da arte k dentro da região (−1 se não dá para comparar)."""
        found = self._template(k)
        if found is None:
            return -1.0
        t, alpha = found
        th, tw = t.shape[:2]
        px = region.pixels
        if th > px.shape[0] or tw > px.shape[1]:
            return -1.0
        oy, ox = (px.shape[0] - th) // 2, (px.shape[1] - tw) // 2
        window = region.blocked[oy:oy + th, ox:ox + tw]
        if window.any():
            # máscara x3 = arte x3 · livres x3 (0/1: os mesmos valores de repetir alpha & ~janela), sem refazer a
            # repetição a cada arte: a da arte sai do cache dela e a da janela, do cache da região
            free = region.free.get((th, tw))
            if free is None:
                free = region.free[(th, tw)] = _channels3(~window)
            alpha3 = self._alpha3.get(k)
            if alpha3 is None:
                alpha3 = self._alpha3[k] = _channels3(alpha)
            weights = self._weights3(t, alpha3 * free)
        else:
            weights = self._unblocked.get(k)
            if weights is None:
                weights = self._unblocked[k] = self._weights(t, alpha & ~window) or False
        if not weights:
            return -1.0
        m3, tc, n = weights
        # NCC mascarado de cada janela por três produtos com a matriz de janelas X, montada
        # uma vez por região e formato: produto = X·t, soma = X·m,
        # quadrados = (X∘X)·m, ncc = produto / desvio (t já centrado na máscara).
        if (th, tw) not in region.windows:
            x = np.ascontiguousarray(sliding_window_view(px, (th, tw, 3))[:, :, 0].reshape(-1, th * tw * 3))
            region.windows[(th, tw)] = (x, x * x)
        x, xx = region.windows[(th, tw)]
        dot, total, squares = x @ tc, x @ m3, xx @ m3
        return float((dot / (np.sqrt(np.maximum(squares - total * total / n, 0)) + 1e-6)).max())

    def _weights(self, t: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
        """Máscara x3, molde centrado e normalizado na máscara e nº de pixels; None se a máscara é pequena."""
        return self._weights3(t, _channels3(mask))

    def _weights3(self, t: np.ndarray, m3: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
        """Os mesmos pesos a partir da máscara já repetida nos 3 canais (0/1, float32)."""
        n = m3.sum()
        if n < 3 * self.cal.min_mask_pixels:  # n = 3 x pixels da máscara (contagem exata em float32)
            return None
        tf = t.reshape(-1)
        tc = m3 * (tf - tf[m3 > 0].mean())
        tc /= np.linalg.norm(tc) + 1e-6
        return m3, tc, n


GREY_COARSE = 3  # redução do molde (já em meia resolução) na triagem grossa do GreyMatcher


class GreyMatcher(ArtMatcher):
    """O mesmo NCC contra o ícone em cinza, para o item que o jogo desenha sem cor (unique_art._grey_scores).
    Os moldes saem dos do `base` (mesma escala e máscara), feitos na primeira vez que cada arte é pedida."""

    def __init__(self, base: ArtMatcher) -> None:
        self.base, self.cal = base, base.cal
        self._templates, self._unblocked, self._alpha3 = {}, {}, {}
        self._coarse: dict[bytes, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, tuple[int, int]]] = {}

    def shortlist(self, region: Region, ks: np.ndarray, top: int) -> list[int]:
        """As `top` artes de `ks` (todas do mesmo tamanho) mais parecidas com o centro da região numa triagem
        grossa: NCC mascarado dos moldes em cinza reduzidos GREY_COARSE vezes, numa multiplicação para todas.
        O NCC fino de todas as artes do tamanho custava ~11 ms numa peça 2x2 ou maior (135 artes)."""
        key = ks.tobytes()
        if key not in self._coarse:
            rows, masks, kept, shape = [], [], [], None
            for k in ks:
                found = self._template(int(k))
                if found is None or (shape is not None and found[0].shape[:2] != shape):
                    continue
                shape = found[0].shape[:2]
                size = (max(1, shape[1] // GREY_COARSE), max(1, shape[0] // GREY_COARSE))
                small = cv2.resize(found[0][:, :, 0], size, interpolation=cv2.INTER_AREA).ravel()
                mask = (cv2.resize(found[1].astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0.5).ravel()
                if mask.sum() < 4:
                    continue
                centred = np.where(mask, small - small[mask].mean(), 0.0).astype(np.float32)
                rows.append(centred / (np.linalg.norm(centred) + 1e-6))
                masks.append(mask.astype(np.float32))
                kept.append(int(k))
            if not kept:
                self._coarse[key] = (np.zeros((0, 1), np.float32),) * 3 + (np.zeros(0, int), (0, 0))
            else:
                m = np.stack(masks)
                self._coarse[key] = (np.stack(rows), m, m.sum(axis=1), np.array(kept), shape)
        t, m, n, kept, (th, tw) = self._coarse[key]
        px = region.pixels
        if not len(kept) or th > px.shape[0] or tw > px.shape[1]:
            return []
        oy, ox = (px.shape[0] - th) // 2, (px.shape[1] - tw) // 2
        grey = cv2.cvtColor(px[oy:oy + th, ox:ox + tw], cv2.COLOR_BGR2GRAY)
        x = cv2.resize(grey, (max(1, tw // GREY_COARSE), max(1, th // GREY_COARSE)), interpolation=cv2.INTER_AREA).ravel()
        total = m @ x
        ncc = (t @ x) / (np.sqrt(np.maximum(m @ (x * x) - total * total / n, 0)) + 1e-6)
        return [int(kept[i]) for i in np.argsort(-ncc, kind="stable")[:top]]

    def _template(self, k: int):
        if k not in self._templates:
            found = self.base._template(k)
            if found is not None:
                grey = cv2.cvtColor(found[0], cv2.COLOR_BGR2GRAY)
                found = (np.repeat(grey[:, :, None], 3, axis=2), found[1])
            self._templates[k] = found
        return self._templates[k]


def _channels3(mask: np.ndarray) -> np.ndarray:
    """Máscara bool (h, w) repetida nos 3 canais e achatada, em float32 0/1 (a ordem de pixels e canais do NCC)."""
    return np.repeat(mask[:, :, None], 3, axis=2).reshape(-1).astype(np.float32)
