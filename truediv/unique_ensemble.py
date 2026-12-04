"""Ensemble of 3 ArcFace heads using the same MobileNetV2 features.

Two rules, without extra CNN work (only matrix multiplications per item):
- Second evidence: a unique confirmed by the app is kept only if `fused` > FUSED_MIN.
  fused = ensemble margin (best unique − best common, of the same size). When
  |margin| < BAND, add LAM × (best NCC among the 3 uniques − among the 3 common items), using NCC
  with icon sized exactly to the crop, half resolution, an alpha mask, and ±1 px shifts.
  Held-back web half: false matches 7 → 2, 1 missed unique. Native: 76/77, 0 false matches.
- Expanded shortlist (recall): with sockets masked, the top TOP_RECALL unique artworks from
  the ensemble become candidates for the app's NCC (+4 uniques on the held-back half,
  0 new false matches).

Exported to data/models/ with `python -m truediv.unique_ml export-ensemble`.
"""

import json
import shutil
from pathlib import Path

import cv2
import numpy as np

from .image_file import read_image

HEADS_FILE, CLASSES_FILE = "unique_ensemble.npz", "unique_ensemble_classes.json"
FUSED_MIN = -0.393
BAND, LAM, TOP_NCC = 0.3, 4.0, 3
TOP_RECALL = 15
_SCALE, _PAD = 0.5, 2


def export(heads: Path, classes: Path, cache: Path, out_dir: Path) -> Path:
    """Copies the heads from B and writes the classes with icon paths relative to the cache folder."""
    rows = json.loads(classes.read_text(encoding="utf-8"))
    for row in rows:
        row["path"] = Path(row["path"]).resolve().relative_to(cache.resolve()).as_posix()
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(heads, out_dir / HEADS_FILE)
    (out_dir / CLASSES_FILE).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return out_dir / HEADS_FILE


class Ensemble:
    def __init__(self, models: Path, cache: Path, app_names: list[list[str]]) -> None:
        d = np.load(models / HEADS_FILE)
        count = len({k.split("_")[-1] for k in d.files})
        self.heads = [tuple(d[f"{k}_{i}"] for k in ("w1", "b1", "w2", "b2", "prox")) for i in range(count)]
        self.meta = json.loads((models / CLASSES_FILE).read_text(encoding="utf-8"))
        self.sizes = np.array([(m["w"], m["h"]) for m in self.meta])
        self.unique = np.array([m["kind"] == "unique" for m in self.meta])
        self.paths = [cache / m["path"] for m in self.meta]
        # Ensemble art → app head art (by name), for the app's NCC.
        by_name = {n: k for k, names in enumerate(app_names) for n in names}
        self.to_app = [by_name.get(m["name"]) for m in self.meta]
        self.trained = len(self.meta)  # The following entries are prototypes (extend).
        self._icons: dict = {}

    def project(self, features: np.ndarray) -> list[np.ndarray]:
        """MobileNetV2 features → each head's space (normalized)."""
        f = features.astype(np.float32)
        f = f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-8) * 10
        out = []
        for w1, b1, w2, b2, _ in self.heads:
            z = np.maximum(f @ w1 + b1, 0) @ w2 + b2
            out.append(z / (np.linalg.norm(z, axis=1, keepdims=True) + 1e-8))
        return out

    def similarities(self, features: np.ndarray) -> np.ndarray:
        return sum(z @ head[4].T for z, head in zip(self.project(features), self.heads)) / len(self.heads)

    def extend(self, proxies: list[np.ndarray], names: list[str], sizes: np.ndarray, paths: list[Path],
               app_indices: list[int]) -> None:
        """Adds unique artworks without a training class (prototypes from `unique_prototypes`).
        One prototype per head, linked to the app artwork by index."""
        self.heads = [(*head[:4], np.vstack([head[4], extra]).astype(np.float32))
                      for head, extra in zip(self.heads, proxies)]
        self.meta = self.meta + [{"name": n, "kind": "unique", "w": int(w), "h": int(h)} for n, (w, h) in zip(names, sizes)]
        self.sizes = np.vstack([self.sizes, sizes])
        self.unique = np.concatenate([self.unique, np.ones(len(names), bool)])
        self.paths = self.paths + list(paths)
        self.to_app = self.to_app + list(app_indices)

    def recall_candidates(self, sims: np.ndarray, size: tuple[int, int], top: int = TOP_RECALL) -> list[int]:
        """APP head indices for the ensemble's top `top` unique artworks."""
        ok = self.unique & (self.sizes == size).all(axis=1)
        order = self._first(sims, ok, top)
        return [self.to_app[k] for k in order if self.to_app[k] is not None]

    def _first(self, sims: np.ndarray, ok: np.ndarray, top: int) -> list[int]:
        """The top `top` training artworks in their usual order, plus prototypes that would
        rank among the first `top`. A prototype only adds to the list and never removes from it."""
        trained = ok.copy()
        trained[self.trained:] = False
        order = [int(k) for k in np.argsort(-np.where(trained, sims, -9.0))[:top] if trained[k]]
        if ok[self.trained:].any():
            order += [int(k) for k in np.argsort(-np.where(ok, sims, -9.0))[:top] if ok[k] and k >= self.trained]
        return order

    def fused(self, sims: np.ndarray, crop: np.ndarray, size: tuple[int, int]) -> float:
        same = (self.sizes == size).all(axis=1)
        u, o = np.where(same & self.unique, sims, -9.0), np.where(same & ~self.unique, sims, -9.0)
        if u.max() <= -9:
            return -1.0
        margin = float(u.max() - o.max())
        if abs(margin) >= BAND:
            return float(np.sign(margin)) * (1 + abs(margin))
        small = cv2.resize(crop, None, fx=_SCALE, fy=_SCALE, interpolation=cv2.INTER_AREA)
        trained_u = u.copy()
        trained_u[self.trained:] = -9.0
        cands = [int(k) for k in np.argsort(-trained_u)[:TOP_NCC]]  # Training artworks only, as usual.
        if (u[self.trained:] > -9.0).any():  # Prototypes in the top TOP_NCC only add to the list.
            cands += [int(k) for k in np.argsort(-u)[:TOP_NCC] if k >= self.trained and u[k] > -9.0]
        tu = max(self._ncc(small, k) for k in cands)
        to = max(self._ncc(small, int(k)) for k in np.argsort(-o)[:TOP_NCC]) if o.max() > -9 else -1.0
        return margin + LAM * (tu - to)

    def _ncc(self, small: np.ndarray, k: int) -> float:
        h, w = small.shape[:2]
        key = (k, w, h)
        if key not in self._icons:
            a = read_image(self.paths[k], cv2.IMREAD_UNCHANGED)
            ok = a is not None and a.ndim == 3 and a.shape[2] == 4
            r = cv2.resize(a, (w, h), interpolation=cv2.INTER_AREA) if ok else None
            self._icons[key] = (r[:, :, :3], ((r[:, :, 3] > 128) * 255).astype(np.uint8)) if ok else None
        found = self._icons[key]
        if found is None or not found[1].any():
            return -1.0
        pad = max(1, round(_PAD * _SCALE))
        res = cv2.matchTemplate(cv2.copyMakeBorder(small, pad, pad, pad, pad, cv2.BORDER_REPLICATE),
                                found[0], cv2.TM_CCOEFF_NORMED, mask=found[1])
        res[~np.isfinite(res)] = -1
        return float(res.max())
