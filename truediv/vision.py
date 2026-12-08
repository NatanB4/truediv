"""Passive 12x5 inventory reader using template matching and stack recognition."""

from __future__ import annotations

import argparse
from collections import OrderedDict, deque
import threading
import traceback
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
import time
from typing import Literal, TypeAlias

import cv2
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image

from truediv.contracts import (
    CRISIS_FRAGMENT_IDS, Catalog, CatalogItem, DetectedItem, GridRect, SnapshotResult,
)
from truediv.currency_twins import TwinResolver
from truediv.digits import DEFAULT_EXEMPLARS, DigitClassifier
from truediv.dimmed import (
    DIM_RECHECK_BELOW, DIM_STACKED_MIN, brighten, corroborate_restored_counter, is_dimmed, numeral, prefer_dimmed,
    recover_counter,
)
from truediv.icon_matching import IconDetails
from truediv.level_families import LEVEL, is_uncut_gem, level_of, pick
from truediv.pixel_cache import PixelLRU, pixel_key
from truediv.roman import read_level
from truediv.stack_choice import extend_reading
from truediv.stack_counter import (
    RECHECK_ART, STRONG_COUNTER, CounterReading, agreed_counter, corroborate_counter, counter_crops, counter_digits_agree,
    contrast_counter, counter_ink_covered, counter_prefix, counter_view,
)
from truediv.stack_glyphs import (
    CornerPlanes,
    Glyph,
    _extract_glyphs,
    _split_into_n_parts,
    digit_candidates,
)

logger = logging.getLogger(__name__)
ImageInput: TypeAlias = np.ndarray | str | Path
DigitMatch: TypeAlias = tuple[int, float, int, float]

_DIGIT_INNER_H, _DIGIT_INNER_W = 18, 16
_DIGIT_TMPL_H, _DIGIT_TMPL_W = 20, 18
_DIGIT_COMP_H, _DIGIT_COMP_W = 22, 20
_HIST_OFFSETS = np.array([[0, 16, 32]], dtype=np.int32)
_DEFAULT_DIGITS_DIR = Path(__file__).resolve().parents[1] / "data" / "digits"
_TIER_PREFIXES = {"Greater ": 2, "Perfect ": 3}
_DIMMED_MAX_CHANNEL = 125
_STRONG_CORRELATION = 0.90
# Glyphs memoized per reader (the same number repeats across cells and threshold attempts).
_DIGIT_MEMO_SIZE = 512
CELL_CACHE_SIZE = 2048  # Cell readings cached across captures (~1 KB each).
_CACHE_MISS = object()
CELL_ERRORS_KEPT = 60  # Cell errors kept until the engine logs them (a whole grid).
# Margin for approximate template ranking. Candidates within this margin of the best are checked with cv2.
_DIGIT_RANK_SLACK = 1e-3
# Accept a glyph when the template and kNN point to the same digit. Two independent pieces of evidence
# in agreement carry more weight than either score alone (downscaled 1440p/4K screenshots have smoother strokes).
_AGREE_MIN_CORRELATION = 0.55
_AGREE_MIN_SIMILARITY = 0.70
_DIGIT_MIN_CONFIDENCE = 0.65
# Extra adaptive threshold (fraction of peak corner brightness) for dark digits, with a small penalty.
_LOW_CUT_FRACTION = 0.80
_LOW_CUT_PENALTY = 0.02
# A final glyph that matches no digit and is much taller than the first is bright art joined to the last digit
# (Exalted "20" in the measurement sample: 1.3 to 1.4 times the height of "2"). A genuine mismatched digit stays below that ("6"
# in a web "36": 1.2). Cutoff at 1.25. The reading without it loses 0.10 (segmentation penalty).
_TRAILING_ART_PENALTY = 0.10
_TRAILING_ART_MIN_HEIGHT = 1.25
# Wide font (game client in another language: Thai numbers are bold, with the same height and
# width of 7–9 px versus ~5.8 for templates). Fitting the glyph to its frame preserves aspect ratio, so a
# wide glyph ends up smaller than the template and fails both template and kNN matching (measurement sample: "49", "8",
# "6", "4", and "6" read as 1, template scores 0.43–0.65). Only if the whole cell has no readable stack and its item
# is recognized outside the dimmed path, retry a wide glyph that DID NOT match at the
# widths reduced by these factors. This reading loses _WIDE_GLYPH_PENALTY.
_WIDE_GLYPH = 1.2  # Minimum width relative to the average template width at the glyph's height.
_WIDE_GLYPH_SQUEEZE = (0.8, 0.72, 0.65)
_WIDE_GLYPH_PENALTY = 0.02
# Stem rule: a "1" read at a high threshold that becomes a much wider glyph in the same position at a lower
# threshold was only the stem of another digit (the thin stroke disappeared at the high threshold).
_STEM_WIDEN = 1.6
_STEM_MAX_SCORE_DROP = 0.06
_STEM_MAX_CENTER_SHIFT = 3
_AMBIGUOUS_ICON_MARGIN = 0.025
_DETAIL_MAX_CORRELATION_DROP = 0.18
# Candidates within this margin of the best are included in twin tie-breaking (rune glyph, essence or liquid color).
_TWIN_MARGIN = 0.06
# True twins have nearly identical silhouettes (runes of the same tier, essences): 0.966–0.998 in measured
# cases. Merely similar icons (essence × omen) score around 0.8.
_TWIN_MIN_SILHOUETTE = 0.95


@dataclass(frozen=True)
class VisionConfig:
    """Adjustable computer-vision parameters for calibration with real screenshots."""

    canonical_size: int = 48
    border_fraction: float = 0.06
    search_margin: int = 2
    bg_bgr: tuple[int, int, int] = (29, 1, 1)
    empty_interior_margin: float = 0.14
    empty_max_mean: float = 34.0
    empty_max_std: float = 13.0
    # Correlation threshold, including when OCR finds a stack count.
    min_confidence: float = 0.76
    prefilter_top_k: int = 16
    prefilter_early_margin: float = 0.15
    early_stop_confidence: float = 0.92
    alpha_threshold: float = 0.08
    bg_mask_weight: float = 0.70
    stack_mask_width_frac: float = 0.60
    stack_mask_height_frac: float = 0.36
    digits_dir: Path | str | None = _DEFAULT_DIGITS_DIR
    stack_roi_width_frac: float = 0.73
    stack_roi_height_frac: float = 0.40
    digit_threshold: int = 188
    digit_max_saturation: int = 60
    digit_min_height_frac: float = 0.28
    digit_max_height_frac: float = 0.95
    digit_min_confidence: float = _DIGIT_MIN_CONFIDENCE
    # Reuses the single-digit template threshold. Below it, require corroborating shape and artwork
    # confirmed independently. If the counter remains uncertain, send the cell to review.
    quantity_min_score: float = _DIGIT_MIN_CONFIDENCE
    # Real examples for digit kNN. None disables it and uses templates only.
    digit_exemplars: Path | str | None = DEFAULT_EXEMPLARS
    # Minimum similarity for kNN to accept a digit rejected by templates.
    digit_knn_fallback: float = 0.85
    # A dominant channel in the center indicates the tinted background of an occupied cell.
    occupied_min_channel_gap: int = 12
    occupied_min_tint_fraction: float = 0.50
    # A stack count read from the top corner helps confirm weaker matches.
    unstacked_min_confidence: float = 0.83
    # Bright outlines on 1x1 items can also cross the divider.
    multicell_min_confidence: float = 0.85

    def __post_init__(self) -> None:
        border_px = max(self.search_margin, round(self.canonical_size * self.border_fraction))
        if self.canonical_size < 16 or self.canonical_size - 2 * border_px < 8:
            raise ValueError("canonical_size / border_fraction produzem área útil < 8 px")
        if not 0.0 <= self.border_fraction < 0.35 or self.search_margin < 0:
            raise ValueError("border_fraction deve estar em [0.0, 0.35) e search_margin >= 0")
        if not 0.0 <= self.bg_mask_weight <= 1.0 or not 0.0 <= self.min_confidence <= 1.0:
            raise ValueError("bg_mask_weight e min_confidence devem estar em [0.0, 1.0]")
        if not 0.0 <= self.early_stop_confidence <= 1.0 or self.prefilter_early_margin < 0.0:
            raise ValueError("early_stop_confidence em [0.0, 1.0] e prefilter_early_margin >= 0")
        if self.prefilter_top_k < 1 or not 0.0 < self.empty_interior_margin < 0.45:
            raise ValueError("prefilter_top_k >= 1 e empty_interior_margin em (0.0, 0.45)")
        if not 0 < self.occupied_min_channel_gap <= 255 or not 0.0 < self.occupied_min_tint_fraction <= 1.0:
            raise ValueError("occupied_min_channel_gap em (0, 255] e occupied_min_tint_fraction em (0, 1]")
        if not (0.0 <= self.unstacked_min_confidence <= 1.0 and 0.0 <= self.multicell_min_confidence <= 1.0):
            raise ValueError("unstacked_min_confidence e multicell_min_confidence devem estar em [0.0, 1.0]")
        if not (0 <= self.digit_threshold <= 255 and 0 <= self.digit_max_saturation <= 255):
            raise ValueError("digit_threshold e digit_max_saturation devem estar em [0, 255]")


def _load_bgr_image(image: ImageInput, rect: GridRect | None = None) -> np.ndarray:
    """Loads a file or array as contiguous BGR, cropping to the grid if supplied."""
    if isinstance(image, np.ndarray):
        if image.ndim != 3 or image.shape[2] not in (3, 4) or image.dtype != np.uint8:
            raise ValueError(f"Imagem esperada uint8 (H, W, 3|4), recebido {image.shape} {image.dtype}")
        if rect is not None:
            _validate_grid_rect(rect, *image.shape[:2])
            image = image[rect.top : rect.top + rect.height, rect.left : rect.left + rect.width]
        return np.ascontiguousarray(image[:, :, :3])
    if isinstance(image, (str, Path)):
        path = Path(image)
        if not path.is_file():
            raise FileNotFoundError(f"Screenshot não encontrado: {path}")
        with Image.open(path) as pil_img:
            region = pil_img
            if rect is not None:
                _validate_grid_rect(rect, pil_img.height, pil_img.width)
                region = pil_img.crop((rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))
            rgb = np.asarray(region.convert("RGB"), dtype=np.uint8)
        return np.ascontiguousarray(rgb[:, :, ::-1])
    raise TypeError(f"Tipo de imagem não suportado: {type(image).__name__}")


def _validate_grid_rect(rect: GridRect, img_h: int, img_w: int) -> None:
    if rect.cols <= 0 or rect.rows <= 0 or rect.width < rect.cols or rect.height < rect.rows:
        raise ValueError(f"GridRect inválido: {rect}")
    if rect.left < 0 or rect.top < 0 or rect.left + rect.width > img_w or rect.top + rect.height > img_h:
        raise ValueError(f"GridRect {rect} excede imagem {img_w}x{img_h}")


def _grid_edges(start: int, span: int, count: int) -> list[int]:
    """Calculates integer edges without accumulating fractional rounding error."""
    edges = [start + round(i * span / count) for i in range(count + 1)]
    edges[-1] = start + span
    return edges


def _resize_image(arr: np.ndarray, size_wh: tuple[int, int]) -> np.ndarray:
    h, w = arr.shape[:2]
    tw, th = size_wh
    if w == tw and h == th:
        return arr
    interp = cv2.INTER_AREA if (w > tw or h > th) else cv2.INTER_LINEAR
    return cv2.resize(arr, (tw, th), interpolation=interp)


def _normalize_digit_patch(gray: np.ndarray, canvas_h: int, canvas_w: int) -> np.ndarray | None:
    """Crops the digit to a tight bounding box and centers it on a fixed canvas with aspect ratio preserved."""
    ys, xs = np.nonzero(gray > 0)
    if len(ys) == 0:
        return None
    crop = gray[int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1]
    ch, cw = crop.shape
    scale = min(_DIGIT_INNER_H / ch, _DIGIT_INNER_W / cw)
    nh, nw = max(1, round(ch * scale)), max(1, round(cw * scale))
    resized = _resize_image(crop, (nw, nh))
    canvas = np.zeros((canvas_h, canvas_w), dtype=np.float32)
    y0, x0 = (canvas_h - nh) // 2, (canvas_w - nw) // 2
    canvas[y0 : y0 + nh, x0 : x0 + nw] = resized.astype(np.float32) / 255.0
    return canvas


def extract_digit_templates(
    image: ImageInput,
    rect: GridRect,
    cell_labels: dict[tuple[int, int], str],
    out_dir: str | Path,
    config: VisionConfig | None = None,
) -> dict[str, Path]:
    """Helper to crop templates 0.png..9.png from a labeled screenshot."""
    cfg = config or VisionConfig()
    bgr = _load_bgr_image(image)
    _validate_grid_rect(rect, bgr.shape[0], bgr.shape[1])

    x_edges = _grid_edges(rect.left, rect.width, rect.cols)
    y_edges = _grid_edges(rect.top, rect.height, rect.rows)
    dest_dir = Path(out_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[str, Path] = {}

    for (row, col), text in cell_labels.items():
        if not (0 <= row < rect.rows and 0 <= col < rect.cols):
            raise ValueError(f"Célula fora da grade: {(row, col)}")
        cell_bgr = bgr[y_edges[row] : y_edges[row + 1], x_edges[col] : x_edges[col + 1]]
        blobs, _, _ = _extract_glyphs(cell_bgr, cfg)
        if 0 < len(blobs) < len(text):
            counts = [1] * len(blobs)
            while sum(counts) < len(text):
                widest = max(range(len(blobs)), key=lambda i: blobs[i].pixels.shape[1] / counts[i])
                counts[widest] += 1
            components: list[np.ndarray] = []
            for blob, k_parts in zip(blobs, counts):
                components.extend(_split_into_n_parts(blob.pixels, blob.mask, k_parts))
        else:
            components = [blob.pixels for blob in blobs]

        if len(components) != len(text):
            logger.warning("Célula (%d, %d): %d componentes != '%s'; ignorada.", row, col, len(components), text)
            continue
        for comp_gray, ch in zip(components, text):
            if ch in "0123456789" and ch not in saved:
                out_file = dest_dir / f"{ch}.png"
                Image.fromarray(comp_gray, mode="L").save(out_file)
                saved[ch] = out_file
    return saved


def debug_grid(image: ImageInput, rect: GridRect, out_path: str | Path) -> Path:
    """Saves a copy of the screenshot with the calibrated grid drawn over it for review."""
    bgr = _load_bgr_image(image)
    img_h, img_w = bgr.shape[:2]
    _validate_grid_rect(rect, img_h, img_w)

    canvas = bgr.copy()
    for x in _grid_edges(rect.left, rect.width, rect.cols):
        cx = min(x, img_w - 1)
        cv2.line(canvas, (cx, rect.top), (cx, rect.top + rect.height - 1), (0, 220, 0), 1)
    for y in _grid_edges(rect.top, rect.height, rect.rows):
        cy = min(y, img_h - 1)
        cv2.line(canvas, (rect.left, cy), (rect.left + rect.width - 1, cy), (0, 220, 0), 1)
    cv2.rectangle(canvas, (rect.left, rect.top), (rect.left + rect.width - 1, rect.top + rect.height - 1), (0, 255, 255), 1)

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.ascontiguousarray(canvas[:, :, ::-1]), mode="RGB").save(dest)
    return dest


def _read_tier(cell_bgr: np.ndarray, *, dimmed: bool = False) -> int:
    h, w = cell_bgr.shape[:2]
    corner = cell_bgr[round(h * 0.65) : round(h * 0.92), round(w * 0.60) : round(w * 0.94)]
    light = corner.min(axis=2)
    neutral = np.ptp(corner, axis=2) <= (20 if dimmed else 45)
    cutoff = max(45, round(0.75 * light[neutral].max(initial=0))) if dimmed else 150
    white = (light >= cutoff) & neutral
    # Each numeral stroke spans about one fifth of the cell's height.
    columns = white.sum(axis=0) >= max(3, round(h * 0.15))
    strokes = np.count_nonzero(columns & ~np.r_[False, columns[:-1]]) if columns.size else 0
    return int(strokes) if strokes in (2, 3) else 1


def _crosses_grid_line(strip: np.ndarray) -> bool:
    """Looks for continuous art across the divider with the occupied blue background on both sides."""
    band = strip.shape[1] // 3
    blue, green, red = strip.astype(np.int16).transpose(2, 0, 1)
    background = (blue >= 18) & (blue - red >= 12) & (blue - green >= 9)
    if min(background[:, :band].mean(), background[:, -band:].mean()) < 0.20:
        return False
    art = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY) >= 30
    crosses = art[:, :band].any(axis=1) & art[:, -band:].any(axis=1)
    crosses &= art[:, band:-band].sum(axis=1) >= 2
    return float(crosses.mean()) >= 0.15


def _multicell_slots(
    image: np.ndarray, x_edges: list[int], y_edges: list[int], occupied: np.ndarray, only: set | None = None
) -> np.ndarray:
    """Cells belonging to items spanning more than one cell. With `only`, test just the boundaries that touch
    those cells (results for them match the full test)."""
    multicell = np.zeros_like(occupied)
    # Transposition applies the same test to horizontal dividers.
    for pixels, xs, ys, filled, marked, targets in (
        (image, x_edges, y_edges, occupied, multicell, only),
        (image.transpose(1, 0, 2), y_edges, x_edges, occupied.T, multicell.T,
         None if only is None else {(c, r) for r, c in only}),
    ):
        rows, cols = np.nonzero(filled[:, :-1] & filled[:, 1:])
        for row, col in zip(rows, cols):
            if targets is not None and (row, col) not in targets and (row, col + 1) not in targets:
                continue
            x = xs[col + 1]
            y0, y1 = ys[row], ys[row + 1]
            cell_width = min(x - xs[col], xs[col + 2] - x)
            if cell_width < 6 or y1 - y0 < 6:
                continue
            radius = max(2, round(cell_width * 0.08))
            inset = round((y1 - y0) * 0.10)
            strip = pixels[y0 + inset : y1 - inset, x - radius : x + radius + 1]
            if _crosses_grid_line(strip):
                marked[row, col : col + 2] = True
    return multicell


class InventoryReader:
    """Recognizes 1x1 items and quantities in a calibrated grid with cached vectorized templates."""

    def __init__(self, catalog: Catalog, config: VisionConfig | None = None) -> None:
        self.catalog = catalog
        self.config = config or VisionConfig()

        c = self.config.canonical_size
        self._border_px = max(self.config.search_margin, round(c * self.config.border_fraction))
        self._tmpl_size = c - 2 * self._border_px
        self._patch_crop = self._border_px - self.config.search_margin
        t = self._tmpl_size
        m = self.config.search_margin

        stack_h = round(c * self.config.stack_mask_height_frac)
        stack_w = round(c * self.config.stack_mask_width_frac)
        valid_mask = np.ones((t, t), dtype=bool)
        valid_mask[: max(0, stack_h - self._patch_crop), : max(0, stack_w - self._patch_crop)] = False
        self._stack_valid_mask = valid_mask.copy()
        tier_y = max(0, round(c * 0.67) - self._border_px - m)
        tier_x = max(0, round(c * 0.66) - self._border_px - m)
        valid_mask[tier_y:, tier_x:] = False
        self._tier_valid_mask = valid_mask
        self._prefilter_flat_idx = np.flatnonzero(valid_mask)

        self._center_shift = (m, m + t, m, m + t)
        self._shift_slices = [
            (dy, dy + t, dx, dx + t) for dy in range(2 * m + 1) for dx in range(2 * m + 1)
        ]

        self._tmpl_items: list[CatalogItem] = []
        self._tmpl_vectors = np.empty((0, t * t * 3), dtype=np.float32)
        self._linear_vectors = np.empty_like(self._tmpl_vectors)
        self._mask_sq_vectors = np.empty((0, t * t), dtype=np.float32)
        self._mask_sums = np.empty(0, dtype=np.float32)
        self._descriptors = np.empty((0, 240), dtype=np.float32)
        self._tier_candidates: dict[int, dict[int, CatalogItem]] = {}
        self._level_indices: set[int] = set()  # Templates for "(Level N)" families: the Roman numeral decides.
        self._background = np.array(self.config.bg_bgr, dtype=np.float32)
        self._load_catalog_templates()
        self._digit_mean_width: float | None = None
        self._digit_mean_height: float | None = None
        self._digit_templates = self._load_digit_templates()
        self._complete_ocr = len(self._digit_templates) == 10
        self._digit_matrix = _template_matrix(self._digit_templates)
        self._digit_memo: OrderedDict[tuple[tuple[int, ...], bytes], DigitMatch] = OrderedDict()
        # Two threads can call the reader at the same time (UniqueReader.scan splits the
        # cells). The LRU is the only mutable state and is protected by a lock.
        self._digit_lock = threading.Lock()
        # Bounded cell readings across captures (cell and neighboring pixels → result).
        self._cell_cache = PixelLRU(CELL_CACHE_SIZE)
        # Unexpected cell errors (type and traceback) for the engine to record in truediv.log (_cell_failed).
        # Bounded deque: append and popleft are safe between both UniqueReader.scan threads.
        self.cell_errors: deque[str] = deque(maxlen=CELL_ERRORS_KEPT)
        exemplars = self.config.digit_exemplars
        self._digit_knn = self._load_knn(exemplars) if exemplars and self._digit_templates else None

    @staticmethod
    def _load_knn(exemplars: Path | str) -> DigitClassifier | None:
        """Digit kNN. If exemplars.npz cannot open (truncated, empty, missing key), disable only kNN and log the
        type and traceback. Templates still read stacks (R8 from the reader review, 28/11)."""
        try:
            return DigitClassifier.load(exemplars)
        except Exception as error:  # noqa: BLE001 - Corrupt files can raise BadZipFile, EOFError, KeyError, and other exceptions.
            logger.error("Exemplos dos dígitos não carregaram (%s): kNN desligado.", type(error).__name__, exc_info=error)
            return None

    def _icon_signal(self, bgr: np.ndarray) -> np.ndarray:
        """Emphasizes silhouette and color while reducing the weight of artwork highlights and animation."""
        color = np.maximum(bgr.astype(np.float32) - self._background, 0)
        strength = color.max(axis=2, keepdims=True)
        silhouette = np.minimum(strength / 44, 1)
        chroma = color / (strength + 2)
        return cv2.GaussianBlur(silhouette * (0.4 + 0.6 * chroma), (0, 0), 0.75)

    def _compute_descriptor(self, bgr_uint8: np.ndarray) -> np.ndarray:
        """Cheap color and position descriptor with text corners masked."""
        masked = bgr_uint8.copy()
        masked[~self._tier_valid_mask] = 0
        grid = cv2.resize(masked, (8, 8), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
        if (gn := float(np.linalg.norm(grid))) > 1e-6:
            grid /= gn

        pixels = bgr_uint8.reshape(-1, 3)[self._prefilter_flat_idx]
        bins = (pixels >> 4).astype(np.int32) + _HIST_OFFSETS
        hist = np.bincount(bins.ravel(), minlength=48).astype(np.float32)
        if (hn := float(np.linalg.norm(hist))) > 1e-6:
            hist /= hn

        vec = np.concatenate((0.75 * grid, 0.25 * hist)).astype(np.float32)
        if (vn := float(np.linalg.norm(vec))) > 1e-6:
            vec /= vn
        return vec

    def _catalog_art(self) -> list[tuple[np.ndarray, dict[int, CatalogItem], bool]]:
        """(icon, members by tier or level, level family?) for each distinct artwork in the catalog.
        Greater/Perfect currencies that share base art: {tier: item}. "(Level N)" items with identical icons from any
        category (level_families): {level: item}, even for one member (the Roman numeral still decides)."""
        families: dict[str | tuple[str, bytes], tuple[np.ndarray, dict[int, CatalogItem], bool]] = {}
        for item in self.catalog.items():
            icon_path = Path(item.icon_path)
            if not icon_path.is_file():
                logger.warning("Ícone ausente no cache para '%s': %s", item.id, icon_path)
                continue
            try:
                with Image.open(icon_path) as pil_icon:
                    rgba = np.asarray(pil_icon.convert("RGBA"), dtype=np.uint8)
            except OSError as exc:
                logger.warning("Falha ao ler ícone '%s': %s", icon_path, exc)
                continue

            key: str | tuple[str, bytes] = item.id
            tier = 1
            by_level = (level := level_of(item.name)) is not None
            if by_level:
                key, tier = (LEVEL.sub("", item.name), sha256(rgba.tobytes()).digest()), level
            elif item.category == "Currency":
                prefix, tier = next(
                    ((prefix, tier) for prefix, tier in _TIER_PREFIXES.items() if item.name.startswith(prefix)),
                    ("", 1),
                )
                key = item.name.removeprefix(prefix), sha256(rgba.tobytes()).digest()
            _, variants, _ = families.setdefault(key, (rgba, {}, by_level))
            variants[tier] = item
        return list(families.values())

    def _load_catalog_templates(self) -> None:
        c, b, w_bg = self.config.canonical_size, self._border_px, self.config.bg_mask_weight

        items: list[CatalogItem] = []
        tmpl_vecs: list[np.ndarray] = []
        linear_vecs: list[np.ndarray] = []
        detail_art: list[tuple[np.ndarray, np.ndarray]] = []
        mask_sq_vecs: list[np.ndarray] = []
        descriptors: list[np.ndarray] = []
        twin_icons: list[np.ndarray] = []

        for rgba, variants, by_level in self._catalog_art():
            bgr = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR).astype(np.float32)
            alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
            composited = bgr * alpha + self._background * (1.0 - alpha)

            canonical = _resize_image(composited, (c, c))
            tmpl_f32 = self._icon_signal(canonical)[b : c - b, b : c - b]
            alpha_crop = _resize_image(alpha.squeeze(axis=2), (c, c))[b : c - b, b : c - b]
            alpha_clamped = np.clip(alpha_crop, 0.0, 1.0)
            mask_2d = np.where(
                alpha_clamped >= self.config.alpha_threshold,
                w_bg + (1.0 - w_bg) * alpha_clamped,
                w_bg,
            ).astype(np.float32)
            shared_art = len(variants) > 1 or by_level  # Exclude the Roman numeral corner from correlation.
            valid_mask = self._tier_valid_mask if shared_art else self._stack_valid_mask
            mask_sq = mask_2d ** 2 * valid_mask
            weight = mask_sq[:, :, None]
            weight_sum = float(mask_sq.sum())
            if weight_sum < 1e-6:
                continue
            vector = self._weighted_template(tmpl_f32, weight, weight_sum)
            if vector is None:
                continue
            linear_icon = self._linear_signal(canonical)
            linear = linear_icon[b : c - b, b : c - b]
            linear_vector = self._weighted_template(linear, weight, weight_sum)
            if linear_vector is None:
                linear_vector = np.zeros_like(vector)

            if shared_art:
                self._tier_candidates[len(items)] = variants
                if by_level:
                    self._level_indices.add(len(items))
            items.append(next(iter(variants.values())))
            tmpl_vecs.append(vector)
            linear_vecs.append(linear_vector)
            detail_art.append((tmpl_f32, linear_icon))
            mask_sq_vecs.append(mask_sq.reshape(-1).astype(np.float32))
            twin_icons.append(rgba)
            descriptors.append(self._compute_descriptor(canonical[b : c - b, b : c - b].astype(np.uint8)))

        self._tmpl_items = items
        self._tier_family = {it.id: v for v in self._tier_candidates.values() for it in v.values()}
        self._level_ids = {it.id for i in self._level_indices for it in self._tier_candidates[i].values()}
        self._twins = TwinResolver(twin_icons, self._background)
        self._icon_details = IconDetails(detail_art, self._tier_valid_mask, b, self._patch_crop, self._shift_slices)
        if items:
            self._tmpl_vectors = np.stack(tmpl_vecs, axis=0)
            self._linear_vectors = np.stack(linear_vecs, axis=0)
            self._mask_sq_vectors = np.stack(mask_sq_vecs, axis=0)
            self._mask_sums = self._mask_sq_vectors.sum(axis=1)
            self._descriptors = np.stack(descriptors, axis=0).astype(np.float32)

    @staticmethod
    def _weighted_template(signal: np.ndarray, weight: np.ndarray, weight_sum: float) -> np.ndarray | None:
        centered = signal - np.sum(signal * weight, axis=(0, 1)) / weight_sum
        norm = float(np.sqrt(np.sum(centered ** 2 * weight)))
        return (centered * weight / norm).reshape(-1) if norm >= 1e-6 else None

    @staticmethod
    def _linear_signal(bgr: np.ndarray) -> np.ndarray:
        # Centered correlation tolerates dimming and a constant background when the signal is proportional to BGR.
        return cv2.GaussianBlur(bgr.astype(np.float32) / 255, (0, 0), 0.9)

    def _load_digit_templates(self) -> dict[str, np.ndarray]:
        if self.config.digits_dir is None:
            return {}
        digits_path = Path(self.config.digits_dir)
        if not digits_path.is_dir():
            return {}

        loaded: dict[str, np.ndarray] = {}
        widths: list[int] = []
        heights: list[int] = []
        for digit in "0123456789":
            file_path = digits_path / f"{digit}.png"
            if not file_path.is_file():
                continue
            with Image.open(file_path) as pil_img:
                rgba = np.asarray(pil_img.convert("RGBA"), dtype=np.uint8)
            gray = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY).astype(np.float32)
            gray *= rgba[:, :, 3].astype(np.float32) / 255.0
            clean = np.where(gray >= 64.0, gray, 0.0).astype(np.uint8)
            ys, xs = np.nonzero(clean > 0)
            if len(ys) > 0:
                heights.append(int(ys.max() - ys.min() + 1))
                widths.append(int(xs.max() - xs.min() + 1))
            if (norm := _normalize_digit_patch(clean, _DIGIT_TMPL_H, _DIGIT_TMPL_W)) is not None:
                loaded[digit] = norm
        if widths:
            self._digit_mean_width = float(np.mean(widths))
            self._digit_mean_height = float(np.mean(heights))
        return loaded

    def _is_empty_cell(self, cell_bgr: np.ndarray) -> bool:
        h, w = cell_bgr.shape[:2]
        my = min(h // 3, round(h * self.config.empty_interior_margin))
        mx = min(w // 3, round(w * self.config.empty_interior_margin))
        interior = cell_bgr[my : h - my, mx : w - mx]
        if interior.size == 0:
            interior = cell_bgr
        gray = cv2.cvtColor(interior, cv2.COLOR_BGR2GRAY)
        if float(gray.mean()) >= self.config.empty_max_mean or float(gray.std()) >= self.config.empty_max_std:
            return False
        channels = interior.astype(np.int16)
        for dominant, other1, other2 in ((0, 1, 2), (1, 0, 2), (2, 0, 1)):
            gap = channels[:, :, dominant] - np.maximum(channels[:, :, other1], channels[:, :, other2])
            if (gap >= self.config.occupied_min_channel_gap).mean() >= self.config.occupied_min_tint_fraction:
                return False
        return True

    def read_quantity(self, cell_bgr: np.ndarray, *, exalted: bool | None = None) -> int | None:
        """Quantity for a cell already recognized by another reader (e.g. MoneyReader).

        Reads only the top-left corner, with all threshold attempts. The icon was already confirmed,
        so the same `retry` as recognized cells applies. Without a counter, returns 1.
        Counter unreadable with confidence or templates incomplete: None.
        """
        if not self._complete_ocr:
            return None
        dimmed = is_dimmed(cell_bgr)
        weak_art = False
        chaos = False
        if exalted is None:
            known = self._cell_cache.get(pixel_key(cell_bgr, "pilha", True), _CACHE_MISS)
            if known is not _CACHE_MISS:
                return known
            exalted = False
            if self.catalog.get("exalted") is not None:
                item, score = self._match_cell(brighten(cell_bgr) if dimmed else cell_bgr)
                if score < self.config.unstacked_min_confidence:
                    # A weak color match can miss the Exalted art under its counter.
                    item, score = self._match_cell(cell_bgr, linear=True, dimmed_tier=dimmed)
                    weak_art = score < self.config.unstacked_min_confidence
                exalted = item is not None and item.name == "Exalted Orb" and score >= self.config.unstacked_min_confidence
                chaos = item is not None and item.name == "Chaos Orb" and not weak_art
        key = pixel_key(cell_bgr, "pilha fraca" if weak_art else "pilha", exalted)
        cached = self._cell_cache.get(key, _CACHE_MISS)
        if cached is _CACHE_MISS:
            min_score = self.config.quantity_min_score
            if dimmed:
                raw = CounterReading(*self._read_stack(
                    cell_bgr, retry=True, min_score=min_score, scored=True, counter_check="dimmed",
                ))
                cached = self._dimmed_quantity(cell_bgr, raw, corroborate=exalted)
            else:
                reading = self._read_stack(cell_bgr, retry=True, min_score=min_score, scored=True,
                                           counter_check="crowded" if exalted else None)
                cached = self._confirmed_quantity(cell_bgr, *reading, try_wide=True)
                if weak_art and cached is not None and cached > 1 and reading[2] < STRONG_COUNTER:
                    verified = partial(self._read_stack, retry=True, min_score=min_score, scored=True,
                                       counter_check="verified")
                    cached = corroborate_counter(cell_bgr, cached, verified)
                if cached == 1 and not reading[2]:
                    short, wide = counter_crops(cell_bgr, lambda ink: self._read_stack(
                        ink, retry=True, min_score=min_score, scored=True, counter_check="verified" if exalted else "isolated",
                    ), require_strong_first=True)
                    if short and wide and wide.confirmed and short.count == wide.count and wide.score >= STRONG_COUNTER:
                        cached = short.count
            if exalted:
                cached = self._check_exalted_counter(cell_bgr, cached)
            elif cached is not None:
                if weak_art or (chaos and not dimmed and cached == 1):
                    cached = self._check_counter_contrast(cell_bgr, cached, recover_prefix=not dimmed)
                elif not dimmed and cached < 10 and reading[2]:
                    cached = self._check_counter_contrast(cell_bgr, cached, recover_prefix=True, prefix_only=True)
            self._cell_cache.put(key, cached)
        return cached

    def _check_exalted_counter(self, cell: np.ndarray, count: int | None) -> int | None:
        if count is None:
            return None
        # Art touching the last digit can leave a confident prefix. A longer
        # read in the isolated corner must agree with the restored full cell.
        if 1 < count < 10:
            read = partial(self._read_stack, retry=True, min_score=self.config.quantity_min_score,
                           scored=True, counter_check="verified")
            _, wide = counter_crops(cell, read)
            if wide and wide.confirmed and wide.count != count and str(wide.count).startswith(str(count)):
                restored = CounterReading(*read(brighten(cell)))
                count = agreed_counter((wide, restored), require_corroboration=True)
        else:
            count = self._confirm_long_counter(cell, count)
        return None if count is None else self._check_counter_contrast(cell, count, faint_tail=True)

    def _check_counter_contrast(
        self, cell: np.ndarray, count: int, *, faint_tail: bool = False,
        recover_prefix: bool = False, prefix_only: bool = False,
    ) -> int | None:
        # Both restored views can lose the same digit. Independently isolate
        # the brighter strokes in the original and leave disagreements pending.
        read = partial(self._read_stack, retry=False, scored=True, counter_check="verified")
        observed, conflicting_ink = contrast_counter(cell, count, read, faint_tail=faint_tail, prefix_only=prefix_only)
        if observed is not None and len(str(observed.count)) > len(str(count)):
            # A tall trailing digit can fall outside the original OCR crop even
            # before its icon appears. Require the unfiltered pixels to agree.
            if recover_prefix and str(observed.count).startswith(str(count)) and observed.score >= STRONG_COUNTER:
                original = CounterReading(*read(counter_view(cell)))
                if original.confirmed and original.count == observed.count and original.score >= STRONG_COUNTER:
                    return original.count
            return count if prefix_only else None
        if prefix_only:
            return count
        if conflicting_ink is None and (observed is None or observed.count == count):
            return count
        # The tint mask can split or erase a valid digit. The original read
        # must account for the contradictory ink before it can settle the count.
        floor = self.config.quantity_min_score
        if observed is not None and observed.count != count:
            floor = max(STRONG_COUNTER, observed.score)
        original = CounterReading(*self._read_stack(
            cell, retry=True, min_score=floor, scored=True, counter_check="verified",
            expected_ink=conflicting_ink, confirm_count=count,
        ))
        return count if original.confirmed and original.count == count and original.score >= floor else None

    def _confirm_long_counter(self, cell: np.ndarray, count: int | None) -> int | None:
        """Artwork joined to a counter can split a digit into several plausible glyphs."""
        if count is None or count < 100:
            return count
        read = partial(self._read_stack, retry=True, min_score=self.config.quantity_min_score,
                       scored=True, counter_check="verified")
        return corroborate_restored_counter(cell, read)

    def _dimmed_quantity(self, cell: np.ndarray, raw: CounterReading, *, corroborate: bool = False) -> int | None:
        if not self._complete_ocr:
            return None
        read = partial(self._read_stack, retry=True, min_score=self.config.quantity_min_score, scored=True)
        if not corroborate:
            return recover_counter(cell, raw, read)
        if raw.confirmed and raw.count >= 10 and raw.score >= STRONG_COUNTER:
            return self._confirm_long_counter(cell, raw.count)
        verified = partial(read, counter_check="verified")
        ink = counter_crops(cell, verified)
        count = corroborate_restored_counter(cell, verified, allow_soft_original=True, ink=ink)
        if count is not None and count > 1:
            return self._confirm_long_counter(cell, count)
        bright = brighten(cell)
        if count is None:
            # A dim counter can be invisible in the raw view. Require both full restored views
            # to agree on every digit, or one strong complete view to agree with the raw read.
            restored = [CounterReading(*verified(view)) for view in (bright, brighten(cell, neutral=True))]
            original = raw.count if raw.confirmed else None
            if original is not None:
                # One restoration can drop the last digit. It cannot veto two complete readings.
                restored = [view for view in restored if not str(original).startswith(str(view.count)) or view.count == original]
            count = agreed_counter(restored, original=original, require_corroboration=True)
            if count is None:
                if raw.score or any(ink) or any(view.score for view in restored):
                    return None
                if any(view and view.count >= 10 for view in counter_crops(bright, verified)):
                    return None
                count = 1
        if count == 1:
            # Two full views can lose the same trailing digits where ink meets art.
            # A narrow crop can expose that loss, but may itself clip another digit.
            prefix = counter_prefix(bright, verified)
            if (prefix is not None and prefix.count >= 10 and prefix.confirmed
                    and prefix.score >= STRONG_COUNTER and str(prefix.count).startswith("1")):
                return None
        return self._confirm_long_counter(cell, count)

    def _read_stack(
        self, cell_bgr: np.ndarray, *, retry: bool, corroborate_dimmed: bool = False, min_score: float = 0.0,
        max_digits: int | None = None, scored: bool = False, narrow: bool = False,
        counter_check: Literal["crowded", "dimmed", "isolated", "verified", "wide"] | None = None,
        expected_ink: np.ndarray | None = None,
        confirm_count: int | None = None,
    ) -> tuple[int | None, bool] | tuple[int | None, bool, float]:
        """`max_digits`: exclude readings with more digits and take the best that fits.
        `scored`: also returns the chosen reading's score. `narrow`: a wide glyph that fails to match is
        compared again at reduced width. `expected_ink`: all visible strokes must be explained by its glyphs.
        `confirm_count`: return as soon as a verified reading accounts for the ink and agrees with this count."""
        if not self._complete_ocr:  # A partial reading is not evidence for accepting the art.
            return (1, False, 0.0) if scored else (1, False)
        cfg = self.config
        attempts = [(cfg.digit_threshold, cfg.stack_roi_height_frac)]
        adaptive_attempt = None
        low_cut = None
        planes = CornerPlanes(cell_bgr)  # Compute corner grayscale and saturation once for all attempts.
        if retry:
            h, w = cell_bgr.shape[:2]
            peak = np.percentile(planes.get(max(1, round(h * 0.27)), max(1, round(w * 0.24)))[0], 95)
            short_roi = min(cfg.stack_roi_height_frac, 0.30)
            if peak >= cfg.digit_threshold - 50:
                higher = min(255, cfg.digit_threshold + max(12, round((peak - cfg.digit_threshold) / 2)))
                thresholds = (higher, max(0, cfg.digit_threshold - 30))
            else:
                thresholds = (max(35, round(peak * 0.72)), max(35, round(peak * 0.60)))
            attempts.extend(
                (threshold, height)
                for height in (short_roi, cfg.stack_roi_height_frac)
                for threshold in thresholds
            )
            low_cut = max(35, round(peak * _LOW_CUT_FRACTION))
            if low_cut < thresholds[1] - 4 or peak < cfg.digit_threshold:
                attempts.extend((low_cut, height) for height in (short_roi, cfg.stack_roi_height_frac))
            else:
                low_cut = None
            # An intermediate threshold preserves strokes that disappear at a high threshold without joining the artwork.
            intermediate = max(round(peak * 0.90), cfg.digit_threshold - 10 if peak >= 120 else 35)
            adaptive_attempt = (intermediate, cfg.stack_roi_height_frac)
            if adaptive_attempt not in attempts:
                attempts.append(adaptive_attempt)
            else:
                adaptive_attempt = None

        quantity, best_score, best_glyphs = 1, 0.0, None
        readings: list[tuple[int, float, list[Glyph]]] = []
        corroborated = set()
        cache = {}
        for attempt, (threshold, height) in enumerate(dict.fromkeys(attempts)):
            floor = cfg.digit_min_confidence if attempt == 0 else max(0.71, cfg.digit_min_confidence)
            extra = _LOW_CUT_PENALTY if threshold == low_cut else 0.0
            for glyphs, segmentation_penalty in digit_candidates(
                cell_bgr, cfg, self._digit_mean_width, self._digit_mean_height, threshold, height, planes,
            ):
                value, score = self._match_digits(glyphs, floor, segmentation_penalty + extra, cache, narrow)
                if max_digits is not None and value >= 10**max_digits:
                    continue
                if (confirm_count == value and score > min_score
                        and counter_digits_agree(value, glyphs, cache, cell_bgr.shape[0])
                        and (expected_ink is None or counter_ink_covered(expected_ink, glyphs))):
                    return (value, True, score) if scored else (value, True)
                if score > 0:
                    readings.append((value, score, glyphs))
                if score > best_score:
                    quantity, best_score, best_glyphs = value, score, glyphs
                if corroborate_dimmed and score > 0 and (value >= 10 or (threshold, height) != adaptive_attempt):
                    corroborated.add(value)
        if best_glyphs is not None:
            quantity, best_score, best_glyphs = extend_reading(quantity, best_score, best_glyphs, readings)
            quantity = _recover_stems(quantity, best_score, best_glyphs, readings)
        supported = best_score > max(0.0, min_score)
        if not supported and best_glyphs is not None and quantity > 1:
            supported = self._stack_shape_confirms(quantity, best_glyphs, cache)
        # A lone glyph isolated only by the highest adaptive threshold may be icon art.
        stack_read = supported and (not corroborate_dimmed or quantity in corroborated)
        if counter_check == "wide" and stack_read:
            stack_read = self._wide_stack_agrees(cell_bgr, quantity, best_score)
        elif counter_check == "dimmed":
            # Only a complete, validated counter can bypass the restored views.
            if stack_read and quantity >= 10 and best_score >= STRONG_COUNTER:
                stack_read = counter_digits_agree(quantity, best_glyphs, cache, cell_bgr.shape[0])
        elif counter_check and stack_read and (
            quantity >= 10 or best_score >= STRONG_COUNTER or (counter_check != "isolated" and quantity > 1)
        ):
            valid = counter_digits_agree(quantity, best_glyphs, cache, cell_bgr.shape[0])
            if counter_check in ("isolated", "verified"):
                stack_read = valid
            elif not valid or best_score < min_score:
                corrected = corroborate_counter(cell_bgr, quantity, lambda ink: self._read_stack(
                    ink, retry=True, min_score=min_score, scored=True, counter_check="verified",
                ), crowded=True, require_corroboration=True, original_score=best_score)
                if corrected is None:
                    return (None, False, best_score) if scored else (None, False)
                quantity = corrected
        if expected_ink is not None and stack_read:
            stack_read = counter_ink_covered(expected_ink, best_glyphs)
        return (quantity, stack_read, best_score) if scored else (quantity, stack_read)

    def _stack_shape_confirms(self, quantity: int, glyphs: list[Glyph], cache: dict) -> bool:
        """A stack penalized for cropping can still have readable glyphs (Wisdom 30, score 0.597 after −0.26).

        Each position needs its own digit. An isolated glyph requires template and kNN agreement,
        with the single-digit template threshold. In a sequence, each position already shares the others'
        baseline, so a strong template or kNN match also qualifies.
        """
        digits = str(quantity)
        if len(digits) != len(glyphs):
            return False
        for char, glyph in zip(digits, glyphs):
            match = cache.get((glyph.pixels.shape, glyph.pixels.tobytes()))
            if match is None:
                return False
            digit = int(char)
            template, correlation, neighbor, similarity = match
            agrees = template == neighbor == digit and similarity >= _AGREE_MIN_SIMILARITY
            if len(digits) == 1:
                return agrees and correlation >= self.config.digit_min_confidence
            if template == digit and correlation >= self.config.digit_min_confidence:
                continue
            if neighbor == digit and (
                similarity >= self.config.digit_knn_fallback or (agrees and correlation >= _AGREE_MIN_CORRELATION)
            ):
                continue
            return False
        return True

    def _match_digits(
        self,
        glyphs: list[Glyph],
        floor: float,
        segmentation_penalty: float,
        cache: dict[tuple[tuple[int, ...], bytes], DigitMatch],
        narrow: bool = False,
    ) -> tuple[int, float]:
        digits, scores = [], []
        dropped = 0.0
        for index, glyph in enumerate(glyphs):
            pixels = glyph.pixels
            key = (pixels.shape, pixels.tobytes())
            if key not in cache:
                cache[key] = self._match_digit(pixels)
            template, correlation, neighbor, similarity = cache[key]
            agree = (
                template == neighbor
                and correlation >= _AGREE_MIN_CORRELATION
                and similarity >= _AGREE_MIN_SIMILARITY
            )
            if narrow and correlation < floor and similarity < self.config.digit_knn_fallback and not agree:
                narrowed = self._narrowed_match(pixels, floor)
                if narrowed is not None:  # Wide font: glyph matches at a reduced width.
                    template, correlation, neighbor, similarity = narrowed
                    agree = template == neighbor
                    dropped = max(dropped, _WIDE_GLYPH_PENALTY)
            if correlation < floor and similarity < self.config.digit_knn_fallback and not agree:
                if (  # Final glyph taller than the number and matching no digit: art joined to the last digit.
                    digits and index == len(glyphs) - 1
                    and pixels.shape[0] >= _TRAILING_ART_MIN_HEIGHT * glyphs[0].pixels.shape[0]
                ):
                    dropped = _TRAILING_ART_PENALTY
                    glyphs = glyphs[:-1]
                    break
                return 1, 0.0
            # A bad neighbor should not replace a digit recognized by a template.
            digit = template if agree else neighbor if similarity >= 0.77 or correlation < floor else template
            if not digits and digit == 0:
                # Stack counts do not start with zero. Wide-font "8" and "6" can match the 0 template at their wide glyph shape.
                narrowed = self._narrowed_match(pixels, floor) if narrow else None
                if narrowed is None or narrowed[0] == 0:
                    return 1, 0.0
                digit, correlation, _, similarity = narrowed
                dropped = max(dropped, _WIDE_GLYPH_PENALTY)
            digits.append(str(digit))
            if similarity:
                scores.append(0.45 * correlation + 0.55 * similarity)
            else:
                scores.append(correlation)
        weakest = (min(scores) + sum(scores) / len(scores)) / 2
        line_height = max(glyph.pixels.shape[0] for glyph in glyphs)
        baseline_spread = max(glyph.bottom for glyph in glyphs) - min(glyph.bottom for glyph in glyphs)
        height_spread = line_height - min(glyph.pixels.shape[0] for glyph in glyphs)
        misalignment = 0.25 * max(0, max(baseline_spread, height_spread) - 1) / line_height
        # More digits add evidence but do not make up for a poor or clipped shape.
        quantity = int("".join(digits))
        # An isolated vertical stroke often survives thresholding of an incomplete sequence.
        stroke_penalty = 0.12 if quantity == 1 else 0.0
        quality = weakest + 0.075 * min(len(digits) - 1, 3) - segmentation_penalty - misalignment - stroke_penalty - dropped
        return quantity, quality

    def _confirmed_quantity(self, cell_bgr: np.ndarray, quantity: int | None, stack_read: bool, score: float,
                            *, try_wide: bool) -> int | None:
        """Resolves the stack for confirmed art, with a second chance for wide fonts."""
        if quantity is None or not self._complete_ocr:
            return None
        min_score = self.config.quantity_min_score
        if try_wide and (not stack_read or quantity == 1 and score < min_score) and self._has_wide_glyph(cell_bgr):
            wide, wide_read, wide_score = self._read_stack(
                cell_bgr, retry=True, min_score=min_score, narrow=True, scored=True, counter_check="wide",
            )
            if wide_read:
                return wide
            score = max(score, wide_score)
        if stack_read:
            return quantity
        return None if score > 0 else 1

    def _has_wide_glyph(self, cell_bgr: np.ndarray) -> bool:
        """Cheap filter before rereading a wide font. At the default threshold, does the corner have a
        wide (_WIDE_GLYPH), digit-height component aligned like a number? One segmentation without digit matching.
        Without it, each recognized cell with no count reran the whole corner reading: 40 times in 12 native captures,
        none with stacks, adding 9.6 ms per inventory in the performance comparison (2026-11-27)."""
        if not self._digit_mean_width or not self._digit_mean_height:
            return False
        blobs, _, _ = _extract_glyphs(cell_bgr, self.config)
        wide = _WIDE_GLYPH * self._digit_mean_width / self._digit_mean_height
        return any(blob.pixels.shape[1] >= wide * blob.pixels.shape[0] for blob in blobs)

    def _wide_stack_agrees(self, cell: np.ndarray, quantity: int, score: float) -> bool:
        """Recheck complete glyphs, since the retry's shorter crop can clip a wide digit."""
        glyphs, _, _ = _extract_glyphs(cell, self.config)
        matches = {(g.pixels.shape, g.pixels.tobytes()): self._match_digit(g.pixels) for g in glyphs}
        agreement = False

        def verify_width(pixels):
            nonlocal agreement
            readings = list(self._wide_matches(pixels, self.config.digit_min_confidence))
            if len(readings) >= 2 and len({reading[0] for reading in readings}) == 1:
                agreement = True
                return readings[0]
            return next((r for r in readings if min(r[1], r[3]) >= STRONG_COUNTER), None)

        return counter_digits_agree(quantity, glyphs, matches, cell.shape[0], narrow=verify_width) and (
            agreement or score >= STRONG_COUNTER
        )

    def _narrowed_match(self, pixels: np.ndarray, floor: float) -> DigitMatch | None:
        """Matches a wide glyph at reduced widths (_WIDE_GLYPH_SQUEEZE). Uses the first factor where the template and
        kNN agree on the digit with their minimum agreement scores and the template passes the threshold.
        None if the glyph is not wide or no factor qualifies."""
        return next(self._wide_matches(pixels, floor), None)

    def _wide_matches(self, pixels: np.ndarray, floor: float):
        height, width = pixels.shape[:2]
        if not self._digit_mean_width or not self._digit_mean_height:
            return None
        if width < _WIDE_GLYPH * self._digit_mean_width * height / self._digit_mean_height:
            return None
        widths = dict.fromkeys(max(2, round(width * factor)) for factor in _WIDE_GLYPH_SQUEEZE)
        for target in widths:
            narrow = cv2.resize(pixels, (target, height), interpolation=cv2.INTER_AREA)
            match = self._match_digit(narrow)
            template, correlation, neighbor, similarity = match
            if template == neighbor and correlation >= floor and similarity >= _AGREE_MIN_SIMILARITY:
                yield match

    def _match_digit(self, pixels: np.ndarray) -> DigitMatch:
        """Glyph digit (template + kNN). Pure function of pixels, memoized in a small LRU."""
        key = (pixels.shape, pixels.tobytes())
        memo = self._digit_memo
        with self._digit_lock:
            hit = memo.get(key)
            if hit is not None:
                memo.move_to_end(key)
                return hit
        hit = self._match_digit_uncached(pixels)  # Outside the lock because this is a pure function of the pixels.
        with self._digit_lock:
            memo[key] = hit
            if len(memo) > _DIGIT_MEMO_SIZE:
                memo.popitem(last=False)
        return hit

    def _match_digit_uncached(self, pixels: np.ndarray) -> DigitMatch:
        canvas = _normalize_digit_patch(pixels, _DIGIT_COMP_H, _DIGIT_COMP_W)
        if canvas is None:
            return 0, 0.0, 0, 0.0
        # Put all 10 templates in one multiplication to rank candidates. The final score comes from
        # cv2.matchTemplate on those close to the best one, preserving prior results.
        digits, (th, tw), matrix = self._digit_matrix
        windows = sliding_window_view(canvas.astype(np.float64), (th, tw)).reshape(-1, th * tw)
        centered = windows - windows.mean(axis=1, keepdims=True)
        norms = np.linalg.norm(centered, axis=1)
        approx = ((centered @ matrix.T) / np.where(norms > 1e-12, norms, np.inf)[:, None]).max(axis=0)
        cutoff = approx.max() - _DIGIT_RANK_SLACK
        near = [d for d, v in zip(digits, approx) if v >= cutoff]
        correlation, digit = max(
            (float(cv2.matchTemplate(canvas, self._digit_templates[d], cv2.TM_CCOEFF_NORMED).max()), d)
            for d in near
        )
        found = self._digit_knn.classify(pixels) if self._digit_knn is not None else None
        neighbor, similarity = found if found is not None else (0, 0.0)
        return int(digit), correlation, neighbor, similarity

    def _score_templates(
        self,
        cand_idx: np.ndarray,
        patch_f32: np.ndarray,
        patch_sq: np.ndarray,
        shifts: list[tuple[int, int, int, int]],
        templates: np.ndarray,
    ) -> np.ndarray:
        """Centered per-channel correlations with alpha weights and masked corners."""
        pixels = np.stack(
            [patch_f32[y0:y1, x0:x1].reshape(-1, 3) for y0, y1, x0, x1 in shifts], axis=2
        )
        energy = np.stack(
            [patch_sq[y0:y1, x0:x1].reshape(-1) for y0, y1, x0, x1 in shifts],
            axis=1,
        )
        weights = self._mask_sq_vectors[cand_idx]
        weighted_sums = (weights @ pixels.reshape(len(pixels), -1)).reshape(len(cand_idx), 3, len(shifts))
        variance = weights @ energy - np.sum(weighted_sums ** 2, axis=1) / self._mask_sums[cand_idx, None]
        # Multiplying by the already centered template avoids subtracting the patch mean.
        num = templates[cand_idx] @ pixels.reshape(-1, len(shifts))
        return np.clip(
            np.divide(num, np.sqrt(np.maximum(variance, 0)), out=np.zeros_like(num), where=variance > 1e-8),
            0.0,
            1.0,
        )

    def _resolve_tier(self, index: int, cell_bgr: np.ndarray, *, dimmed: bool) -> CatalogItem | None:
        variants = self._tier_candidates.get(index)
        if variants is None:
            return self._tmpl_items[index]
        if index in self._level_indices:
            if is_uncut_gem(self._tmpl_items[index].name):
                return variants.get(read_level(cell_bgr, dimmed=True, strict=True))
            return self._level_member(variants, read_level(cell_bgr, dimmed=dimmed))
        return variants.get(_read_tier(cell_bgr, dimmed=dimmed))

    def _level_member(self, variants: dict[int, CatalogItem], level: int | None) -> CatalogItem | None:
        """Member of a "(Level N)" family (level_families): the read level, None if the currency catalog
        lacks that level, or the cheapest at current quotes if the Roman numeral was not read."""
        tie = getattr(self.catalog, "tie_price", None)
        return pick(variants, level, lambda item: tie(item.id) if tie else (self.catalog.get(item.id) or item).value_divine)

    def _family_member(self, family: dict[int, CatalogItem], cell: np.ndarray) -> CatalogItem | None:
        """Family member from the Roman numeral in a dimmed cell (dimmed.numeral): level for
        "(Level N)" families, tier (Greater = II, Perfect = III) for the rest."""
        if any(item.id in self._level_ids for item in family.values()):
            if is_uncut_gem(next(iter(family.values())).name):
                return family.get(read_level(cell, dimmed=True, strict=True))
            return self._level_member(family, numeral(cell, read_level, lambda c: read_level(c, dimmed=True)))
        return family.get(numeral(cell, _read_tier, lambda c: _read_tier(c, dimmed=True)))

    def _match_cell(
        self, cell_bgr: np.ndarray, *, linear: bool = False, dimmed_tier: bool = False,
    ) -> tuple[CatalogItem | None, float]:
        """Best catalog icon and correlation, without the twins list."""
        matched, score, _ = self._match_ranked(cell_bgr, linear=linear, dimmed_tier=dimmed_tier)
        return matched, score

    def _match_ranked(
        self, cell_bgr: np.ndarray, *, linear: bool = False, dimmed_tier: bool = False,
    ) -> tuple[CatalogItem | None, float, list[int]]:
        """Best icon, correlation, and close twins (indices, winner first, or [] if there is no contest).
        Return the list with the result instead of storing it on the reader. Currency reading runs in two threads
        at once (UniqueReader._read_coins_split), so an instance-stored list could come from the other cell."""
        n_templates = len(self._tmpl_items)
        if n_templates == 0:
            return None, 0.0, []

        c, b, pc = self.config.canonical_size, self._border_px, self._patch_crop
        cell_canon = _resize_image(cell_bgr, (c, c))
        signal = self._linear_signal(cell_canon) if linear else self._icon_signal(cell_canon)
        patch_f32 = signal[pc : c - pc, pc : c - pc]
        patch_sq = np.sum(patch_f32 ** 2, axis=2)
        templates = self._linear_vectors if linear else self._tmpl_vectors

        k = min(self.config.prefilter_top_k, n_templates)
        early_stop = max(
            self.config.early_stop_confidence,
            self.config.min_confidence,
            self.config.unstacked_min_confidence,
            self.config.multicell_min_confidence,
        )
        if k >= n_templates:
            cand_idx = np.arange(n_templates, dtype=np.intp)
        else:
            coarse = self._descriptors @ self._compute_descriptor(cell_canon[b : c - b, b : c - b])
            top_k = np.argpartition(coarse, -k)[-k:]
            order = np.argsort(coarse[top_k])[::-1]
            cand_idx = top_k[order]

            if k >= 2 and float(coarse[cand_idx[0]] - coarse[cand_idx[1]]) >= self.config.prefilter_early_margin:
                best_score = float(self._score_templates(
                    cand_idx[:1], patch_f32, patch_sq, [self._center_shift], templates,
                )[0, 0])
                if best_score >= early_stop:
                    return self._resolve_tier(int(cand_idx[0]), cell_bgr, dimmed=dimmed_tier), best_score, []

        peak_scores = self._score_templates(cand_idx, patch_f32, patch_sq, [self._center_shift], templates)[:, 0]
        if peak_scores.max() < early_stop and self.config.search_margin > 0:
            peak_scores = self._score_templates(cand_idx, patch_f32, patch_sq, self._shift_slices, templates).max(axis=1)
        best_row = int(np.argmax(peak_scores))
        best_idx, best_score = int(cand_idx[best_row]), float(peak_scores[best_row])
        if best_score < self.config.min_confidence:
            return None, best_score, []
        if best_score >= self.config.unstacked_min_confidence and np.count_nonzero(
            peak_scores >= best_score - _AMBIGUOUS_ICON_MARGIN
        ) >= 2:
            linear_cell = signal if linear else self._linear_signal(cell_canon)
            challenger = self._icon_details.challenger(best_idx, linear_cell)
            if challenger is not None:
                # The detail comparison can recover an icon excluded by color screening.
                # Overall correlation still needs to confirm the art and support the final confidence.
                score = float(self._score_templates(
                    np.array([challenger]), patch_f32, patch_sq, self._shift_slices, templates,
                ).max())
                if score >= max(self.config.min_confidence, best_score - _DETAIL_MAX_CORRELATION_DROP):
                    best_idx, best_score = challenger, score
        close = [int(cand_idx[i]) for i in np.argsort(-peak_scores) if peak_scores[i] >= best_score - _TWIN_MARGIN]
        ranked = [best_idx] + [i for i in close if i != best_idx]
        return self._resolve_tier(best_idx, cell_bgr, dimmed=dimmed_tier), best_score, ranked

    def _read_occupied_cell(self, cell: np.ndarray, multicell: bool) -> tuple[CatalogItem | None, float, int | None]:
        item, score, count = self._read_cell_art_and_stack(cell, multicell)
        if (item is not None and score < self.config.unstacked_min_confidence
                and item.name in ("Core Destabiliser", "Greater Essence of Opulence")):
            # An Exalted counter can make these weak artwork matches look
            # stacked. Let the other reader inspect the cell independently.
            return None, score, None
        if item is not None and item.name in RECHECK_ART and count in (None, 1) and not is_dimmed(cell):
            exalted = item.name == "Exalted Orb"
            isolated = partial(self._read_stack, retry=True, min_score=self.config.quantity_min_score,
                               scored=True, counter_check="verified" if exalted else "isolated")
            count = corroborate_counter(cell, count, isolated, require_corroboration=exalted)
            if count is None and exalted:
                count = corroborate_restored_counter(cell, isolated)
        if item is not None and item.name == "Exalted Orb":
            count = self._check_exalted_counter(cell, count)
            if is_dimmed(cell):
                self._cell_cache.put(pixel_key(cell, "pilha", True), count)
        elif item is not None and item.name == "Chaos Orb" and count == 1 and not is_dimmed(cell):
            count = self._check_counter_contrast(cell, count)
        return item, score, count

    def _read_cell_art_and_stack(self, cell: np.ndarray, multicell: bool) -> tuple[CatalogItem | None, float, int | None]:
        first = self._read_lit_cell(cell, multicell)
        item, score = first[:2]
        family = item is None or item.id in self._tier_family
        # Item dimmed by the search filter (dimmed.py). Read again with brightness restored only when the
        # first read failed, returned a family member (the numeral disappears when dimmed), or scored low
        # (DIM_RECHECK_BELOW: art at 1/4 contrast loses to similar art).
        if multicell or (not family and score >= DIM_RECHECK_BELOW) or not is_dimmed(cell):
            return first
        bright = brighten(cell)
        # Stretching brightness stretched noise as well. A "1" found in stretched art admitted an icon outside the
        # catalog at 0.77. The second reading requires the unstacked item correlation or a stack of at least 2 digits
        # (DIM_STACKED_MIN). Matching alone decides before the full reading (ordinary dark cells stop here).
        minimum = self.config.unstacked_min_confidence
        probe, probe_score, _ = self._match_ranked(bright)
        if not family and (probe is None or probe.id == item.id or probe_score <= score):
            return first  # Low score, but the brightened cell confirms the reading or does no better.
        second = (None, 0.0, 1)
        if probe_score >= self.config.min_confidence:
            second = self._read_lit_cell(bright, False)
            # Below the unstacked item correlation, require a stack of at least 2 digits in the brightened cell. The
            # 0.77 false match relied on a "1" from stretched art. Scroll with stack 26 in the measurement sample: 0.825.
            if second[1] < minimum and (second[2] or 0) < DIM_STACKED_MIN:
                second = (None, 0.0, second[2])
        matched, confidence = prefer_dimmed(first[:2], second[:2], self._tier_family,
                                            lambda family: self._family_member(family, cell))
        if matched is None:
            # First pass read a family member, but the brightened cell's numeral indicates a tier absent from the
            # currency catalog (Greater Orb of Transmutation). Leave the cell to the extended currency reader.
            return (None, first[1], first[2] or 1) if item is not None else first
        if item is not None and not family and matched.id == item.id:
            return first  # Same reading, with the stack that was already read.
        return matched, confidence, self.read_quantity(cell, exalted=matched.name == "Exalted Orb")

    def _read_lit_cell(self, cell: np.ndarray, multicell: bool) -> tuple[CatalogItem | None, float, int | None]:
        matched, confidence, quantity, ranked = self._accept_cell(cell, multicell)
        if matched is not None and len(ranked) >= 2 and matched == self._resolve_tier(ranked[0], cell, dimmed=False):
            # Only after acceptance: twin tie-breaking picks among twins and never decides whether the cell has an item.
            twin = self._twins.resolve(cell, ranked)
            if twin != ranked[0]:
                replacement = self._resolve_tier(twin, cell, dimmed=False)
                if (replacement is not None and replacement.category != matched.category
                        and confidence < self.config.unstacked_min_confidence):
                    # A counter opened the door to this weak match. Require
                    # independent artwork support before changing categories.
                    linear, _ = self._match_cell(cell, linear=True)
                    if linear != replacement:
                        return None, confidence, None
                matched = replacement or matched
        return matched, confidence, quantity

    def _accept_cell(self, cell: np.ndarray, multicell: bool) -> tuple[CatalogItem | None, float, int | None, list[int]]:
        """(accepted item or None, correlation, stack, twins from the first match for tie-breaking, or [] if rejected)."""
        matched, confidence, ranked = self._match_ranked(cell)
        h, w = cell.shape[:2]
        dy, dx = round(h * 0.14), round(w * 0.14)
        dark = cell[dy : h - dy, dx : w - dx].max(initial=0) <= _DIMMED_MAX_CHANNEL
        linear_match = None
        if multicell and (matched is None or confidence < self.config.multicell_min_confidence):
            return None, 0.0, 1, []
        minimum = self.config.unstacked_min_confidence
        recover_dimmed = dark and not multicell and (matched is None or confidence < minimum)
        dimmed = dark and is_dimmed(cell)
        quantity, stack_read, stack_score = self._read_stack(
            cell, retry=matched is not None or dark, corroborate_dimmed=recover_dimmed,
            min_score=self.config.quantity_min_score, scored=True,
            counter_check="dimmed" if dimmed else
            "crowded" if matched is not None and matched.name == "Exalted Orb" else None,
        )
        stack_confirms_icon = stack_read and stack_score > self.config.quantity_min_score
        if recover_dimmed:
            linear_match = self._match_cell(cell, linear=True, dimmed_tier=True)
            candidate, score = linear_match
            # A corroborated counter helps when the linear art already has strong NCC.
            if candidate is not None and score > confidence and (
                (candidate == matched and score >= _STRONG_CORRELATION)
                or (stack_read and quantity > 1 and score >= 0.92)
            ):
                matched, confidence = candidate, score

        if not stack_confirms_icon and confidence < minimum:
            return None, confidence, quantity if stack_read else 1, []
        if matched is not None and not stack_confirms_icon and confidence < _STRONG_CORRELATION:
            # A moderate similarity without a counter requires agreement between both artwork representations.
            if linear_match is None:
                linear_match = self._match_cell(cell, linear=True, dimmed_tier=dark)
            candidate, score = linear_match
            # Disagreement only between close twins (runes, essences) is still agreement about the art.
            # Tie-breaking picks the name afterward.
            twins = {
                self._resolve_tier(i, cell, dimmed=False) for i in ranked[1:]
                if self._icon_details.silhouette_similarity(ranked[0], i) >= _TWIN_MIN_SILHOUETTE
            }
            if score < minimum or (candidate != matched and candidate not in twins):
                return None, confidence, quantity if stack_read else 1, []
        if matched is None:
            return None, confidence, quantity if stack_read else 1, []
        if dimmed:
            exalted = matched.name == "Exalted Orb"
            count = self._dimmed_quantity(cell, CounterReading(quantity, stack_read, stack_score),
                                          corroborate=exalted)
            if not exalted:
                self._cell_cache.put(pixel_key(cell, "pilha", False), count)
        else:
            count = self._confirmed_quantity(cell, quantity, stack_read, stack_score, try_wide=not dark)
        return matched, confidence, count, ranked

    def _cell_failed(self, row: int, col: int, error: Exception) -> None:
        """A cell that raised an unexpected error becomes unread. The type and traceback go to the module
        log and to `cell_errors`, which the engine drains into truediv.log after each reading."""
        logger.error("Célula (%d, %d) não lida: %s", row, col, type(error).__name__, exc_info=error)
        stack = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        self.cell_errors.append(f"Célula ({row}, {col}) não lida: {type(error).__name__}.\n{stack.rstrip()}")

    def read(self, image: ImageInput, rect: GridRect) -> SnapshotResult:
        """Reads all cells of a GridRect and returns a SnapshotResult."""
        return self._read(image, rect, None)

    def read_positions(self, image: ImageInput, rect: GridRect, positions) -> SnapshotResult:
        """Reads only the requested (row, column) cells with the same results as `read` would give
        for them. Occupancy is measured in those cells and their neighbors, and the multi-cell item test checks only
        boundaries that touch them. Used after segmentation on 1x1 pieces."""
        return self._read(image, rect, set(positions))

    def _read(self, image: ImageInput, rect: GridRect, wanted: set | None) -> SnapshotResult:
        t0 = time.perf_counter()
        bgr = _load_bgr_image(image, rect)
        x_edges = _grid_edges(0, rect.width, rect.cols)
        y_edges = _grid_edges(0, rect.height, rect.rows)
        cells = [
            [bgr[y0:y1, x0:x1] for x0, x1 in zip(x_edges, x_edges[1:])]
            for y0, y1 in zip(y_edges, y_edges[1:])
        ]
        # Positional reading: each requested cell comes from cache if its pixels and those of its 4
        # neighbors were read before (occupancy and multi-cell tests only inspect them).
        keys, readings = {}, {}
        if wanted is not None:
            for r, c in wanted:
                around = [cells[rr][cc] if 0 <= rr < rect.rows and 0 <= cc < rect.cols else None
                          for rr, cc in ((r, c), (r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1))]
                keys[(r, c)] = pixel_key(*around)
                cached = self._cell_cache.get(keys[(r, c)])
                if cached is not None:
                    readings[(r, c)] = cached
        todo = None if wanted is None else {rc for rc in wanted if rc not in readings}
        if todo is None:
            occupied = np.array([[not self._is_empty_cell(cell) for cell in row] for row in cells])
        else:
            occupied = np.zeros((rect.rows, rect.cols), bool)
            near = todo | {(r + dr, c + dc) for r, c in todo for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0))}
            for r, c in near:
                if 0 <= r < rect.rows and 0 <= c < rect.cols:
                    occupied[r, c] = not self._is_empty_cell(cells[r][c])
        multicell = _multicell_slots(bgr, x_edges, y_edges, occupied, todo) if todo is None or todo else occupied
        if todo is not None:
            occupied = occupied & np.array([[(r, c) in todo for c in range(rect.cols)] for r in range(rect.rows)])
        failed = set()
        for row, col in zip(*np.nonzero(occupied)):
            row, col = int(row), int(col)
            try:
                readings[(row, col)] = (True, *self._read_occupied_cell(cells[row][col], multicell[row, col]))
            except Exception as error:  # noqa: BLE001 - Keep reading the grid if one cell raises an unexpected error.
                readings[(row, col)] = (True, None, 0.0, 1)  # Occupied and unread.
                failed.add((row, col))
                self._cell_failed(row, col, error)
        if todo is not None:
            for rc in todo:
                readings.setdefault(rc, (False, None, 0.0, 0))  # Empty cell.
                if rc not in failed:  # Do not cache the failure. Retry at the next capture.
                    self._cell_cache.put(keys[rc], readings[rc])
        items: list[DetectedItem] = []
        unrecognized_cells = 0
        total_divine = total_exalted = 0.0

        for (row, col) in sorted(readings):
            is_occupied, matched, confidence, quantity = readings[(row, col)]
            if not is_occupied:
                continue
            if matched is None:
                unrecognized_cells += 1
                items.append(DetectedItem(row, col, None, None, quantity, confidence, 0.0, 0.0, 0.0))
                continue
            if matched.id in CRISIS_FRAGMENT_IDS:
                quantity = 1
            if quantity is None:
                unrecognized_cells += 1
                items.append(DetectedItem(row, col, matched.id, matched.name, None, confidence, None, None, None,
                                          pending_item_id=matched.id))
                continue
            priced = self.catalog.get(matched.id) or matched  # Price always comes from the current quote.
            val_div, val_exa = priced.value_divine * quantity, priced.value_exalted * quantity
            total_divine += val_div
            total_exalted += val_exa
            items.append(
                DetectedItem(row, col, matched.id, matched.name, quantity, confidence, priced.value_divine, val_div, val_exa)
            )

        return SnapshotResult(
            items=items,
            empty_cells=(rect.rows * rect.cols if wanted is None else len(wanted)) - len(items),
            unrecognized_cells=unrecognized_cells,
            total_divine=total_divine,
            total_exalted=total_exalted,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )


def _parse_rect(raw: str) -> GridRect:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) not in (4, 6):
        raise argparse.ArgumentTypeError("Formato esperado para --rect: L,T,W,H")
    try:
        vals = [int(p) for p in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Coordenadas de --rect devem ser inteiras") from exc
    if len(vals) == 4:
        return GridRect(left=vals[0], top=vals[1], width=vals[2], height=vals[3])
    return GridRect(left=vals[0], top=vals[1], width=vals[2], height=vals[3], cols=vals[4], rows=vals[5])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lê um screenshot de inventário 12x5 do PoE 2.")
    parser.add_argument("screenshot", type=Path, help="Caminho do arquivo de screenshot")
    parser.add_argument("--rect", type=_parse_rect, help="Retângulo L,T,W,H (padrão: automático)")
    parser.add_argument("--cache", type=Path, default=Path("data/cache"), help="Pasta do catálogo")
    parser.add_argument("--digits", type=Path, default=_DEFAULT_DIGITS_DIR, help="Pasta com 0.png..9.png")
    parser.add_argument("--debug-grid", type=Path, default=None, help="Salva imagem com grade")
    args = parser.parse_args(argv)

    from truediv.catalog import LocalCatalog  # Late import required by the architecture.
    from truediv.layout import grid_rect_for_image

    try:
        rect = args.rect if args.rect is not None else grid_rect_for_image(args.screenshot, align=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        parser.error("Screenshot ilegível ou fora da calibração.")
    reader = InventoryReader(LocalCatalog(args.cache), VisionConfig(digits_dir=args.digits))
    if args.debug_grid is not None:
        debug_grid(args.screenshot, rect, args.debug_grid)
    result = reader.read(args.screenshot, rect)
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    return 0



def _recover_stems(quantity: int, score: float, glyphs: list[Glyph], readings: list[tuple[int, float, list[Glyph]]]) -> int:
    """Replaces a "1" that was only another digit's stem with a reading at a lower threshold.

    A genuine "1" stays thin when the threshold decreases. If a much wider glyph appears at the same
    position and is read as another digit, and the rest of the reading agrees, keep that reading.
    """
    digits = str(quantity)
    if "1" not in digits or len(digits) != len(glyphs):
        return quantity
    for value, other_score, other_glyphs in readings:
        other = str(value)
        if value == quantity or len(other) != len(digits) or len(other_glyphs) != len(other):
            continue
        if other_score < score - _STEM_MAX_SCORE_DROP:
            continue
        compatible = True
        for d_best, g_best, d_other, g_other in zip(digits, glyphs, other, other_glyphs):
            if d_best == d_other:
                continue
            center_best = (g_best.x + g_best.right) / 2
            center_other = (g_other.x + g_other.right) / 2
            if (
                d_best != "1"
                or abs(center_best - center_other) > _STEM_MAX_CENTER_SHIFT
                or g_other.pixels.shape[1] < _STEM_WIDEN * g_best.pixels.shape[1]
            ):
                compatible = False
                break
        if compatible:
            return value
    return quantity


def _template_matrix(templates: dict[str, np.ndarray]):
    """Centered and normalized digit templates stacked to compute correlation at once."""
    if not templates:
        return [], (0, 0), np.zeros((0, 0))
    digits = list(templates)
    shape = templates[digits[0]].shape
    matrix = np.stack([templates[d].reshape(-1).astype(np.float64) for d in digits])
    matrix -= matrix.mean(axis=1, keepdims=True)
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    return digits, shape, matrix


if __name__ == "__main__":
    raise SystemExit(main())
