"""Classificador leve dos dígitos do stack (kNN sobre forma do dígito).

Só os dígitos usam aprendizado por exemplos; os itens continuam por comparação
direta com os ícones do catálogo (ver AGENTS.md). Os exemplos são dígitos reais
recortados de capturas rotuladas e ficam em ``data/digits/exemplars.npz``.

Gerar os exemplos a partir de rótulos verificados:
    python -m truediv.digits build data/labels/tune --images data/web/inv
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

PATCH_H, PATCH_W = 20, 16
DEFAULT_EXEMPLARS = Path(__file__).resolve().parent.parent / "data" / "digits" / "exemplars.npz"
_K = 3
_SPATIAL_BINS = 9 * (
    (np.arange(PATCH_H)[:, None] // 4) * (PATCH_W // 4) + np.arange(PATCH_W) // 4
)


def _patch(component: np.ndarray) -> np.ndarray | None:
    """Centraliza o recorte do dígito num quadro fixo, mantendo a proporção."""
    ys, xs = np.nonzero(component > 0)
    if len(ys) == 0:
        return None
    crop = component[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1].astype(np.float32)
    ch, cw = crop.shape
    scale = min((PATCH_H - 2) / ch, (PATCH_W - 2) / cw)
    nh, nw = max(1, round(ch * scale)), max(1, round(cw * scale))
    resized = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA)
    out = np.zeros((PATCH_H, PATCH_W), np.float32)
    y0, x0 = (PATCH_H - nh) // 2, (PATCH_W - nw) // 2
    out[y0 : y0 + nh, x0 : x0 + nw] = resized
    return out


def features(component: np.ndarray) -> np.ndarray | None:
    """Histograma de gradientes (4x4 px, 9 direções) + miniatura, normalizado."""
    patch = _patch(component)
    if patch is None:
        return None
    patch /= max(1e-6, float(patch.max()))
    gx = cv2.Sobel(patch, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(patch, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    bins = np.minimum(((np.arctan2(gy, gx) % np.pi) / np.pi * 9).astype(int), 8)
    h = np.bincount(
        (_SPATIAL_BINS + bins).ravel(), mag.ravel(), minlength=PATCH_H * PATCH_W // 16 * 9,
    ).astype(np.float32)
    h /= np.linalg.norm(h) + 1e-6
    thumb = cv2.resize(patch, (8, 10), interpolation=cv2.INTER_AREA).ravel()
    thumb /= np.linalg.norm(thumb) + 1e-6
    vec = np.concatenate([h, thumb * 0.7]).astype(np.float32)
    return vec / (np.linalg.norm(vec) + 1e-6)


class DigitClassifier:
    """kNN (k=3) por similaridade de cosseno contra dígitos reais."""

    def __init__(self, vectors: np.ndarray, labels: np.ndarray) -> None:
        if len(vectors) != len(labels) or len(vectors) < _K:
            raise ValueError("exemplos de dígitos insuficientes")
        self._x = vectors.astype(np.float32)
        self._y = labels.astype(np.int64)

    @classmethod
    def load(cls, path: str | Path = DEFAULT_EXEMPLARS) -> DigitClassifier | None:
        path = Path(path)
        if not path.is_file():
            return None
        with np.load(path) as data:
            return cls(data["x"], data["y"])

    def classify(self, component: np.ndarray) -> tuple[int, float] | None:
        """Devolve (dígito, similaridade do exemplo mais próximo da classe votada)."""
        vec = features(component)
        if vec is None:
            return None
        sims = self._x @ vec
        nearest = np.argsort(-sims)[:_K]
        digit = int(np.bincount(self._y[nearest], minlength=10).argmax())
        return digit, float(max(sims[i] for i in nearest if self._y[i] == digit))


def build_exemplars(labels_dir: Path, images_dir: Path, out: Path) -> dict[int, int]:
    """Recorta dígitos de células com stack ≥ 2 cuja segmentação bate com o rótulo."""
    from truediv import vision as V
    from truediv.catalog import LocalCatalog
    from truediv.layout import grid_rect_for_image
    from truediv.stack_glyphs import _extract_digit_components

    reader = V.InventoryReader(LocalCatalog(Path("data/cache")))
    cfg = reader.config
    vectors: list[np.ndarray] = []
    labels: list[int] = []
    for label_path in sorted(labels_dir.glob("*.json")):
        payload = json.loads(label_path.read_text(encoding="utf-8"))
        if payload.get("source") != "verified":
            continue
        image = images_dir / payload["screenshot"]
        if not image.is_file():
            continue
        rect = grid_rect_for_image(image)
        bgr = V._load_bgr_image(image, rect)
        xe, ye = V._grid_edges(0, rect.width, rect.cols), V._grid_edges(0, rect.height, rect.rows)
        for cell in payload["cells"]:
            quantity = cell.get("quantity", 0)
            if cell.get("uncertain") or not cell.get("item_id") or quantity < 2:
                continue
            crop = bgr[ye[cell["row"]] : ye[cell["row"] + 1], xe[cell["col"]] : xe[cell["col"] + 1]]
            text = str(quantity)
            for threshold in (cfg.digit_threshold, cfg.digit_threshold - 30, cfg.digit_threshold + 20, cfg.digit_threshold - 60):
                comps = _extract_digit_components(
                    crop, cfg, reader._digit_mean_width, reader._digit_mean_height, threshold=threshold,
                )
                if len(comps) == len(text):
                    for char, comp in zip(text, comps):
                        if (vec := features(comp)) is not None:
                            vectors.append(vec)
                            labels.append(int(char))
                    break
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, x=np.stack(vectors), y=np.array(labels, np.int64))
    return {d: labels.count(d) for d in range(10)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Exemplos do classificador de dígitos do stack.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("build", help="gera data/digits/exemplars.npz a partir de rótulos verificados")
    build.add_argument("labels", type=Path)
    build.add_argument("--images", type=Path, required=True)
    build.add_argument("--out", type=Path, default=DEFAULT_EXEMPLARS)
    args = parser.parse_args(argv)
    counts = build_exemplars(args.labels, args.images, args.out)
    print(f"{sum(counts.values())} dígitos: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
