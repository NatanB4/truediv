"""Algarismo romano branco do canto inferior direito da célula (I a XX).

Nível da gema Uncut; Greater = II e Perfect = III nas moedas que dividem a arte.

Lê da direita para a esquerda: traços brancos e neutros na faixa de baixo da célula,
separados em glifos por colunas vazias; cada glifo vira I (estreito), V (estreita
embaixo) ou X (larga em cima e embaixo). Células apagadas usam limite relativo.
A leitura acertou 43 de 48 níveis nas amostras rotuladas, sem classificar outro nível como certo.
"""
import cv2
import numpy as np

VALUES = {"I": 1, "V": 5, "X": 10}
VALID = {n: s for n, s in enumerate(
    ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI",
     "XVII", "XVIII", "XIX", "XX"])}
_BY_TEXT = {s: n for n, s in VALID.items() if s}
FULL_COLUMN = 0.9  # coluna da barra do I: quase toda a altura do glifo (VIII na amostra de medição: 10 de 10 linhas)
MIN_REST = 0.5  # o que sobra ao lado da barra precisa ter meia altura de largura (um V ou X, não outro I)
GAP_MAX = 5  # folga máxima entre glifos do mesmo numeral (era 4; ver read_level)
SLAB_MAX = 0.32  # altura máxima do glifo âncora (fração da célula); o numeral mede ~0,2
# GAP_MAX e os cortes do _glyph são em px e foram medidos em células de 52 a 70 px (1080p e 1440p). Na célula
# de 4K (~105 px) a folga entre os glifos dobra e só o I da direita era lido: nas células Greater/Perfect
# rotuladas de prints 4K (data/labels), 0 de 111 certas; reduzida a 70 px, 100 certas (numa amostra revisada: 6 → 9
# de 11). Célula acima de MAX_CELL px é reduzida a REF_CELL antes de ler.
MAX_CELL = 80
REF_CELL = 70


def _white(band: np.ndarray) -> np.ndarray:
    light = band.min(axis=2).astype(np.int16)
    spread = np.ptp(band.astype(np.int16), axis=2)
    neutral = spread <= 45
    top = int(light[neutral].max(initial=0))
    cutoff = 150 if top >= 190 else max(40, round(0.72 * top))  # célula apagada: limite relativo
    return (light >= cutoff) & (spread <= (45 if top >= 190 else 25))


def _glyph(mask: np.ndarray) -> str:
    cols = np.flatnonzero(mask.any(axis=0))
    mask = mask[:, cols[0]:cols[-1] + 1]
    rows = np.flatnonzero(mask.any(axis=1))
    sub = mask[rows[0]:rows[-1] + 1]
    h, w = sub.shape
    if w <= max(2, 0.42 * h):
        return "I"
    # V afina embaixo: a base não tem branco nas duas pontas; o X tem
    bottom = sub[-max(1, h // 4):].any(axis=0)
    third = max(1, w // 3)
    return "X" if bottom[:third].any() and bottom[-third:].any() else "V"


def _peel_bar(sub: np.ndarray, h: int) -> list[np.ndarray] | None:
    """Um I colado num V ou X (VIII, VI, IV, XI): o I é uma barra de colunas cheias (altura inteira do
    glifo) numa ponta do componente; V e X não têm coluna cheia (os braços são diagonais). Separa a barra
    da ponta direita ou esquerda quando sobra do outro lado um pedaço da largura de um glifo."""
    full = sub.sum(axis=0) >= FULL_COLUMN * h
    w = sub.shape[1]
    right = w
    while right > 0 and full[right - 1]:
        right -= 1
    if right < w and right >= MIN_REST * h:
        return [sub[:, :right], sub[:, right:]]
    left = 0
    while left < w and full[left]:
        left += 1
    if 0 < left and w - left >= MIN_REST * h:
        return [sub[:, :left], sub[:, left:]]
    return None


def _split(mask: np.ndarray, h: int) -> list[np.ndarray]:
    """Glifos colados (XV, XX) viram um componente largo: corta na coluna mais vazia. Um I colado num V
    ou X sai antes, pela barra cheia da ponta (_peel_bar)."""
    cols = np.flatnonzero(mask.any(axis=0))
    sub = mask[:, cols[0]:cols[-1] + 1]
    rows = np.flatnonzero(sub.any(axis=1))
    peeled = _peel_bar(sub[rows[0]:rows[-1] + 1], h)
    if peeled is not None:
        return [g for part in peeled for g in _split(part, h)]
    w = sub.shape[1]
    if w <= 1.3 * h:
        return [sub]
    counts = sub.sum(axis=0)
    lo, hi = round(w * 0.3), round(w * 0.7)
    cut = lo + int(np.argmin(counts[lo:hi]))
    return _split(sub[:, :cut], h) + _split(sub[:, cut:], h)


def _slab(mask: np.ndarray, h: int) -> np.ndarray | None:
    """Só as linhas do numeral. Em arte clara (gema Uncut num print claro), brilhos da arte grudam
    nos glifos e formam um componente mais alto que o numeral: o filtro por altura descartava os
    glifos de verdade, ou o glifo grudado virava V. O glifo mais à direita fica solto da arte (encosta
    na borda): as linhas dele delimitam a faixa do numeral, e o resto da máscara sai."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    tall = [i for i in range(1, n) if stats[i, cv2.CC_STAT_HEIGHT] >= 0.14 * h]
    if not tall:
        return None
    anchor = max(tall, key=lambda i: stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH])
    top, height = stats[anchor, cv2.CC_STAT_TOP], stats[anchor, cv2.CC_STAT_HEIGHT]
    if height > SLAB_MAX * h:  # o próprio glifo da direita grudou na arte: fica a máscara inteira
        return mask
    out = np.zeros_like(mask)
    out[top:top + height] = mask[top:top + height]
    return out


def _with_crumbs(labels: np.ndarray, stats: np.ndarray, i: int, chosen: list[int]) -> np.ndarray:
    """Glifo `i` com os pixels soltos (componentes pequenos, fora dos glifos) que caem nas colunas e na faixa
    de linhas dele: na grade reduzida a ponta de baixo do X às vezes sai solta, e sem ela o X vira V
    (amostra de medição: XV lido como V, XIX como IX)."""
    x, y, w, h = (int(stats[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    glyph = labels == i
    crumbs = (labels > 0) & ~np.isin(labels, chosen)
    box = np.zeros_like(glyph)
    box[y:y + h, x:x + w] = True
    return glyph | (crumbs & box)


def read_level(cell: np.ndarray, *, dimmed: bool = False) -> int | None:
    """cell: célula 1x1 (BGR, ~52 px). Devolve o número 1–20 ou None se não ler com segurança. `dimmed`: célula
    esmaecida pelo filtro de busca (dimmed.py), lida como está, com o limite relativo do _white."""

    h, w = cell.shape[:2]
    if h > MAX_CELL:  # célula de 4K: reduzida à escala em que os cortes em px foram medidos
        cell = cv2.resize(cell, (max(1, round(w * REF_CELL / h)), REF_CELL), interpolation=cv2.INTER_AREA)
        h, w = cell.shape[:2]
    y0 = round(h * 0.5)
    band = cell[y0:, :]
    light = band.min(axis=2)
    if not dimmed and int(light[np.ptp(band.astype(np.int16), axis=2) <= 45].max(initial=0)) < 190:
        return None  # célula apagada: o numeral fica borrado; quem chama usa o menor preço
    mask = _slab(_white(band), h)
    if mask is None:
        return None
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    # glifos: componentes altos (o numeral tem ~1/3 da célula); ruído e brilhos da arte saem
    comps = [i for i in range(1, n) if stats[i, cv2.CC_STAT_HEIGHT] >= 0.14 * h]
    if not comps:
        return None
    tallest = max(stats[i, cv2.CC_STAT_HEIGHT] for i in comps)
    comps = [i for i in comps if stats[i, cv2.CC_STAT_HEIGHT] >= 0.7 * tallest]
    comps.sort(key=lambda i: -(stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]))
    # da direita para a esquerda, enquanto os glifos estiverem colados (folga <= GAP_MAX px; o V que perde a
    # borda direita na grade reduzida abre 5 px até o I: XVIII lido como III numa amostra de desenvolvimento)
    chosen, left = [], None
    for i in comps:
        right = stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]
        if left is not None and left - right > GAP_MAX:
            break
        chosen.append(i)
        left = stats[i, cv2.CC_STAT_LEFT]
    if not chosen or stats[chosen[0], cv2.CC_STAT_LEFT] + stats[chosen[0], cv2.CC_STAT_WIDTH] < 0.6 * w:
        return None  # o numeral fica encostado à direita
    glyph_h = max(stats[i, cv2.CC_STAT_HEIGHT] for i in chosen)
    parts = [g for i in reversed(chosen) for g in _split(_with_crumbs(labels, stats, i, chosen), glyph_h)]
    text = "".join(_glyph(g) for g in parts)
    # brilho da arte grudado à esquerda: fica o maior final que forma um número válido
    for k in range(len(text)):
        if text[k:] in _BY_TEXT:
            return _BY_TEXT[text[k:]]
    return None
