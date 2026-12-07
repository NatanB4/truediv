"""White Roman numeral in the lower-right corner of the cell (I to XX).

Uncut gem level. Greater = II and Perfect = III for currencies that share art.

Reads right to left: white, neutral strokes in the bottom strip of the cell,
split into glyphs by empty columns. Each glyph becomes I (narrow), V (narrow
at the bottom), or X (wide at the top and bottom). Dim cells use a relative threshold.
The reader got 43 of 48 levels right in labeled samples, without confidently classifying any as another level.
"""
import cv2
import numpy as np

VALUES = {"I": 1, "V": 5, "X": 10}
VALID = {n: s for n, s in enumerate(
    ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI",
     "XVII", "XVIII", "XIX", "XX"])}
_BY_TEXT = {s: n for n, s in VALID.items() if s}
FULL_COLUMN = 0.9  # Column in the I bar: almost the full glyph height (VIII in the measurement sample: 10 of 10 rows).
MIN_REST = 0.5  # What remains next to the bar must be half the height in width (a V or X rather than another I).
GAP_MAX = 5  # Maximum gap between glyphs in the same numeral (was 4, see read_level).
SLAB_MAX = 0.32  # Maximum height of the anchor glyph as a fraction of the cell. The numeral is ~0.2.
# GAP_MAX and the _glyph thresholds are in px, measured in 52 to 70 px cells (1080p and 1440p). In a
# 4K cell (~105 px), gaps double and only the rightmost I was read. Among labeled Greater/Perfect cells
# from 4K screenshots (data/labels), 0 of 111 were correct. At 70 px, 100 were correct (in a reviewed sample: 6 → 9
# of 11). Cells above MAX_CELL px are downscaled to REF_CELL before reading.
MAX_CELL = 80
REF_CELL = 70


def _glyph(mask: np.ndarray, *, strict: bool = False) -> str:
    cols = np.flatnonzero(mask.any(axis=0))
    mask = mask[:, cols[0]:cols[-1] + 1]
    rows = np.flatnonzero(mask.any(axis=1))
    sub = mask[rows[0]:rows[-1] + 1]
    h, w = sub.shape
    if w <= max(2, 0.42 * h):
        return "I"
    # V narrows at the bottom, so its base lacks white at both ends. X has white at both.
    # A V is still wide above its tip. Use the last rows for gem levels, where
    # a wider V was mistaken for X in XIV.
    bottom = sub[-max(1, h // (6 if strict else 4)):].any(axis=0)
    third = max(1, w // 3)
    return "X" if bottom[:third].any() and bottom[-third:].any() else "V"


def _peel_bar(sub: np.ndarray, h: int) -> list[np.ndarray] | None:
    """An I joined to a V or X (VIII, VI, IV, XI). The I is a bar of filled columns (full glyph
    height) at one edge of the component. V and X have no filled columns (their arms are diagonal). Separate the
    bar from the right or left edge if a glyph-width part remains on the other side."""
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
    """Joined glyphs (XV, XX) form a wide component. Cut at the emptiest column. An I joined to a V
    or X is split first by the filled bar at the edge (_peel_bar)."""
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
    """Only numeral rows. In bright art (Uncut gem in a bright screenshot), highlights join
    the glyphs and form a component taller than the numeral. The height filter used to reject actual
    glyphs, or the merged glyph became V. The rightmost glyph remains separate from the art (next to
    the edge). Its rows delimit the numeral strip, and the rest of the mask is dropped."""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    tall = [i for i in range(1, n) if stats[i, cv2.CC_STAT_HEIGHT] >= 0.14 * h]
    if not tall:
        return None
    anchor = max(tall, key=lambda i: stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH])
    top, height = stats[anchor, cv2.CC_STAT_TOP], stats[anchor, cv2.CC_STAT_HEIGHT]
    if height > SLAB_MAX * h:  # The rightmost glyph itself joined the art. Keep the whole mask.
        return mask
    out = np.zeros_like(mask)
    out[top:top + height] = mask[top:top + height]
    return out


def _with_crumbs(labels: np.ndarray, stats: np.ndarray, i: int, chosen: list[int]) -> np.ndarray:
    """Glyph `i` plus detached pixels (small components outside the glyphs) falling within its columns and
    row range. In the reduced grid, the bottom tip of X sometimes detaches, and without it X becomes V
    (measurement sample: XV read as V, XIX as IX)."""
    x, y, w, h = (int(stats[i, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    glyph = labels == i
    crumbs = (labels > 0) & ~np.isin(labels, chosen)
    box = np.zeros_like(glyph)
    box[y:y + h, x:x + w] = True
    return glyph | (crumbs & box)


def read_level(cell: np.ndarray, *, dimmed: bool = False, strict: bool = False,
               lower_band: bool = False, intact: bool = False) -> int | None:
    """cell: 1x1 cell (BGR, ~52 px). Returns a number from 1–20, or None without a reliable reading. `dimmed`: cell
    dimmed by the search filter (dimmed.py), read as is with _white's relative threshold.
    `strict`: require right-corner alignment and an entire valid numeral.
    `lower_band`: retry a bottom-aligned numeral whose strokes touched the art above it.
    `intact`: reject fragments of a single I and require the complete numeral."""

    h, w = cell.shape[:2]
    if h > MAX_CELL:  # 4K cell downscaled to the scale at which pixel cutoffs were measured.
        cell = cv2.resize(cell, (max(1, round(w * REF_CELL / h)), REF_CELL), interpolation=cv2.INTER_AREA)
        h, w = cell.shape[:2]
    y0 = round(h * (0.70 if lower_band else 0.50))
    band = cell[y0:, :]
    light = band.min(axis=2)
    spread = np.ptp(band.astype(np.int16), axis=2)
    top = int(light[spread <= 45].max(initial=0))
    if not dimmed and top < 190:
        return None
    cutoff = 150 if top >= 190 else max(40, round(0.72 * top))
    neutral = spread <= (45 if top >= 190 else 25)
    white = neutral & (light >= cutoff)
    level, right = _read_mask(white, h, w, strict, intact)
    if not strict:
        return level
    # A shifted numeral can sit on the light gem art. Separate its white
    # strokes using a stronger cutoff there. Near the edge retain the soft
    # strokes that make up most of some downscaled numerals.
    clean_cutoff = max(cutoff + 3, round(0.85 * top)) if right < 0.80 * w else cutoff + 3
    clean = neutral & (light >= clean_cutoff)
    if np.array_equal(white, clean):
        return level
    cleaner, _ = _read_mask(clean, h, w, strict, intact)
    if level is None and cleaner is not None:
        # Recover a numeral from bright art only if it is stable at two cutoffs.
        stripped = neutral & (light >= max(cutoff + 3, round(0.82 * top)))
        level, _ = _read_mask(stripped, h, w, strict, intact)
    return level if level == cleaner else None


def has_shaded_final_bar(cell: np.ndarray, prefix: int, level: int) -> bool:
    """Corroborate one faint I at the right of an otherwise intact numeral."""
    text = VALID.get(prefix)
    if not text or VALID.get(level) != text + "I":
        return False
    h, w = cell.shape[:2]
    if h > MAX_CELL:
        return False  # This retry uses the original corner geometry.
    band = cell[round(h * 0.50):]
    light = band.min(axis=2)
    neutral = np.ptp(band, axis=2) <= 45
    peak = int(light[neutral].max(initial=0))
    if peak < 190:
        return False
    white = neutral & (light >= 150)
    visible, right = _read_mask(white, h, w, True, True)
    if visible != prefix or not 0.75 * w <= right < 0.90 * w:
        return False
    # Lower the cutoff past the bright numeral only. Both masks must contain
    # the same extra stroke with the same right edge.
    tail = light[:, right + 1:]
    restored = white.copy()
    edges = []
    for fraction in (0.45, 0.49):
        restored[:, right + 1:] = neutral[:, right + 1:] & (tail >= round(fraction * peak))
        candidate, edge = _read_mask(restored, h, w, True, True)
        if candidate != level or edge < 0.90 * w:
            return False
        edges.append(edge)
    return edges[0] == edges[1]


def _read_mask(white: np.ndarray, h: int, w: int, strict: bool, intact: bool = False) -> tuple[int | None, int]:
    mask = _slab(white, h)
    if mask is None:
        return None, 0
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    # Glyphs are tall components (the numeral occupies ~1/3 of the cell). Drop noise and art highlights.
    comps = [i for i in range(1, n) if stats[i, cv2.CC_STAT_HEIGHT] >= 0.14 * h]
    if not comps:
        return None, 0
    tallest = max(stats[i, cv2.CC_STAT_HEIGHT] for i in comps)
    comps = [i for i in comps if stats[i, cv2.CC_STAT_HEIGHT] >= 0.7 * tallest]
    comps.sort(key=lambda i: -(stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]))
    # Right to left as long as glyphs stay close (gap <= GAP_MAX px). A V that loses its
    # right edge in the reduced grid leaves 5 px to the I, causing XVIII to be read as III in a development sample.
    chosen, left = [], None
    for i in comps:
        right = stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]
        if left is not None and left - right > GAP_MAX:
            break
        chosen.append(i)
        left = stats[i, cv2.CC_STAT_LEFT]
    right = int(stats[chosen[0], cv2.CC_STAT_LEFT] + stats[chosen[0], cv2.CC_STAT_WIDTH])
    # The corner anchor can move eight pixels in a 52-pixel inventory cell.
    if right < (0.80 - 8 / 52 if strict else 0.6) * w:
        return None, right
    glyph_h = max(stats[i, cv2.CC_STAT_HEIGHT] for i in chosen)
    if intact:
        # A line covering the middle of one I leaves two close bars. Their
        # combined span still fits inside a single glyph at this height.
        for right_id, left_id in zip(chosen, chosen[1:]):
            rx, _, rw, _, _ = stats[right_id]
            lx, _, lw, _, _ = stats[left_id]
            if 0 <= rx - lx - lw <= 1 and rx + rw - lx <= max(3, round(0.42 * glyph_h)):
                return None, right
    parts = [g for i in reversed(chosen) for g in _split(_with_crumbs(labels, stats, i, chosen), glyph_h)]
    text = "".join(_glyph(g, strict=strict) for g in parts)
    if strict:
        # X can have a detached foot. Use the taller bottom band when the
        # tighter band does not yield a complete numeral.
        return _BY_TEXT.get(text) or _BY_TEXT.get("".join(_glyph(g) for g in parts)), right
    if intact:
        return _BY_TEXT.get(text), right
    # Art highlight joined on the left. Keep the longest suffix forming a valid numeral.
    for k in range(len(text)):
        if text[k:] in _BY_TEXT:
            return _BY_TEXT[text[k:]], right
    return None, right
