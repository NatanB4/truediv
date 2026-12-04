"""Unique catalog data corrections for grid sizes that differ from the catalog's.

The catalog measures size from the icon itself (unique_catalog.cells_from_png). When an icon comes in a frame
that differs from the in-game item (Threaded Light: 2x2 frame with compressed artwork, 2x3 item on screen), the reader
searched for the art at the wrong size and never found it. Corrections live in `unique_catalog_fixes.json`, one
per item, with a reason. Build the correct frame from the official icon without scaling it (measured on Threaded
Light: best match to the screen is scale 1.00 with NCC 0.96) and add it as new art through the
prototype path (unique_prototypes.pending).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from .image_file import sweep_partials, write_png

FIXES_PATH = Path(__file__).with_name("unique_catalog_fixes.json")
_NOT_WRITTEN: set[Path] = set()  # Corrected icons that could not be saved: one warning per icon instead of per pass.
CELL_PX = 47  # Pixels per cell in catalog icons (unique_catalog._CELL_PX).


@dataclass(frozen=True)
class SizeFix:
    name: str
    size: tuple[int, int]  # Width × height in cells, as the game draws it.
    top: int | None = None  # Icon pixels between the top of the new frame and the top of the icon (None: centered).


@lru_cache(maxsize=1)
def size_fixes(path: Path = FIXES_PATH) -> tuple[SizeFix, ...]:
    rows = json.loads(path.read_text(encoding="utf-8")).get("sizes", [])
    out = []
    for row in rows:
        width, height = (int(v) for v in row["size"])
        if not (1 <= width <= 4 and 1 <= height <= 4) or not str(row.get("why", "")).strip():
            raise ValueError(f"correção de tamanho inválida ou sem motivo: {row.get('name')}")
        out.append(SizeFix(str(row["name"]), (width, height), None if row.get("top") is None else int(row["top"])))
    return tuple(out)


def refit(rgba: np.ndarray, size: tuple[int, int], top: int | None = None) -> np.ndarray | None:
    """Icon in a frame of `size` cells at its original scale (the game draws artwork at the same size. Only
    the number of cells the item spans changes). Center horizontally. Vertically, place at `top` px or center.
    None if the icon does not fit the new frame (the correction would be wrong)."""
    width, height = size[0] * CELL_PX, size[1] * CELL_PX
    h, w = rgba.shape[:2]
    if w > width or h > height:
        return None
    y0 = (height - h) // 2 if top is None else top
    if not 0 <= y0 <= height - h:
        return None
    out = np.zeros((height, width, 4), np.uint8)
    x0 = (width - w) // 2
    out[y0:y0 + h, x0:x0 + w] = rgba
    return out


def fixed_icon(source: Path, fix: SizeFix, folder: Path) -> Path | None:
    """Icon file in its corrected frame (created on first use, with the original content and correction reflected in the name).
    None if the icon has no transparency or does not fit the new frame."""
    sweep_partials(folder)
    raw = source.read_bytes()
    tag = f"{fix.size[0]}x{fix.size[1]}" + ("" if fix.top is None else f"_t{fix.top}")
    path = folder / f"{sha256(raw).hexdigest()}_{tag}.png"
    if path.exists():
        return path
    rgba = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if rgba is None or rgba.ndim != 3 or rgba.shape[2] != 4:
        return None
    out = refit(rgba, fix.size, fix.top)
    if out is None:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    try:
        write_png(path, out)
    except OSError as error:  # Leave it for the reader's next pass.
        if path not in _NOT_WRITTEN:
            _NOT_WRITTEN.add(path)
            logging.getLogger(__name__).warning("Ícone corrigido de %s não foi gravado (%s).", fix.name, type(error).__name__)
        return None
    _NOT_WRITTEN.discard(path)
    return path
