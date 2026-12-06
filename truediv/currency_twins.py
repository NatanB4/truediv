"""Tie-breaking between near-identical catalog icons (runes, essences, and liquids from the same family).

Overall correlation nearly ties for icons that differ only in the rune glyph or in the color of the
crystal or liquid. Compare each pair near the top score using only the pixels where the two icons
differ, at a higher resolution than the canonical one and with joint correlation across all three channels
(so color counts, unlike in the high-pass detail). Text corners (stack and tier) are excluded.
"""

from __future__ import annotations

import cv2
import numpy as np

SIZE = 64
_SHIFT = 3
_MIN_DIFF = 0.035  # Minimum difference (0–1, norm across 3 channels) for including a pixel in the comparison.
_DIFF_QUANTILE = 0.80  # Only the 20% of pixels that differ the most.
_MIN_PIXELS = 24  # Below this, the art is identical and there is no tie to break.
_MIN_LEAD = 0.04  # Required correlation advantage in the detail comparison to change the winner.


def _signal(bgr: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(bgr.astype(np.float32) / 255, (0, 0), 0.8)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 1e-9 else 0.0


class TwinResolver:
    def __init__(self, icons: list[np.ndarray | None], background_bgr: np.ndarray) -> None:
        self._templates: list[np.ndarray | None] = []
        self._alpha: list[np.ndarray | None] = []
        self._gray: list[np.ndarray | None] = []
        for rgba in icons:
            if rgba is None:
                self._templates.append(None)
                self._gray.append(None)
                self._alpha.append(None)
                continue
            rgba = cv2.resize(rgba, (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
            alpha = rgba[:, :, 3:4] / 255
            bgr = rgba[:, :, 2::-1] * alpha + background_bgr * (1 - alpha)  # PNG in RGBA.
            self._templates.append(_signal(bgr))
            self._gray.append(cv2.cvtColor(self._templates[-1], cv2.COLOR_BGR2GRAY))
            self._alpha.append(alpha[:, :, 0] > 0.3)
        y, x = np.indices((SIZE, SIZE))
        corners = ((y < SIZE * 0.36) & (x < SIZE * 0.60)) | ((y >= SIZE * 0.67) & (x >= SIZE * 0.66))
        self._valid = ~corners
        self._pairs: dict[tuple[int, int], np.ndarray | None] = {}

    def _diff_mask(self, a: int, b: int) -> np.ndarray | None:
        key = (min(a, b), max(a, b))
        if key not in self._pairs:
            ta, tb = self._templates[a], self._templates[b]
            mask = None
            if ta is not None and tb is not None:
                diff = np.linalg.norm(ta - tb, axis=2)
                region = self._valid & (self._alpha[a] | self._alpha[b])
                if region.any():
                    cut = max(_MIN_DIFF, float(np.quantile(diff[region], _DIFF_QUANTILE)))
                    picked = region & (diff >= cut)
                    mask = picked if picked.sum() >= _MIN_PIXELS else None
            self._pairs[key] = mask
        return self._pairs[key]

    def _aligned(self, cell_bgr: np.ndarray, anchor: int) -> np.ndarray | None:
        """Cell signal at the shift (±3 px at 64 px) that best aligns it with the anchor icon."""
        template = self._templates[anchor]
        if template is None:
            return None
        big = _signal(cv2.resize(cell_bgr, (SIZE + 2 * _SHIFT, SIZE + 2 * _SHIFT), interpolation=cv2.INTER_AREA))
        # Align cheaply in grayscale without a mask. Color comparison comes later.
        scores = cv2.matchTemplate(cv2.cvtColor(big, cv2.COLOR_BGR2GRAY), self._gray[anchor], cv2.TM_CCOEFF_NORMED)
        _, _, _, (dx, dy) = cv2.minMaxLoc(scores)
        return big[dy:dy + SIZE, dx:dx + SIZE]

    def resolve(self, cell_bgr: np.ndarray, ranked: list[int]) -> int:
        """Winner among candidates sorted by overall correlation (the first is the current winner)."""
        winner = ranked[0]
        patch = self._aligned(cell_bgr, winner)
        if patch is None:
            return winner
        for other in ranked[1:]:
            mask = self._diff_mask(winner, other)
            if mask is None:
                continue
            cell = patch[mask]
            if _ncc(cell, self._templates[other][mask]) - _ncc(cell, self._templates[winner][mask]) >= _MIN_LEAD:
                winner = other
        return winner

    def supports(self, cell_bgr: np.ndarray, original: int, candidate: int, minimum: float) -> bool:
        """Compare the pixels that distinguish a proposed replacement from the original."""
        mask = self._diff_mask(original, candidate)
        patch = self._aligned(cell_bgr, candidate)
        if mask is None or patch is None:
            return False
        pixels = patch[mask]
        opposing, support = (_ncc(pixels, self._templates[i][mask]) for i in (original, candidate))
        return support >= max(minimum, opposing + _MIN_LEAD)
