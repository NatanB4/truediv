"""Mexida de mão x fade do fechamento (grid_change.local_jump), em grades sintéticas e, quando houver, nas nativas de
desenvolvimento. A suíte usa grades sintéticas por padrão."""

from pathlib import Path

import cv2
import numpy as np
import pytest
from synthetic_grids import grids

from truediv.capture import signature
from truediv.capture_art import cell_art
from truediv.grid_change import local_jump

NATIVE = Path(__file__).resolve().parents[1] / "data" / "experiment" / "native"  # desenvolvimento, fora do git
FADE = (1.0, 0.97, 0.93, 0.88, 0.82, 0.75, 0.65, 0.5, 0.35)  # brilho entre checagens seguidas


@pytest.fixture(params=["sintética", "nativa"])
def real_grids(request, count=3):
    if request.param == "sintética":
        found = [g for g, _ in grids(count * 3)]
    else:
        paths = sorted(NATIVE.glob("inv*.png")) if NATIVE.exists() else []
        found = [g for g in (cv2.imread(str(p)) for p in paths) if g is not None]
    found = [g for g in found if len(cell_art(g)) >= 8]
    if len(found) < count:
        assert request.param == "nativa"
        pytest.skip("sem as grades nativas de desenvolvimento em data/experiment/native")
    return found[:count * 3]


def _cell(frame, r, c):
    h, w = frame.shape[:2]
    return round(r * h / 5), round((r + 1) * h / 5), round(c * w / 12), round((c + 1) * w / 12)


def test_closing_fade_on_real_grids_is_never_a_hand_move(real_grids):
    for grid in real_grids:
        busy = frozenset(cell_art(grid))
        frames = [signature(np.clip(grid.astype(np.float32) * k, 0, 255).astype(np.uint8)) for k in FADE]
        assert not any(local_jump(b, a, busy) for a, b in zip(frames, frames[1:]))


def test_closing_fade_with_a_flat_gray_cell_is_never_a_hand_move():
    """A célula cinza some mais que o resto: é a única que passa do limiar, e só o resto inquieto denuncia o fade."""
    for grid, _ in grids(9):
        y0, y1, x0, x1 = _cell(grid, 4, 6)
        grid[y0 + 2:y1 - 2, x0 + 2:x1 - 2] = 110
        busy = frozenset(cell_art(grid))
        frames = [signature(np.clip(grid.astype(np.float32) * k, 0, 255).astype(np.uint8)) for k in FADE]
        assert not any(local_jump(b, a, busy) for a, b in zip(frames, frames[1:]))


def test_copying_an_item_into_an_empty_cell_of_a_real_grid_is_a_hand_move(real_grids):
    for grid in real_grids:
        busy = cell_art(grid)
        empty = [(r, c) for r in range(5) for c in range(12) if (r, c) not in busy]
        if not empty:
            continue
        (sr, sc), (dr, dc) = sorted(busy)[0], empty[0]
        moved = grid.copy()
        y0, y1, x0, x1 = _cell(grid, sr, sc)
        v0, v1, u0, u1 = _cell(grid, dr, dc)
        moved[v0:v1, u0:u1] = cv2.resize(grid[y0:y1, x0:x1], (u1 - u0, v1 - v0))
        assert local_jump(signature(grid), signature(moved), frozenset(busy))
        return
    pytest.fail("nenhuma grade com célula vazia")


def _occupied_block(busy, rows, cols):
    """Canto de cima à esquerda de um bloco rows x cols só de células ocupadas, ou None."""
    for r in range(5 - rows + 1):
        for c in range(12 - cols + 1):
            if all((r + i, c + j) in busy for i in range(rows) for j in range(cols)):
                return r, c
    return None


def test_hover_highlight_and_tooltip_over_items_on_real_grids_are_not_hand_moves(real_grids):
    checked = 0
    for grid in real_grids:
        busy = frozenset(cell_art(grid))
        for rows, cols in ((1, 1), (2, 3)):
            spot = _occupied_block(busy, rows, cols)
            if spot is None:
                continue
            (r, c), out = spot, grid.astype(np.float32)
            y0, _, x0, _ = _cell(grid, r, c)
            _, y1, _, x1 = _cell(grid, r + rows - 1, c + cols - 1)
            if rows == 1:
                out[y0:y1, x0:x1] *= 1.25  # realce do item sob o mouse
            else:
                out[y0:y1, x0:x1] = 18  # tooltip escuro por cima de itens
            changed = np.clip(out, 0, 255).astype(np.uint8)
            assert not local_jump(signature(grid), signature(changed), busy)
            checked += 1
    assert checked


def test_adding_to_an_existing_stack_on_a_real_grid_is_a_hand_move(real_grids):
    for grid in real_grids:
        busy = frozenset(cell_art(grid))
        for r, c in sorted(busy):
            y0, y1, x0, x1 = _cell(grid, r, c)
            moved = grid.copy()
            corner = moved[y0:y0 + (y1 - y0) // 2, x0:x0 + (x1 - x0) // 2].astype(np.int16)
            moved[y0:y0 + (y1 - y0) // 2, x0:x0 + (x1 - x0) // 2] = np.clip(corner + 14, 0, 255)
            if local_jump(signature(grid), signature(moved), busy):
                return  # só o número da pilha mudou numa célula ocupada
    pytest.fail("nenhuma mudança só de pilha virou mexida de mão")
