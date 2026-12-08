"""Boundary classifier for the 12x5 grid: cheap pixel cues and logistic regression.

For each of the 103 boundaries between adjacent cells, ~30 cues (color, gradients, center
line, continuity of art) give the probability that the cells belong to the same item. A separate regression
gives each cell's occupancy. The global solver is in segmenter.py.
Training: python -m truediv.segmenter train
"""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .grid_shapes import COLS, EDGES, ROWS, Edge, Footprint, grid_edges
from .image_file import read_image

BAND = 5  # Pixels on each side of the boundary.
MARGIN = 6  # Pixels skipped at boundary ends (cell corners).
MODEL_PATH = Path(__file__).with_name("divider_model.json")
ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "tools/unique_experiment/fixtures/native_labels.json"
IMAGES = ROOT / "data/experiment/native"
# NCC of the best unique for each candidate rectangle (also receives the current pieces).
ArtScores = Callable[[list[Footprint], list[Footprint]], list[float]]


# ---------------------------------------------------------------- cues

def _strip(img: np.ndarray, edge: Edge, cw: float, ch: float) -> np.ndarray:
    """Strip around the boundary, rotated to make it vertical."""
    kind, r, c = edge
    if kind == "v":
        x = round((c + 1) * cw)
        return img[round(r * ch) + MARGIN:round((r + 1) * ch) - MARGIN, x - BAND - 1:x + BAND + 1]
    y = round((r + 1) * ch)
    return np.swapaxes(img[y - BAND - 1:y + BAND + 1, round(c * cw) + MARGIN:round((c + 1) * cw) - MARGIN], 0, 1)


def _cell(img, r, c, cw, ch, inset=0):
    return img[round(r * ch) + inset:round((r + 1) * ch) - inset, round(c * cw) + inset:round((c + 1) * cw) - inset]


class _ColorSums:
    """Cumulative sums (integral images) of the entire grid's color maps. The 7
    statistics for any rectangle take O(1), without recomputing them pixel by pixel."""

    def __init__(self, bgr: np.ndarray) -> None:
        # All in uint8: b > r + 8 ⇔ saturated subtraction (b − r) > 8, because subtraction
        # returns 0 when b < r. Same result as int16 comparisons, without converting the grid.
        b, g, r = cv2.split(bgr)
        v = cv2.max(cv2.max(b, g), r)
        s = (v.astype(np.float32) - cv2.min(cv2.min(b, g), r)) / np.maximum(v, 1)
        v_sum, v_sq = cv2.integral2(v, sdepth=cv2.CV_64F, sqdepth=cv2.CV_64F)
        flags = [(cv2.subtract(b, r) > 8) & (cv2.subtract(b, g) > 4),
                 (cv2.subtract(r, b) > 8) & (cv2.subtract(r, g) > 4),
                 (cv2.subtract(g, r) > 8) & (cv2.subtract(g, b) > 4), s < 0.3]
        self.sums = [v_sum, v_sq, cv2.integral(s, sdepth=cv2.CV_64F)] +             [cv2.integral(f.view(np.uint8)) for f in flags]  # Integer counts: exact and fast.

    def stats(self, y0: int, y1: int, x0: int, x1: int) -> list[float]:
        n = (y1 - y0) * (x1 - x0)
        mean = [float(t[y1, x1] - t[y0, x1] - t[y1, x0] + t[y0, x0]) / n for t in self.sums]
        std = np.sqrt(max(mean[1] - mean[0] ** 2, 0.0))
        return [mean[0] / 255, std / 255, mean[2], mean[3], mean[4], mean[5], mean[6]]

    def strip(self, edge: Edge, cw: float, ch: float, j0: int, j1: int) -> list[float]:
        """Statistics for columns j0:j1 in the _strip strip (perpendicular to the boundary)."""
        kind, r, c = edge
        if kind == "v":
            x = round((c + 1) * cw) - BAND - 1
            return self.stats(round(r * ch) + MARGIN, round((r + 1) * ch) - MARGIN, x + j0, x + j1)
        y = round((r + 1) * ch) - BAND - 1
        return self.stats(y + j0, y + j1, round(c * cw) + MARGIN, round((c + 1) * cw) - MARGIN)


def _cell_features(img, gray, cw, ch, sums: _ColorSums, shape=(ROWS, COLS)) -> dict:
    """Cues for the 60 cells (occupancy and background). Corner medians are computed in a batch."""
    rows, cols = shape
    keys = [(r, c) for r in range(rows) for c in range(cols)]
    a, b = 3, 10
    corners = []
    for r, c in keys:
        full = _cell(img, r, c, cw, ch, 2)
        corners.append(np.concatenate([full[a:b, a:b].reshape(-1, 3), full[-b:-a, -b:-a].reshape(-1, 3),
                                       full[a:b, -b:-a].reshape(-1, 3), full[-b:-a, a:b].reshape(-1, 3)]))
    medians = np.median(np.stack(corners), axis=1)
    out = {}
    for (r, c), corner in zip(keys, medians):
        core = _cell(gray, r, c, cw, ch, 8).astype(np.float32)
        edge = cv2.Canny(_cell(gray, r, c, cw, ch, 4), 40, 120).mean() / 255
        colors = sums.stats(round(r * ch) + 2, round((r + 1) * ch) - 2, round(c * cw) + 2, round((c + 1) * cw) - 2)
        out[(r, c)] = colors + [core.std() / 64, (corner.max() - corner.min()) / 64, corner.max() / 64, edge]
    return out


def _edge_features(gray, cw, ch, cellf, sums: _ColorSums, edges=EDGES) -> dict:
    """Cues for the 103 boundaries, with same-shaped strips processed together
    (vectorized version with the same values as checking one boundary at a time)."""
    strips = [_strip(gray, e, cw, ch) for e in edges]
    out = [None] * len(edges)
    groups: dict = {}
    for i, strip in enumerate(strips):
        groups.setdefault(strip.shape, []).append(i)
    for shape, idx in groups.items():
        g = np.stack([strips[i] for i in idx]).astype(np.float32)  # (N, length, width)
        width = shape[1]
        mid = width // 2
        gx = np.abs(np.diff(g, axis=2))
        grad_c = gx[:, :, mid - 2:mid + 1].mean(axis=(1, 2)) / 64
        left, right = gx[:, :, :mid - 3], gx[:, :, mid + 2:]
        grad_s = (left.sum(axis=(1, 2)) + right.sum(axis=(1, 2))) / (left[0].size + right[0].size) / 64
        along = np.abs(np.diff(g[:, :, mid - 1:mid + 1], axis=1)).mean(axis=(1, 2)) / 64
        gl, gr = g[:, :, 1:mid - 2], g[:, :, mid + 2:-1]
        w = min(gl.shape[2], gr.shape[2])
        a = gl[:, :, -w:][:, :, ::-1].reshape(len(idx), -1)  # Mirrored left side vs. right side.
        b = gr[:, :, :w].reshape(len(idx), -1)
        a = a - a.mean(axis=1, keepdims=True)
        b = b - b.mean(axis=1, keepdims=True)
        aa, bb, ab = (a * a).sum(1), (b * b).sum(1), (a * b).sum(1)
        ok = (aa > a.shape[1]) & (bb > a.shape[1])  # std > 1 on both sides.
        mirror = np.where(ok, ab / np.sqrt(np.where(ok, aa * bb, 1.0)), 0.0)
        prof = g.mean(axis=1)
        dip = (prof[:, mid - 1:mid + 1].mean(axis=1) - (prof[:, mid - 3] + prof[:, mid + 2]) / 2) / 64
        centre = g[:, :, mid - 1:mid + 1].mean(axis=2)
        sides = (g[:, :, mid - 3] + g[:, :, mid + 2]) / 2
        darker, lighter = (centre < sides - 3).mean(axis=1), (centre > sides + 3).mean(axis=1)
        for j, i in enumerate(idx):
            kind, r, c = e = edges[i]
            hc = sums.strip(e, cw, ch, mid - 1, mid + 1)
            hl, hr = sums.strip(e, cw, ch, 1, mid - 2), sums.strip(e, cw, ch, mid + 2, width - 1)
            ca, cb = cellf[(r, c)], cellf[(r, c + 1) if kind == "v" else (r + 1, c)]
            pair = [min(ca[8], cb[8]), max(ca[8], cb[8]), min(ca[9], cb[9]), abs(ca[3] - cb[3]),
                    abs(ca[4] - cb[4]), min(ca[10], cb[10])]
            out[i] = hc + np.abs(np.array(hl) - np.array(hr)).tolist() + [
                float(grad_c[j]), float(grad_s[j]), float(grad_c[j] - grad_s[j]), float(along[j]), float(mirror[j]),
                float(dip[j]), float(darker[j]), float(lighter[j]), float(kind == "h")] + pair
    return dict(zip(edges, out))


def features(grid: np.ndarray, shape: tuple[int, int] = (ROWS, COLS)):
    """Cues for each cell (occupancy) and each boundary."""
    gray = cv2.cvtColor(grid, cv2.COLOR_BGR2GRAY)
    rows, cols = shape
    cw, ch = grid.shape[1] / cols, grid.shape[0] / rows
    sums = _ColorSums(grid)
    cellf = _cell_features(grid, gray, cw, ch, sums, shape)
    edges = EDGES if shape == (ROWS, COLS) else grid_edges(rows, cols)
    return cellf, _edge_features(gray, cw, ch, cellf, sums, edges)


# ---------------------------------------------------------------- logistic regression

@dataclass
class Logistic:
    mu: np.ndarray
    sd: np.ndarray
    beta: np.ndarray

    @classmethod
    def fit(cls, X: np.ndarray, y: np.ndarray, l2: float) -> "Logistic":
        mu, sd = X.mean(0), X.std(0) + 1e-6
        Z = np.hstack([(X - mu) / sd, np.ones((len(X), 1))])
        beta = np.zeros(Z.shape[1])
        reg = np.eye(Z.shape[1]) * l2
        reg[-1, -1] = 0  # Leave the intercept unpenalized.
        for _ in range(50):  # Newton (IRLS)
            p = 1 / (1 + np.exp(-Z @ beta))
            step = np.linalg.solve(Z.T @ (Z * (p * (1 - p) + 1e-9)[:, None]) + reg, Z.T @ (p - y) + reg @ beta)
            beta -= step
            if np.abs(step).max() < 1e-6:
                break
        return cls(mu, sd, beta)

    def logit(self, X: np.ndarray) -> np.ndarray:
        return np.hstack([(X - self.mu) / self.sd, np.ones((len(X), 1))]) @ self.beta

    def to_json(self) -> dict:
        return {"mu": self.mu.tolist(), "sd": self.sd.tolist(), "beta": self.beta.tolist()}

    @classmethod
    def from_json(cls, d: dict) -> "Logistic":
        return cls(np.array(d["mu"]), np.array(d["sd"]), np.array(d["beta"]))


@dataclass
class DividerModel:
    edges: Logistic
    cells: Logistic

    def save(self, path: Path = MODEL_PATH) -> None:
        path.write_text(json.dumps({"edges": self.edges.to_json(), "cells": self.cells.to_json()}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = MODEL_PATH) -> "DividerModel":
        d = json.loads(path.read_text(encoding="utf-8"))
        return cls(Logistic.from_json(d["edges"]), Logistic.from_json(d["cells"]))

    def predict(self, grid: np.ndarray, shape: tuple[int, int] = (ROWS, COLS)) -> tuple[np.ndarray, dict[Edge, float]]:
        cellf, ef = features(grid, shape)
        keys = list(cellf)
        busy = np.zeros(shape, bool)
        for rc, v in zip(keys, self.cells.logit(np.array([cellf[k] for k in keys]))):
            busy[rc] = v > 0
        return busy, dict(zip(ef, self.edges.logit(np.array(list(ef.values()))))) if ef else {}

    def segment(self, grid: np.ndarray, art: "ArtScores | None" = None, art_min: float = 0.0) -> list[Footprint]:
        """Grid segmentation. With `art` (NCC of the best unique in each candidate rectangle,
        batched, also receiving the current pieces), rechecks merges of pieces that could
        be one item split by the solver."""
        from .segmenter import ART_BONUS, merge_candidates, solve  # The solver uses this model.

        busy, logits = self.predict(grid)
        found = solve(busy, logits)
        if art is None:
            return found
        cands = merge_candidates(logits, found)
        if not cands:
            return found
        bonus = {f: ART_BONUS for f, v in zip(cands, art(cands, found)) if v >= art_min}
        return solve(busy, logits, bonus) if bonus else found


# ---------------------------------------------------------------- training

def owner_grid(items) -> np.ndarray:
    g = -np.ones((ROWS, COLS), int)
    for i, (r, c, w, h) in enumerate(items):
        g[r:r + h, c:c + w] = i
    return g


def edge_label(owner: np.ndarray, edge: Edge) -> int | None:
    kind, r, c = edge
    a, b = owner[r, c], (owner[r, c + 1] if kind == "v" else owner[r + 1, c])
    return None if a < 0 or b < 0 else int(a == b)


def load_dataset(labels: Path = LABELS, images: Path = IMAGES) -> dict:
    data = {}
    for key, v in json.loads(labels.read_text(encoding="utf-8")).items():
        if key.startswith("_"):
            continue
        grid = read_image(images / f"{key}.png")
        if grid is None:
            raise FileNotFoundError(images / f"{key}.png")
        data[key] = (features(grid), owner_grid(v["items"]), [Footprint(c, r, w, h) for r, c, w, h in v["items"]])
    return data


def train(data: dict, keys: list[str]) -> DividerModel:
    Xe, ye, Xc, yc = [], [], [], []
    for k in keys:
        (cellf, ef), owner, _ = data[k]
        for e, f in ef.items():
            lab = edge_label(owner, e)
            if lab is not None:
                Xe.append(f)
                ye.append(lab)
        for rc, f in cellf.items():
            Xc.append(f)
            yc.append(float(owner[rc] >= 0))
    return DividerModel(Logistic.fit(np.array(Xe), np.array(ye, float), 3.0),
                        Logistic.fit(np.array(Xc), np.array(yc), 1.0))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["train"])
    parser.parse_args()
    data = load_dataset()
    model = train(data, list(data))
    model.save()
    print(f"Modelo de divisas salvo em {MODEL_PATH} ({len(data)} inventários).")
    return 0
