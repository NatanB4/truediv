from pathlib import Path

import cv2
import numpy as np
import pytest

from truediv.capture_art import art_report, icons_ready

W, H = 630, 262
BLUE, RED = (45, 16, 10), (10, 10, 60)


def _cell(r, c):
    return round(r * H / 5), round(c * W / 12)


def _grid(tints):
    """`tints`: {(linha, coluna): cor do fundo}; as outras células ficam vazias (cinza escuro)."""
    frame = np.full((H, W, 3), 12, np.uint8)
    for (r, c), color in tints.items():
        y, x = _cell(r, c)
        frame[y:y + 53, x:x + 53] = color
    for col in range(1, 12):
        frame[:, round(col * W / 12)] = 60
    for row in range(1, 5):
        frame[round(row * H / 5), :] = 60
    return frame


def _art(frame, r, c, seed=0, box=(12, 12, 30, 30)):
    y, x = _cell(r, c)
    y0, x0, h, w = box
    frame[y + y0:y + y0 + h, x + x0:x + x0 + w] = np.random.default_rng(seed).integers(70, 140, (h, w, 3))


def _socket(frame, cy, cx):
    cv2.circle(frame, (cx, cy), 16, (140, 140, 140), 4)
    cv2.circle(frame, (cx, cy), 13, (8, 8, 9), -1)


def _tier(frame, r, c):
    y, x = _cell(r, c)
    cv2.putText(frame, "XIV", (x + 22, y + 46), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (40, 40, 230), 1)


def _stack(frame, r, c):
    y, x = _cell(r, c)
    cv2.putText(frame, "1", (x + 5, y + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1)


def test_sockets_tier_and_stack_text_do_not_count_as_art():
    frame = _grid({**{(r, c): RED for r in range(3) for c in (5, 6)}, (0, 2): BLUE, (0, 3): BLUE})
    _socket(frame, 78, 315)  # elmo 2x3 sem ícone, só o encaixe
    _tier(frame, 0, 2)  # waystone sem ícone
    _stack(frame, 0, 3)  # moeda sem ícone
    report = art_report(frame)
    assert report.busy == 8 and not report.ready
    assert set(report.missing) >= {(0, 2), (0, 3), (1, 5), (1, 6)}
    assert report.stack_missing == 1  # conta a pilha, o tier e o soquete continuam fora


def test_loaded_items_with_text_and_flat_cells_are_ready():
    frame = _grid({**{(r, c): RED for r in range(3) for c in (5, 6)}, (0, 2): BLUE, (0, 3): BLUE})
    _art(frame, 0, 5, box=(10, 20, 43, 33))  # arte do item grande passa para a célula vizinha
    _art(frame, 1, 5, seed=1, box=(0, 20, 40, 33))
    _art(frame, 0, 6, seed=2, box=(10, 0, 43, 20))
    _art(frame, 1, 6, seed=5, box=(0, 0, 53, 35))
    _art(frame, 2, 5, seed=6, box=(0, 20, 20, 33))
    _socket(frame, 78, 315)  # encaixe por cima da arte
    _art(frame, 0, 2, seed=3)
    _tier(frame, 0, 2)
    _art(frame, 0, 3, seed=4)
    _stack(frame, 0, 3)
    report = art_report(frame)
    assert report.missing == () and report.ready  # (2, 6) é parte lisa do mesmo item


def test_one_unloaded_item_among_loaded_ones_is_not_ready():
    tints = {(r, c): BLUE for r in range(5) for c in range(6)}
    frame = _grid(tints)
    for i, (r, c) in enumerate(tints):
        if (r, c) != (2, 3):
            _art(frame, r, c, seed=i)
    _stack(frame, 2, 3)  # um único item ainda sem ícone
    assert art_report(frame).missing == ((2, 3),)


def test_other_resolutions_are_scaled_to_the_reference_grid():
    frame = _grid({(0, 0): BLUE})
    _stack(frame, 0, 0)
    big = cv2.resize(frame, (945, 393), interpolation=cv2.INTER_NEAREST)
    assert not icons_ready(big)
    _art(frame, 0, 0)
    assert icons_ready(cv2.resize(frame, (945, 393), interpolation=cv2.INTER_LINEAR))


LIVE = Path("data/experiment/flow_audit/live_0300")


@pytest.mark.skipif(not LIVE.is_dir(), reason="capturas reais ficam fora do git")
def test_real_captures_complete_pass_and_090349_is_refused():
    results = {path.name[:15]: art_report(cv2.imread(str(path))) for path in sorted(LIVE.glob("*.png"))}
    assert len(results) == 17
    partial = results.pop("20261126T090349")
    assert not partial.ready and len(partial.missing) >= 10
    assert all(report.ready for report in results.values()), {k: r.missing for k, r in results.items() if not r.ready}


def _logits(value):
    from truediv.grid_shapes import EDGES

    return {edge: value for edge in EDGES}


def test_flat_corners_of_a_big_item_are_explained_by_strong_inner_dividers():
    from truediv.capture_art import _explain
    from truediv.grid_shapes import Footprint

    staff = Footprint(col=9, row=0, width=2, height=3)  # cajado em diagonal: dois cantos lisos
    cells = {(r, c): (0, (r, c) not in {(0, 9), (2, 10)}, False) for r in range(3) for c in (9, 10)}
    assert _explain(cells, [staff], _logits(2.5)).missing == ()
    assert _explain(cells, [staff], _logits(0.5)).missing == ((0, 9), (2, 10))  # divisa fraca: não liga


def test_an_unloaded_item_merged_into_its_neighbor_is_missing():
    from truediv.capture_art import _explain
    from truediv.grid_shapes import Footprint

    # 1x1 sem ícone colado a uma moeda: o contorno juntou os dois num 1x2 (faixa lisa inteira)
    pair = Footprint(col=0, row=1, width=1, height=2)
    cells = {(1, 0): (0, True, False), (2, 0): (0, False, False)}
    assert _explain(cells, [pair], _logits(2.5)).missing == ((2, 0),)
    # 2x1 sem ícone embaixo de outro 2x1: viraram um 2x2 com a linha de baixo lisa
    square = Footprint(col=0, row=2, width=2, height=2)
    cells = {(2, 0): (0, True, False), (2, 1): (0, True, False), (3, 0): (0, False, False), (3, 1): (0, False, False)}
    assert _explain(cells, [square], _logits(2.5)).missing == ((3, 0), (3, 1))
