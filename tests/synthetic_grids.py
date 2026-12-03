"""Grades de inventário montadas com os ícones do catálogo versionado (data/cache), no lugar das capturas do jogador.

Cada célula ocupada tem o fundo tingido do jogo, a arte oficial e o número da pilha. As vazias têm fundo cinza
com ruído e divisórias.
"""
from pathlib import Path

import cv2
import numpy as np
from test_vision import _draw_shipped_stack

from truediv.catalog import LocalCatalog
from truediv.contracts import DetectedItem

CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"
H, W, ROWS, COLS = 262, 630, 5, 12
TINT, EMPTY, LINE = (50, 22, 17), 22, 30
IDS = ("chaos", "divine", "exalted", "vaal", "regal", "alch", "annul", "chance", "transmute", "aug", "gcp", "etcher")


def cell_box(r: int, c: int) -> tuple[int, int, int, int]:
    return round(r * H / ROWS), round((r + 1) * H / ROWS), round(c * W / COLS), round((c + 1) * W / COLS)


def grid(seed: int, cells: dict[tuple[int, int], tuple[str, int]]) -> tuple[np.ndarray, list[DetectedItem]]:
    """A grade e o que está nela: (linha, coluna) -> (id da moeda, pilha)."""
    rng = np.random.default_rng(seed)
    out = np.clip(EMPTY + rng.normal(0, 1.5, (H, W, 1)), 0, 255).repeat(3, axis=2)
    icons = {i.id: i for i in LocalCatalog(CACHE).items()}
    found = []
    for (r, c), (key, quantity) in sorted(cells.items()):
        y0, y1, x0, x1 = cell_box(r, c)
        back = np.array(TINT, np.float64) + rng.normal(0, 1.5, (y1 - y0, x1 - x0, 1))
        icon = cv2.resize(cv2.imdecode(np.fromfile(icons[key].icon_path, np.uint8), cv2.IMREAD_UNCHANGED),
                          (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
        alpha = icon[:, :, 3:] / 255.0
        cell = np.clip(icon[:, :, :3] * alpha + back * (1 - alpha), 0, 255).astype(np.uint8)
        if quantity > 1:
            number = np.zeros_like(cell)
            _draw_shipped_stack(number, str(quantity))
            cell[cv2.dilate(number, np.ones((3, 3), np.uint8)) > 0] = 0  # o contorno preto do número, como no jogo
            cell = np.maximum(cell, number)
        out[y0:y1, x0:x1] = cell
        found.append(DetectedItem(r, c, key, icons[key].name, quantity, 0.9, 1.0, 1.0 * quantity, 0.0))
    for k in range(1, COLS):
        out[:, round(k * W / COLS)] = LINE
    for k in range(1, ROWS):
        out[round(k * H / ROWS)] = LINE
    return np.clip(out, 0, 255).astype(np.uint8), found


def grids(count: int = 3) -> list[tuple[np.ndarray, list[DetectedItem]]]:
    """Grades diferentes, cada uma com um bloco 3x4 de moedas, pilhas de 1 a 2 algarismos e células vazias."""
    out = []
    for k in range(count):
        rng = np.random.default_rng(100 + k)
        left = int(rng.integers(0, COLS - 4))
        cells = {(r, left + c): (IDS[(r * 4 + c + k) % len(IDS)], int(rng.integers(2, 30))) for r in range(3) for c in range(4)}
        out.append(grid(k, cells))
    return out
