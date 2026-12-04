"""ArcFace head (1280 → 256) over MobileNetV2, in NumPy, for shortlisting artwork.

The head is trained separately (PyTorch only during training, using synthetic examples from
catalog icons) and exported once to `data/models/unique_head.npz`:

    python -m truediv.unique_ml export-head --checkpoint CKPT.pt --meta SYNTH.npz

Only NumPy runs at runtime. BatchNorm is folded into the first layer.
"""

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np

HEAD_FILE = "unique_head.npz"
INPUT_SCALE = 10.0  # The head was trained with normalized features × 10.


def _unit(x: np.ndarray) -> np.ndarray:
    return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-8)


@dataclass
class UniqueHead:
    w1: np.ndarray  # (1280, 512), with BatchNorm folded in.
    b1: np.ndarray
    w2: np.ndarray  # (512, 256)
    b2: np.ndarray
    proxies: np.ndarray  # (artworks, 256), normalized.
    names: list[list[str]]  # All names using each artwork.
    kinds: np.ndarray  # unique, base, or monetary
    sizes: np.ndarray  # (artworks, 2): width × height in the grid.
    icons: list[str]  # Icon path relative to the cache folder (data/cache).

    def project(self, features: np.ndarray) -> np.ndarray:
        """MobileNetV2 features → head space (256, normalized)."""
        x = _unit(features.astype(np.float32)) * INPUT_SCALE
        hidden = np.maximum(x @ self.w1 + self.b1, 0.0)
        return _unit(hidden @ self.w2 + self.b2)

    def similarities(self, features: np.ndarray) -> np.ndarray:
        """Similarity of each crop (MobileNetV2 features) to each artwork."""
        return self.project(features) @ self.proxies.T

    def save(self, path: Path) -> None:
        np.savez_compressed(path, w1=self.w1, b1=self.b1, w2=self.w2, b2=self.b2, proxies=self.proxies,
                            names=np.array([json.dumps(n, ensure_ascii=False) for n in self.names]),
                            kinds=self.kinds, sizes=self.sizes, icons=np.array(self.icons))

    @classmethod
    def load(cls, path: Path) -> "UniqueHead":
        d = np.load(path)
        return cls(d["w1"], d["b1"], d["w2"], d["b2"], d["proxies"],
                   [json.loads(n) for n in d["names"]], d["kinds"], d["sizes"], [str(p) for p in d["icons"]])


def export(checkpoint: Path, meta_file: Path, cache: Path, out_dir: Path) -> Path:
    """Converts the PyTorch checkpoint (proj + proxies) and artwork metadata to NumPy."""
    import ast

    import torch  # Here only, since the app does not depend on PyTorch.

    state = torch.load(checkpoint, map_location="cpu")
    meta = [ast.literal_eval(m) for m in np.load(meta_file)["meta"]]
    w1, b1 = state["proj.0.weight"].numpy(), state["proj.0.bias"].numpy()
    gamma, beta = state["proj.1.weight"].numpy(), state["proj.1.bias"].numpy()
    mean, var = state["proj.1.running_mean"].numpy(), state["proj.1.running_var"].numpy()
    scale = gamma / np.sqrt(var + 1e-5)  # Default BatchNorm1d eps.
    head = UniqueHead(
        w1=(w1.T * scale).astype(np.float32),
        b1=((b1 - mean) * scale + beta).astype(np.float32),
        w2=state["proj.3.weight"].numpy().T.astype(np.float32),
        b2=state["proj.3.bias"].numpy().astype(np.float32),
        proxies=_unit(state["proxies"].numpy()).astype(np.float32),
        names=[list(m["names"]) for m in meta],
        kinds=np.array([m["kind"] for m in meta]),
        sizes=np.array([(m["w"], m["h"]) for m in meta]),
        icons=[Path(m["path"]).resolve().relative_to(cache.resolve()).as_posix() for m in meta],
    )
    if len(meta) != head.proxies.shape[0]:
        raise ValueError("Metadados e proxies com tamanhos diferentes")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(checkpoint, out_dir / "unique_head_source.pt")  # Source checkpoint, for verification.
    path = out_dir / HEAD_FILE
    head.save(path)
    return path
