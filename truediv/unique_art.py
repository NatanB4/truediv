"""Shortlist and NCC for grid crops (UniqueArt), separated from footprint.py (decision and pricing).

Same calculations as before. The class and constants only moved files. footprint.py re-exports everything.
- Shortlist: the ArcFace head (over MobileNetV2) identifies the TOP unique artworks matching the crop's
  size. If the best NCC is below OPEN_BELOW, expand to as many as WIDE candidates.
- Pixel evidence: aligned NCC of the crop against each candidate icon (`unique_match`), with sockets,
  flask liquid, tooltips, and text masked, plus ensemble lists and second evidence.
"""

from functools import partial

import cv2
import numpy as np

from .dimmed import brighten, grey_art, is_dark, is_dimmed, is_grey
from .pixel_cache import PixelLRU, pixel_key
from .segmenter import COLS, ROWS, Footprint
from .unique_match import TOOLTIP_COVER, ArtMatcher, Calibration, GreyMatcher, padded_crop, text_mask, tooltip_mask
from .unique_ensemble import FUSED_MIN
from .unique_prototypes import extend_head

TOP = 3
WIDE = 6  # Cascade: expand to WIDE candidates when best NCC < OPEN_BELOW (Doedre's Tenure comes in 5th).
OPEN_BELOW = 0.75
_UNIQUE_MIN = Calibration.load().unique_min  # Same threshold as footprint.UNIQUE_MIN (unique NCC).
CASCADE_MIN_CELLS = 1  # Cascade applies to items with at least this many cells.
# The cascade opens only if ArcFace does not rule out a unique. In ground truth, uniques passing
# this check have a margin of ~−0.02, while common items that triggered it had a median of −0.22.
CASCADE_MARGIN = -0.1
# Common-item gate: when ArcFace is very confident that an item is common (best
# unique art − best common art < SKIP_MARGIN), skip NCC. In ground truth, the
# lowest-margin real unique has −0.083. At −0.3, skip ~2/3 of common items.
SKIP_MARGIN = -0.3
RECALL_BLOCKED = 0.01  # Fraction of the region masked by sockets that triggers the ensemble shortlist.
# The socket-based ensemble shortlist opens only under the cascade rule (S3/velocidade r4): best NCC below
# OPEN_BELOW and ArcFace has not ruled out a unique (margin >= CASCADE_MARGIN). In the measurement sample (500 openings, ~11 NCC each),
# the 4 that changed the winner started with NCC <= 0.41 and margin >= −0.01. Among native captures, half of the openings
# were for already confirmed uniques (NCC 0.79–0.99) and none changed the result.
ENSEMBLE_GATED = True  # Enables both ensemble expansion rules (sockets and cascade) from r4.
# Cache limits across captures (entries): ~5 KB for each CNN feature vector.
FEATURE_CACHE_SIZE, SCORED_CACHE_SIZE, FUSED_CACHE_SIZE = 2048, 2048, 1024
# Ensemble cascade without sockets (in one test, Dream Fragments was 16th in the app and 6th in the
# ensemble). With best NCC < OPEN_BELOW, evaluate the first 6 from the ensemble and require high NCC.
ENSEMBLE_CASCADE, ENSEMBLE_CASCADE_MIN = 6, 0.78
# The ensemble cascade opens only with ArcFace margin >= ENSEMBLE_CASCADE_MARGIN (S3/velocidade r4). In the measurement sample, it
# opened ~5 times per capture (6 NCC each, ~30% of NCC work) and was right once with margin −0.17. Below −0.2 lie
# ~1/3 of native openings.
ENSEMBLE_CASCADE_MARGIN = -0.2
# Tooltip: coverage between 2% and 50% of the piece and a margin >= −0.05.
# Run NCC with the tooltip masked for the 6 app candidates and 15 ensemble candidates.
TOOLTIP_MARGIN = -0.05
# Overlay text during shortlisting (S3/uniques): also pass a crop covered by text or tooltip to the CNN
# with the mask filled from neighboring pixels (inpaint, FILL_RADIUS). This view supplies the margin for the second
# segmentation step (margin) and can trigger the tooltip rule, but only high-NCC art qualifies in that case
# (ENSEMBLE_CASCADE_MIN, the same requirement as the ensemble cascade). The shortlist, SKIP/CASCADE gates,
# and ensemble still use the raw crop, and the second evidence uses the better of the two
# views. In the measurement sample, the "ALT Inspect" box hid Dusk Vigil (raw margin −0.12, filled
# +0.06, NCC 0.90). Using only the filled view for second evidence rejected heavily covered uniques (Stone of
# Lazhwar and The Unborn Lich in a measurement sample). Running the tooltip rule without high NCC read the tip of a 3x1 item
# as Prized Pain (0.70 in the measurement sample). With no text on the grid (native captures), nothing changes.
FILL_RADIUS = 3
# Dark, colorless piece (_grey_scores). Among 333 dimmed, rejected, colorless pieces from development
# sets (in the measurement samples, 2026-11-27), grayscale NCC over ALL art of the same size found 4
# true uniques with scores of 0.73–0.85 (The Adorned, Ryslatha's Coil, Maligaro's Virtuosity, and Hyrri's Ire, verified in
# the image, with the next best art at least 0.3 lower). All others scored at most 0.69 (a rune dimmed by
# the search filter, such as Ngamahu's Chosen, the most common false match).
GREY_TOP, GREY_MIN, GREY_LEAD = 4, 0.72, 0.15


class UniqueArt:
    """Shortlist (ArcFace head) and aligned NCC for grid crops."""

    shape = (ROWS, COLS)

    def __init__(self, embedder, head, matcher: ArtMatcher, ensemble=None, *, shape=(ROWS, COLS)) -> None:
        self.shape = shape
        if shape != (ROWS, COLS):
            self._crop = partial(self._crop, shape=shape)
        self.embedder, self.head, self.matcher = embedder, head, matcher
        self.ensemble = ensemble  # Ensemble heads (unique_ensemble): extended shortlist and second evidence.
        self.unique = np.asarray(head.kinds) == "unique"
        self.trained = len(head.icons)  # Training artworks. The following ones are prototypes (unique_prototypes).
        # Per grid: shortlist and NCC for each rectangle already evaluated (art-guided
        # segmentation and identification request the same rectangles, so the CNN runs only once).
        self._grid = None
        self._ranked: dict[Footprint, list[int]] = {}
        self._first: dict[Footprint, int] = {}  # Number of shortlist entries used for the first NCC (TOP + prototypes).
        self._margin: dict[Footprint, float] = {}
        self._ensemble: dict[Footprint, np.ndarray] = {}
        self._filled: dict[Footprint, tuple[np.ndarray, np.ndarray]] = {}  # Covered: (crop, features).
        self._fill_margin: dict[Footprint, float] = {}  # Covered: margin from the filled view.
        self._tooltip: np.ndarray | None = None
        self._tooltip_u8: np.ndarray | None = None
        self._tooltip_boxes: np.ndarray | None = None
        # Across captures (pixel_cache): CNN features, NCC shortlist, and second evidence,
        # cached by fingerprints of exactly the pixels each depends on.
        self._feature_cache = PixelLRU(FEATURE_CACHE_SIZE)
        self._scored_cache = PixelLRU(SCORED_CACHE_SIZE)
        self._fused_cache = PixelLRU(FUSED_CACHE_SIZE)
        self._scored: dict[Footprint, list[tuple[float, int]]] = {}
        self._grey: GreyMatcher | None = None  # Grayscale icons, only for colorless pieces (_grey_scores).

    def extend(self, protos) -> None:
        """Unique artworks without a class in training (unique_prototypes), appended at the end so
        old indices stay the same. Call between captures, never during one."""
        start = len(self.head.icons)
        head = extend_head(self.head, protos)
        if protos.arts:
            self.matcher.files = list(self.matcher.files) + [a.path for a in protos.arts]
            self.matcher.sizes = head.sizes
            if self.ensemble is not None and protos.ensemble is not None:
                self.ensemble.extend(protos.ensemble, [a.names[0] for a in protos.arts],
                                     np.array([a.size for a in protos.arts]), [a.path for a in protos.arts],
                                     list(range(start, start + len(protos.arts))))
        self.head, self.unique = head, np.asarray(head.kinds) == "unique"
        self._grid = None
        self._scored_cache.clear()  # Shortlists depend on known art, but features do not.
        self._fused_cache.clear()

    def _for(self, grid: np.ndarray) -> None:
        if self._grid is not grid:
            self._grid, self._ranked, self._margin, self._scored, self._first = grid, {}, {}, {}, {}
            self._ensemble, self._tooltip, self._tooltip_u8, self._tooltip_boxes, self._filled = {}, None, None, None, {}
            self._fill_margin = {}

    def shortlists(self, grid: np.ndarray, found: list[Footprint], embedder=None) -> list[list[int]]:
        """For each rectangle, unique art of the same size ordered by similarity (up to
        WIDE). Rectangles not yet seen in this grid are grouped in one CNN call
        (`embedder`: another session of the CNN, like the one-thread session in the parallel path)."""
        self._for(grid)
        new = list(dict.fromkeys(f for f in found if f not in self._ranked))
        if new:
            crops = [self._crop(grid, f) for f in new]
            filled = {i: self._fill(grid, f, crops[i]) for i, f in enumerate(new)}
            filled = {i: c for i, c in filled.items() if c is not None}
            views = crops + [filled[i] for i in filled]  # Raw crops and filled versions for covered crops.
            sizes = [(f.width, f.height) for f in new] + [(new[i].width, new[i].height) for i in filled]
            keys = [pixel_key(crop, w, h) for crop, (w, h) in zip(views, sizes)]
            cached = [self._feature_cache.get(key) for key in keys]
            missing = [i for i, value in enumerate(cached) if value is None]
            if missing:
                for i, value in zip(missing, (embedder or self.embedder).embed([views[i] for i in missing])):
                    cached[i] = value
                    self._feature_cache.put(keys[i], value)
            features = np.stack(cached[:len(new)])
            if self.ensemble is not None:
                self._ensemble.update(zip(new, features))  # Ensemble heads are evaluated on demand only (_ens).
            for f, row in zip(new, self.head.similarities(features)):
                ok = self._same_size(f)
                self._ranked[f], self._first[f] = self._rank(row, ok)
                self._margin[f] = self._head_margin(f, row)
            if filled:
                views = np.stack(cached[len(new):])
                for i, view, row in zip(filled, views, self.head.similarities(views)):
                    self._filled[new[i]] = (filled[i], view)
                    self._fill_margin[new[i]] = self._head_margin(new[i], row)
        return [self._ranked[f] for f in found]

    def _same_size(self, f: Footprint) -> np.ndarray:
        return self.unique & (self.head.sizes == (f.width, f.height)).all(axis=1)

    def _head_margin(self, f: Footprint, row: np.ndarray) -> float:
        size = (self.head.sizes == (f.width, f.height)).all(axis=1)
        return float(np.where(size & self.unique, row, -9.0).max() - np.where(size & ~self.unique, row, -9.0).max())

    @staticmethod
    def _crop(grid: np.ndarray, f: Footprint, shape=(ROWS, COLS)) -> np.ndarray:
        cw, ch = grid.shape[1] / shape[1], grid.shape[0] / shape[0]
        return grid[round(f.row * ch):round((f.row + f.height) * ch), round(f.col * cw):round((f.col + f.width) * cw)]

    def _fill(self, grid: np.ndarray, f: Footprint, crop: np.ndarray) -> np.ndarray | None:
        """Crop with overlaid text and tooltip filled from neighboring pixels. None without coverage."""
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        covered = self._crop(self._tooltip, f)
        if not covered.any():
            return None
        return cv2.inpaint(np.ascontiguousarray(crop), covered.astype(np.uint8), FILL_RADIUS, cv2.INPAINT_TELEA)

    def margin(self, f: Footprint) -> float:
        """Best unique − best common art of the same size (head), for a rectangle already shortlisted.
        With text overlaid, use the filled view's margin (FILL_RADIUS)."""
        return self._fill_margin.get(f, self._margin[f])

    def occluded(self, grid: np.ndarray, f: Footprint) -> float:
        """Fraction of the rectangle covered by text or tooltip boxes (same mask as NCC)."""
        self._for(grid)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        cw, ch = grid.shape[1] / self.shape[1], grid.shape[0] / self.shape[0]
        return float(self._tooltip[round(f.row * ch):round((f.row + f.height) * ch),
                                   round(f.col * cw):round((f.col + f.width) * cw)].mean())

    def _rank(self, row: np.ndarray, ok: np.ndarray) -> tuple[list[int], int]:
        """Shortlist: training art in its usual order. A prototype only ADDS to
        the cutoff where it would belong (TOP or WIDE), without removing any training art."""
        trained = ok.copy()
        trained[self.trained:] = False
        base = [int(k) for k in np.argsort(-np.where(trained, row, -9.0))[:WIDE] if trained[k]]
        if not ok[self.trained:].any():
            return base, min(TOP, len(base))
        overall = [int(k) for k in np.argsort(-np.where(ok, row, -9.0))[:WIDE] if ok[k]]
        new_top = [k for k in overall[:TOP] if k >= self.trained]
        new_wide = [k for k in overall[TOP:] if k >= self.trained]
        return base[:TOP] + new_top + base[TOP:] + new_wide, min(TOP, len(base)) + len(new_top)

    def best(self, grid: np.ndarray, f: Footprint) -> list[tuple[float, int]]:
        """(NCC, art) for evaluated candidates, highest to lowest, with a top→wide cascade."""
        self._for(grid)
        if f not in self._scored:
            key = self._scored_key(grid, f)
            cached = self._scored_cache.get(key)
            if cached is not None:
                self._scored[f] = cached
                return cached
            ranked = self.shortlists(grid, [f])[0]
            scored = []
            if ranked and self._margin[f] >= SKIP_MARGIN:
                region = self.matcher.region(grid, f)
                first = self._first[f]
                scored = sorted(((self.matcher.ncc(region, k), k) for k in ranked[:first]), reverse=True)
                if (scored[0][0] < OPEN_BELOW and len(ranked) > first and f.width * f.height >= CASCADE_MIN_CELLS
                        and self._margin[f] >= CASCADE_MARGIN):
                    scored = sorted(scored + [(self.matcher.ncc(region, k), k) for k in ranked[first:]], reverse=True)
                if self.ensemble is not None:
                    scored = self._ensemble_lists(grid, f, ranked, region, scored)
                scored = self._dimmed_scores(grid, f, scored)
            self._scored[f] = scored
            self._scored_cache.put(key, scored)
        return self._scored[f]

    def confirm_covered(self, grid: np.ndarray, f: Footprint, floor: float, lead: float) -> bool:
        """Segmentation hypothesis rejected by the CNN (hypotheses.COVERED_LEAD). NCC for all shortlisted art
        without the SKIP_MARGIN gate. Confirm if the best exceeds `floor` with a `lead` over the best art of a different
        name. Only then does the shortlist apply to the rectangle (identification reads the same list)."""
        self._for(grid)
        ranked = self.shortlists(grid, [f])[0]
        if not ranked:
            return False
        region = self.matcher.region(grid, f)
        scored = sorted(((self.matcher.ncc(region, k), k) for k in ranked), reverse=True)
        names = set(self.head.names[scored[0][1]])
        rival = max((v for v, k in scored[1:] if not names & set(self.head.names[k])), default=-1.0)
        if scored[0][0] < floor or scored[0][0] - rival < lead:
            return False
        self._scored[f] = scored  # Only in this grid. The cache across captures is keyed by pixels and does not know the hypothesis.
        return True

    def _dimmed_scores(self, grid: np.ndarray, f: Footprint, scored: list[tuple[float, int]]) -> list[tuple[float, int]]:
        """Piece dimmed by the search filter (dimmed.py) that fails unique NCC. Evaluate the same candidates
        in the brightened region and keep each artwork's best score (in a development sample, Temporalis 0.65 and
        Hyrri's Ire 0.66 on dark art). Only for otherwise rejected pieces, so no cost for other pieces."""
        if not scored or scored[0][0] >= _UNIQUE_MIN:
            return scored
        crop = self._crop(grid, f)
        ref, extra, keep = crop, None, None
        if not is_dimmed(crop):
            # Tooltip over the piece (measurement sample: Atziri's Disdain with the ALT/SHIFT box covering 35% of it). Bright pixels in the
            # box hide that the piece is dark. Measure only outside the text and tooltip mask, then use
            # only grayscale NCC, excluding the covered portion.
            ref = self._uncovered(grid, f, crop)
            if ref is None or not is_dark(ref):
                return scored
            extra, keep = self._tooltip, ~self._crop(self._tooltip, f)
        pad = self.matcher.cal.pad
        rows, cols = getattr(self, "shape", (ROWS, COLS))
        cw, ch = grid.shape[1] / cols, grid.shape[0] / rows
        y0, y1 = max(0, round(f.row * ch) - pad), min(grid.shape[0], round((f.row + f.height) * ch) + pad)
        x0, x1 = max(0, round(f.col * cw) - pad), min(grid.shape[1], round((f.col + f.width) * cw) + pad)
        bright = grid.copy()
        bright[y0:y1, x0:x1] = brighten(grid[y0:y1, x0:x1], ref)
        if extra is None:
            region = self.matcher.region(bright, f)
            best = {k: v for v, k in scored}
            for _, k in scored:
                best[k] = max(best[k], self.matcher.ncc(region, k))
            scored = sorted(((v, k) for k, v in best.items()), reverse=True)
        if scored[0][0] < _UNIQUE_MIN and (is_grey(self._crop(bright, f)) if keep is None else grey_art(crop, keep)):
            scored = self._grey_scores(bright, f, scored, extra)
        return scored

    def _uncovered(self, grid: np.ndarray, f: Footprint, crop: np.ndarray) -> np.ndarray | None:
        """Crop with the part covered by text or tooltip replaced with the median of the remainder. None if coverage
        is outside TOOLTIP_COVER (same range as the tooltip rule: no coverage or too much coverage)."""
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        covered = self._crop(self._tooltip, f)
        if not TOOLTIP_COVER[0] <= float(covered.mean()) <= TOOLTIP_COVER[1]:
            return None
        ref = crop.copy()
        ref[covered] = np.median(crop[~covered], axis=0)
        return ref

    def _grey_scores(self, bright: np.ndarray, f: Footprint, scored: list[tuple[float, int]],
                     extra: np.ndarray | None = None) -> list[tuple[float, int]]:
        """Dark, colorless piece (dimmed.is_grey) still rejected. The game draws grayscale art, so color NCC
        against the color icon falls (measurement sample: The Adorned 0.37 and Ryslatha's Coil 0.61), and the CNN trained in color
        drops the art from the shortlist (The Adorned ranks 8th of 100). Grayscale icon NCC separates on its own without the
        CNN. Get the closest GREY_TOP artworks of the right size in coarse screening (GreyMatcher.shortlist). Accept only
        the best if it passes GREY_MIN with GREY_LEAD over the best art of a DIFFERENT name (the second art for
        the same unique is not a rival: Atziri's Disdain has two). `extra`: tooltip mask to exclude from the calculation."""
        if self._grey is None:
            self._grey = GreyMatcher(self.matcher)
        region = self._grey.region(bright, f, extra)
        grey = sorted(((self._grey.ncc(region, k), k)
                       for k in self._grey.shortlist(region, np.flatnonzero(self._same_size(f)), GREY_TOP)), reverse=True)
        if not grey or grey[0][0] < GREY_MIN:
            return scored
        names = set(self.head.names[grey[0][1]])
        rival = max((v for v, k in grey[1:] if not names & set(self.head.names[k])), default=-1.0)
        if grey[0][0] - rival < GREY_LEAD:
            return scored
        best = {k: v for v, k in scored}
        best[grey[0][1]] = max(best.get(grey[0][1], -1.0), grey[0][0])
        return sorted(((v, k) for k, v in best.items()), reverse=True)

    def _scored_key(self, grid: np.ndarray, f: Footprint) -> bytes:
        """Pixels the NCC shortlist depends on: the crop with NCC padding (sockets and
        neighboring edges) and, with the ensemble, the tooltip mask over that same area."""
        pad = self.matcher.cal.pad
        tip = None
        if self.ensemble is not None:
            tip = padded_crop(self.occlusion_mask(grid), f, pad, self.shape)
        return pixel_key(padded_crop(grid, f, pad, self.shape), tip, f.width, f.height)

    def occlusion_mask(self, grid: np.ndarray) -> np.ndarray:
        """0/1 mask of text and tooltips, reused within the same grid."""
        self._for(grid)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        if self._tooltip_u8 is None:
            self._tooltip_u8 = self._tooltip.astype(np.uint8)
        return self._tooltip_u8

    def tooltip_boxes(self, grid: np.ndarray) -> np.ndarray:
        """Confirmed shortcut panels. Text detection can include aligned Roman numerals."""
        self._for(grid)
        if self._tooltip_boxes is None:
            self._tooltip_boxes = tooltip_mask(grid)
        return self._tooltip_boxes

    def _occlusion(self, grid: np.ndarray) -> np.ndarray:
        """Overlays on items excluded from NCC: tooltip boxes and text lines."""
        return self.tooltip_boxes(grid) | text_mask(grid)

    def _ensemble_lists(self, grid, f, ranked, region, scored):
        """Rules that use the ensemble shortlist (tooltip, sockets, and cascade)."""
        size = (f.width, f.height)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        if self._tooltip.any():
            cw, ch = grid.shape[1] / self.shape[1], grid.shape[0] / self.shape[0]
            cover = float(self._tooltip[round(f.row * ch):round((f.row + f.height) * ch),
                                        round(f.col * cw):round((f.col + f.width) * cw)].mean())
            raw = self._margin[f] >= TOOLTIP_MARGIN
            if TOOLTIP_COVER[0] <= cover <= TOOLTIP_COVER[1] and (raw or self.margin(f) >= TOOLTIP_MARGIN):
                masked = self.matcher.region(grid, f, self._tooltip)
                cands = list(dict.fromkeys(ranked + self.ensemble.recall_candidates(self._ens(f), size)))
                out = sorted(((self.matcher.ncc(masked, k), k) for k in cands), reverse=True)
                if raw or out[0][0] >= ENSEMBLE_CASCADE_MIN:  # Opened only by the filled view. Require high NCC.
                    return out
        seen = {k for _, k in scored}
        if region.blocked.mean() > RECALL_BLOCKED:
            if ENSEMBLE_GATED and (scored[0][0] >= OPEN_BELOW or self._margin[f] < CASCADE_MARGIN):
                return scored  # Already confirmed or ruled out by ArcFace. Do not expand the list.
            # Sockets or runes hide part of the art. The ensemble shortlist is more accurate here.
            extra = [k for k in self.ensemble.recall_candidates(self._ens(f), size) if k not in seen]
            return sorted(scored + [(self.matcher.ncc(region, k), k) for k in extra], reverse=True)
        if scored[0][0] < OPEN_BELOW and (not ENSEMBLE_GATED or self._margin[f] >= ENSEMBLE_CASCADE_MARGIN):
            extra = [k for k in self.ensemble.recall_candidates(self._ens(f), size, ENSEMBLE_CASCADE) if k not in seen]
            found = [(v, k) for v, k in ((self.matcher.ncc(region, k), k) for k in extra) if v >= ENSEMBLE_CASCADE_MIN]
            return sorted(scored + found, reverse=True)
        return scored

    def fused(self, grid: np.ndarray, f: Footprint) -> float | None:
        """Fused ensemble score (second evidence). None without an ensemble."""
        if self.ensemble is None:
            return None
        self.shortlists(grid, [f])
        crop = self._crop(grid, f)
        filled = self._filled.get(f)
        key = pixel_key(crop, None if filled is None else filled[0], f.width, f.height)
        value = self._fused_cache.get(key)
        if value is None:
            value = self.ensemble.fused(self._ens(f), crop, (f.width, f.height))
            if filled is not None:  # Text overlay: use whichever of the two views is better.
                sims = self.ensemble.similarities(filled[1][None])[0]
                value = max(value, self.ensemble.fused(sims, filled[0], (f.width, f.height)))
            if value <= FUSED_MIN and is_dimmed(crop):
                # Unique dimmed by the search filter (dimmed.py). The second evidence did not recognize the dark artwork
                # (measurement sample: Temporalis 2x3, The Everlasting Gaze). Compute the brightened view (one CNN
                # call) only when the dark one would be rejected.
                bright = brighten(crop)
                sims = self.ensemble.similarities(self.embedder.embed([bright])[0][None])[0]
                value = max(value, self.ensemble.fused(sims, bright, (f.width, f.height)))
            self._fused_cache.put(key, value)
        return value

    def _ens(self, f: Footprint) -> np.ndarray:
        """Ensemble similarities for the rectangle, calculated on first request."""
        value = self._ensemble[f]
        if value.shape[-1] != len(self.ensemble.meta):
            value = self._ensemble[f] = self.ensemble.similarities(value[None])[0]
        return value

    def scores(self, grid: np.ndarray, footprints: list[Footprint], also: list[Footprint] = ()) -> list[float]:
        """NCC of the best unique artwork for each rectangle. `also`: rectangles that will be requested later,
        included in the same CNN call."""
        self.shortlists(grid, list(footprints) + list(also))
        return [(self.best(grid, f) or [(-1.0, -1)])[0][0] for f in footprints]
