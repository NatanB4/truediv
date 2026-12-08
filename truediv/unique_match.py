"""Aligned pixel comparison between an inventory crop and an art icon.

The catalog icon is resized to the way the game draws it (scale calibrated by
size in `unique_calibration.json`) and compared by normalized correlation (NCC)
at half resolution, with ±1 px shifts. The comparison excludes sockets
(dark circles that cover the art), and the liquid in 1x2 flasks (the icon is full but
the inventory fill level varies).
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
# Only weapons and armor have sockets (3+ cells). With rings and amulets (1x1), belts (2x1),
# and flasks (1x2), the circle detector picked up the round item itself and erased its artwork
# (Stone of Lazhwar: 25 px remained and NCC became −1).
SOCKET_MIN_CELLS = 3
# Covered fraction of the piece for which it still makes sense to compare visible art alone.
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
    unique_min: float  # NCC cutoff for "is unique" (calibrated on native ground truth).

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
    """Crop of a grid rectangle ready for NCC."""
    pixels: np.ndarray  # Half resolution, float32.
    blocked: np.ndarray  # bool, same shape: pixels excluded from comparison (sockets).
    windows: dict = field(default_factory=dict)  # (height, width) → (windows, windows²), built once.
    free: dict = field(default_factory=dict)  # (height, width) → free pixels of the central window (x3, float32), built once.


BORDER_MEMO = 4  # Cached padded grids (the grid, tooltip mask, and so on).
_bordered: list[tuple[np.ndarray, int, np.ndarray]] = []  # (grid, padding, padded), most recent first.
_border_lock = threading.Lock()


def _with_border(grid: np.ndarray, pad: int) -> np.ndarray:
    """Grid with a replicated border, prepared once per grid (previously once per rectangle, ~210
    times per full inventory capture). Keyed by object identity because the grid is not modified
    after reading (each capture is a new array)."""
    with _border_lock:
        for g, p, big in _bordered:
            if g is grid and p == pad:
                return big
    big = cv2.copyMakeBorder(grid, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
    with _border_lock:
        _bordered.insert(0, (grid, pad, big))
        del _bordered[BORDER_MEMO:]
    return big


def padded_crop(grid: np.ndarray, f: Footprint, pad: int, shape: tuple[int, int] = (ROWS, COLS)) -> np.ndarray:
    rows, cols = shape
    cw, ch = grid.shape[1] / cols, grid.shape[0] / rows
    big = _with_border(grid, pad)
    y0, x0 = round(f.row * ch), round(f.col * cw)
    y1, x1 = round((f.row + f.height) * ch) + 2 * pad, round((f.col + f.width) * cw) + 2 * pad
    return big[y0:y1, x0:x1]


def tooltip_mask(grid: np.ndarray) -> np.ndarray:
    """Tooltip boxes ("ALT Inspect / SHIFT Compare", any language) in the reference
    grid, as a grid-sized boolean mask (~3 ms).

    Signature: two stacked beige keys (20–32 x 4–9 px, area >= 50, same column
    within ±3 px, 16–26 px apart). The box reaches the end of bright text on the right."""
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


_TOOLTIP_TEXT = 110  # Maximum pixels of text to the right of the keys.

# Text strips over an item (label, tooltip, property lines), in the reference grid.
TEXT_HEIGHT = (5, 16)  # Line height in px (including accents and descenders).
TEXT_MIN_WIDTH = 28  # Pixels for at least ~4 letters (stack counts and "XV" are excluded).
TEXT_STROKE = 45  # Minimum top-hat response for a bright, thin stroke.
TEXT_GRAY = 100  # Minimum stroke grayscale value (the game's tooltip text is ~120–130).
TEXT_BACKGROUND = (70, 26)  # Box background: maximum median and deviation outside strokes (dark, because the game box is translucent).
TEXT_PAD = (3, 4)  # Padding around the line in px (vertical, horizontal).
TEXT_ROW_FILL = 0.7  # No nearly filled pixel row (letters leave gaps).
TEXT_LETTER = 12  # Maximum pixels per vertical stroke in the middle of the line (letters ~6 px with 1–2 strokes).


def text_mask(grid: np.ndarray) -> np.ndarray:
    """Lines of bright text over a dark, plain box (label or tooltip over an item) in the
    reference grid, as a grid-sized boolean mask.

    Thin bright strokes (white top-hat) are joined horizontally into lines. Keep lines with
    letter height, width for several letters, text-stroke density, and a dark plain background
    (item artwork is textured). The mask is the line's box with padding."""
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
        if strokes[box].mean(axis=1).max() > TEXT_ROW_FILL:  # Continuous straight line indicates a cell edge rather than a letter.
            continue
        middle = strokes[box][h // 3:max(h // 3 + 1, 2 * h // 3)].astype(np.int8)
        crossings = float(np.abs(np.diff(middle, axis=1)).sum(axis=1).mean()) / 2  # Strokes crossed per row.
        if crossings < max(4.0, w / TEXT_LETTER):  # Letters have many vertical strokes. Bows or strips have few.
            continue
        if np.median(background) > TEXT_BACKGROUND[0] or background.std() > TEXT_BACKGROUND[1]:
            continue
        py, px = TEXT_PAD
        mask[max(0, y - py):y + h + py, max(0, x - px):x + w + px] = True
    return mask


def sockets(region: np.ndarray, votes: int, with_runes: bool) -> np.ndarray:
    """Socket circles (empty, or with a rune if `with_runes`) as a 0/1 mask."""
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
    def __init__(self, icon_files: list[Path | None], sizes: np.ndarray, calibration: Calibration | None = None,
                 *, shape: tuple[int, int] = (ROWS, COLS)):
        self.shape = shape
        self.files, self.sizes = icon_files, sizes
        self.cal = calibration or Calibration.load()
        self._templates: dict[int, tuple[np.ndarray, np.ndarray] | None] = {}
        # NCC weights (mask x3, centered and normalized template, pixel count) for artwork k with nothing blocked in
        # the window (usual case). They depend only on the template, so compute once. False means the mask is too small.
        self._unblocked: dict[int, tuple[np.ndarray, np.ndarray, float] | bool] = {}
        self._alpha3: dict[int, np.ndarray] = {}  # Artwork k mask repeated across 3 channels (float32), computed once.

    def region(self, grid: np.ndarray, f: Footprint, extra: np.ndarray | None = None) -> Region:
        """`extra`: grid-sized boolean mask to add to the sockets (tooltip)."""
        cal = self.cal
        full = padded_crop(grid, f, cal.pad, self.shape)
        if f.width * f.height >= SOCKET_MIN_CELLS:
            blocked = sockets(full, cal.socket_votes, cal.mask_rune_sockets)
        else:
            blocked = np.zeros(full.shape[:2], np.uint8)
        pixels = cv2.resize(full, None, fx=cal.half, fy=cal.half, interpolation=cv2.INTER_AREA).astype(np.float32)
        if extra is not None:
            blocked = blocked | (padded_crop(extra.astype(np.uint8), f, cal.pad, self.shape) > 0)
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
                    alpha &= ~((hsv[:, :, 1] > 115) & (hsv[:, :, 2] > 60))  # Highly saturated liquid.
                self._templates[k] = (t[:, :, :3].astype(np.float32), alpha)
        return self._templates[k]

    def ncc(self, region: Region, k: int) -> float:
        """Best masked NCC of artwork k's icon within the region (−1 if there is nothing to compare)."""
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
            # Mask x3 = artwork x3 · unblocked x3 (0/1, same values as repeating alpha & ~window), without repeating for
            # every artwork. The art mask comes from its cache and the window mask from the region cache.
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
        # Masked NCC for each window via three products with the window matrix X, built
        # once per region and shape: product = X·t, sum = X·m,
        # squares = (X∘X)·m, ncc = product / deviation (t already centered in the mask).
        if (th, tw) not in region.windows:
            x = np.ascontiguousarray(sliding_window_view(px, (th, tw, 3))[:, :, 0].reshape(-1, th * tw * 3))
            region.windows[(th, tw)] = (x, x * x)
        x, xx = region.windows[(th, tw)]
        dot, total, squares = x @ tc, x @ m3, xx @ m3
        return float((dot / (np.sqrt(np.maximum(squares - total * total / n, 0)) + 1e-6)).max())

    def _weights(self, t: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
        """Mask x3, template centered and normalized within the mask, and pixel count. None if the mask is too small."""
        return self._weights3(t, _channels3(mask))

    def _weights3(self, t: np.ndarray, m3: np.ndarray) -> tuple[np.ndarray, np.ndarray, float] | None:
        """Same weights from a mask already repeated across 3 channels (0/1, float32)."""
        n = m3.sum()
        if n < 3 * self.cal.min_mask_pixels:  # n = 3 x mask pixels (exact float32 count).
            return None
        tf = t.reshape(-1)
        tc = m3 * (tf - tf[m3 > 0].mean())
        tc /= np.linalg.norm(tc) + 1e-6
        return m3, tc, n


GREY_COARSE = 3  # Template downscaling (already at half resolution) for GreyMatcher coarse screening.


class GreyMatcher(ArtMatcher):
    """Same NCC against a grayscale icon, for items the game draws without color (unique_art._grey_scores).
    Derived from the `base` templates (same scale and mask), built on first request for each artwork."""

    def __init__(self, base: ArtMatcher) -> None:
        self.base, self.cal, self.shape = base, base.cal, base.shape
        self._templates, self._unblocked, self._alpha3 = {}, {}, {}
        self._coarse: dict[bytes, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, tuple[int, int]]] = {}

    def shortlist(self, region: Region, ks: np.ndarray, top: int) -> list[int]:
        """Top `top` artworks from `ks` (all same size) closest to the center of the region in coarse
        screening. Masked NCC of grayscale templates downscaled GREY_COARSE times, with one multiplication for all.
        Fine NCC for all artwork of a size took ~11 ms on a 2x2 or larger piece (135 artworks)."""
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
    """Boolean mask (h, w) repeated across 3 channels and flattened to float32 0/1 (NCC pixel and channel order)."""
    return np.repeat(mask[:, :, None], 3, axis=2).reshape(-1).astype(np.float32)
