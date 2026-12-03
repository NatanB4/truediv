"""Correções de dado do catálogo de únicos: tamanho na grade diferente do que o catálogo traz.

O catálogo mede o tamanho pelo próprio ícone (unique_catalog.cells_from_png). Quando o ícone vem num quadro
que não é o do item no jogo (Threaded Light: quadro 2x2 com a arte encolhida, item 2x3 na tela), o leitor
procurava a arte no tamanho errado e nunca achava. As correções ficam em `unique_catalog_fixes.json`, uma
por item, com o motivo. O quadro certo é montado com o ícone oficial, sem mudar a escala (medido no Threaded
Light: o melhor casamento com a tela é na escala 1,00, NCC 0,96), e entra como arte nova pelo caminho dos
protótipos (unique_prototypes.pending).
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
_NOT_WRITTEN: set[Path] = set()  # ícones corrigidos que não gravaram: um aviso por ícone, não um por rodada
CELL_PX = 47  # pixels por célula nos ícones do catálogo (unique_catalog._CELL_PX)


@dataclass(frozen=True)
class SizeFix:
    name: str
    size: tuple[int, int]  # largura x altura em células, como o jogo desenha
    top: int | None = None  # px do ícone entre o topo do quadro novo e o topo do ícone (None: centrado)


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
    """O ícone no quadro de `size` células, na escala em que veio (o jogo desenha a arte do mesmo tamanho; o
    que muda é quantas células o item ocupa). Centrado na largura; na altura, a `top` px do topo ou centrado.
    None se o ícone não cabe no quadro novo (a correção estaria errada)."""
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
    """Arquivo do ícone no quadro corrigido (criado na primeira vez; o nome leva o conteúdo do original e a
    correção); None se o ícone não tem transparência ou não cabe no quadro novo."""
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
    except OSError as error:  # fica para a próxima rodada do leitor
        if path not in _NOT_WRITTEN:
            _NOT_WRITTEN.add(path)
            logging.getLogger(__name__).warning("Ícone corrigido de %s não foi gravado (%s).", fix.name, type(error).__name__)
        return None
    _NOT_WRITTEN.discard(path)
    return path
