"""Corrects emotion liquid identification by color. The currency catalog reads by bottle shape, and liquids share
a bottle in-game (measurement sample: red Diluted Liquid Ire and pink Diluted Liquid Guilt read as yellow Liquid
Paranoia. The catalog's Diluted icon has a different bottle, NCC 0.27–0.39, and never wins by shape).

For an emotion liquid match X, compare the average color (Lab a*, b*) of saturated cell pixels
with each liquid icon from the same class (Ancient, Potent, or regular). Replace X only if its color is
very far away (>= FAR) and a liquid Y in the class is close (<= NEAR) with a lead over second place (>= GAP).
Liquid Verisium is not an emotion and is excluded. Thresholds come from liquid readings in a development sample.
Correct readings reach a distance of 23 (Potent: color separates Contempt and Ferocity poorly, so keep the
reading). Incorrect readings are at 34–47 and the correct liquid is at <= 3.
"""

from __future__ import annotations

import cv2
import numpy as np

from .image_file import read_image
from .money_reader import PAD, Art, MoneyHit, MoneyReader, cell_region
from .pixel_cache import pixel_key

EMOTIONS = ("Ire", "Guilt", "Greed", "Paranoia", "Envy", "Disgust", "Despair", "Fear", "Suffering", "Isolation",
            "Melancholy", "Ferocity", "Contempt")
FAR, NEAR, GAP = 25.0, 5.0, 2.0
SIZE = 48
_MISSING = object()


def _klass(name: str) -> str:
    return "ancient" if name.startswith("Ancient ") else "potent" if name.startswith("Potent ") else "base"


def is_emotion(name: str | None) -> bool:
    return bool(name) and "Liquid" in name and name.split()[-1] in EMOTIONS


def saturated_color(bgr: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    """Average color (Lab a*, b*) of the saturated, bright pixels in `mask`. None if there are too few pixels."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    m = mask & (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 70)
    if m.sum() < 15:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)[m][:, 1:].mean(axis=0)


class LiquidColor:
    def __init__(self, reader: MoneyReader) -> None:
        self.ref: dict[str, list[np.ndarray]] = {}
        self.art: dict[str, Art] = {}
        for a in reader.arts:
            if not a.money or not is_emotion(a.name):
                continue
            img = read_image(a.path, cv2.IMREAD_UNCHANGED)
            if img is None or img.ndim != 3 or img.shape[2] != 4:
                continue
            img = cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
            f = saturated_color(np.ascontiguousarray(img[:, :, :3]), img[:, :, 3] > 160)
            if f is not None:
                self.ref.setdefault(a.name, []).append(f)
                self.art.setdefault(a.name, a)
        self._mask = np.ones((SIZE, SIZE), bool)
        self._mask[:18, :20] = False  # Stack count.

    def confirm(self, region: np.ndarray, name: str) -> MoneyHit | None:
        """Reading that replaces the catalog match (`name`), or None. `region`: cell_region from the reference grid."""
        if name not in self.ref:
            return None
        cell = cv2.resize(region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD], (SIZE, SIZE),
                          interpolation=cv2.INTER_AREA)
        f = saturated_color(cell, self._mask)
        if f is None:
            return None
        dist = {n: min(float(np.linalg.norm(f - x)) for x in fs) for n, fs in self.ref.items()
                if _klass(n) == _klass(name)}
        if dist[name] < FAR:
            return None
        ranked = sorted(dist.items(), key=lambda kv: kv[1])
        best, d = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else float("inf")
        if best == name or d > NEAR or second - d < GAP:
            return None
        return MoneyHit(self.art[best], 1.0, 0.0)  # Decide by color because NCC by shape cannot tell the bottles apart.

    def confirm_many(self, grid: np.ndarray, items, cache=None) -> dict[tuple[int, int], MoneyHit]:
        out = {}
        for item in items:
            if not item.art_read or item.name not in self.ref:
                continue
            region = cell_region(grid, item.row, item.col)
            key = pixel_key(region, "líquido", item.name) if cache is not None else None
            hit = cache.get(key, _MISSING) if cache is not None else _MISSING
            if hit is _MISSING:
                hit = self.confirm(region, item.name)
                if cache is not None:
                    cache.put(key, hit)
            if hit is not None:
                out[(item.row, item.col)] = hit
        return out
