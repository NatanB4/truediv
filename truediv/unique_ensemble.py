"""Ensemble de 3 cabeças ArcFace sobre as mesmas características do MobileNetV2.

Duas regras, sem CNN extra (só multiplicações de matriz por item):
- segunda evidência: um único confirmado pelo app só fica se `fused` > FUSED_MIN.
  fused = margem do ensemble (melhor único − melhor comum, do mesmo tamanho); com
  |margem| < BAND, soma LAM × (melhor NCC entre os 3 únicos − entre os 3 comuns), no NCC
  (ícone no tamanho exato do recorte, meia resolução, máscara alfa, ±1 px).
  Metade guardada da web: falsos 7 → 2, 1 único perdido; nativo 76/77, 0 falsos.
- lista ampliada (recall): com sockets mascarados, as TOP_RECALL primeiras artes de
  único do ensemble entram como candidatas do NCC do app (+4 únicos na metade guardada,
  0 falsos novos).

Exportado para data/models/ com `python -m truediv.unique_ml export-ensemble`.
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
    """Copia as cabeças do B e grava as classes com o ícone relativo à pasta de cache."""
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
        # arte do ensemble → arte da cabeça do app (pelo nome), para o NCC do app
        by_name = {n: k for k, names in enumerate(app_names) for n in names}
        self.to_app = [by_name.get(m["name"]) for m in self.meta]
        self.trained = len(self.meta)  # as seguintes são protótipos (extend)
        self._icons: dict = {}

    def project(self, features: np.ndarray) -> list[np.ndarray]:
        """Características do MobileNetV2 → espaço de cada cabeça (normalizado)."""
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
        """Acrescenta artes de único sem classe no treino (protótipos de `unique_prototypes`):
        um protótipo por cabeça, ligado à arte do app pelo índice."""
        self.heads = [(*head[:4], np.vstack([head[4], extra]).astype(np.float32))
                      for head, extra in zip(self.heads, proxies)]
        self.meta = self.meta + [{"name": n, "kind": "unique", "w": int(w), "h": int(h)} for n, (w, h) in zip(names, sizes)]
        self.sizes = np.vstack([self.sizes, sizes])
        self.unique = np.concatenate([self.unique, np.ones(len(names), bool)])
        self.paths = self.paths + list(paths)
        self.to_app = self.to_app + list(app_indices)

    def recall_candidates(self, sims: np.ndarray, size: tuple[int, int], top: int = TOP_RECALL) -> list[int]:
        """Índices da cabeça do APP das `top` primeiras artes de único do ensemble."""
        ok = self.unique & (self.sizes == size).all(axis=1)
        order = self._first(sims, ok, top)
        return [self.to_app[k] for k in order if self.to_app[k] is not None]

    def _first(self, sims: np.ndarray, ok: np.ndarray, top: int) -> list[int]:
        """As `top` primeiras artes do treino, na ordem de sempre, mais os protótipos que
        ficariam entre as `top` primeiras: um protótipo só acrescenta, nunca tira."""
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
        cands = [int(k) for k in np.argsort(-trained_u)[:TOP_NCC]]  # como sempre, só artes do treino
        if (u[self.trained:] > -9.0).any():  # protótipos entre os TOP_NCC primeiros: só acrescentam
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
