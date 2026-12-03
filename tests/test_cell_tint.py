import numpy as np

from truediv.cell_tint import CUT, TintDivider, hue_cuts, weak_reads_at_cuts
from truediv.contracts import DetectedItem
from truediv.grid_shapes import EDGES, EdgeLogits, Footprint
from truediv.segmenter import COLS, ROWS, solve

BLUE, GREEN, RED, EMPTY = (45, 16, 10), (4, 30, 7), (6, 6, 48), (8, 8, 8)


def _grid(cells: dict) -> np.ndarray:
    """Grade de referência com o fundo de cada célula ocupada pintado na cor dada."""
    grid = np.full((262, 630, 3), EMPTY, np.uint8)
    for (r, c), color in cells.items():
        grid[round(r * 262 / ROWS):round((r + 1) * 262 / ROWS), round(c * 630 / COLS):round((c + 1) * 630 / COLS)] = color
    return grid


def _busy(cells) -> np.ndarray:
    busy = np.zeros((ROWS, COLS), bool)
    for rc in cells:
        busy[rc] = True
    return busy


def _logits(**values) -> dict:
    out = {e: -6.0 for e in EDGES}
    out.update(values.get("same", {}))
    return out


def test_divider_between_backgrounds_of_different_colours_is_cut():
    """Varinha 1x3 sob o mouse (fundo verde) em cima de uma moeda (fundo azul): a peça 1x4 engolia a moeda."""
    cells = {(1, 4): GREEN, (2, 4): GREEN, (3, 4): GREEN, (4, 4): BLUE}
    inner = {("h", 1, 4): 8.2, ("h", 2, 4): 9.1, ("h", 3, 4): 5.2}
    grid, busy = _grid(cells), _busy(cells)
    assert solve(busy, _logits(same=inner)) == [Footprint(4, 1, 1, 4)]
    cut = hue_cuts(grid, busy, _logits(same=inner))
    assert cut[("h", 3, 4)] == CUT and cut[("h", 2, 4)] == 9.1 and cut.cut == {("h", 3, 4)}
    assert solve(busy, cut) == [Footprint(4, 1, 1, 3), Footprint(4, 4, 1, 1)]


def test_same_colour_and_weak_dividers_are_left_alone():
    cells = {(0, 0): BLUE, (0, 1): BLUE, (1, 0): RED, (1, 1): GREEN}
    logits = _logits(same={("v", 0, 0): 7.0})  # a divisa vermelho|verde já está abaixo do corte do solver
    cut = hue_cuts(_grid(cells), _busy(cells), logits)
    assert dict(cut) == logits and isinstance(cut, EdgeLogits) and not cut.cut


def test_art_and_text_next_to_the_divider_are_not_background():
    """Arte escura e colorida (não é lisa) ou caixa por cima (sem cor) de um dos lados: sem evidência, sem corte."""
    cells = {(2, 2): BLUE, (2, 3): BLUE}
    grid, busy = _grid(cells), _busy(cells)
    rng = np.random.default_rng(1)
    y0, y1, x0 = round(2 * 262 / ROWS), round(3 * 262 / ROWS), round(3 * 630 / COLS)
    grid[y0:y1, x0:x0 + 52] = np.clip(np.array(RED) + rng.integers(-25, 25, (y1 - y0, 52, 3)), 0, 255)  # manto vermelho
    logits = _logits(same={("v", 2, 2): 6.5})
    assert hue_cuts(grid, busy, logits)[("v", 2, 2)] == 6.5
    grid[y0:y1, x0:x0 + 52] = (20, 20, 20)  # caixa de tooltip
    assert hue_cuts(grid, busy, logits)[("v", 2, 2)] == 6.5


def test_wide_rectangle_needs_the_background_in_its_corners():
    """Relíquia 3x1: divisas fortes e fundo liso nos cantos. Sob um painel de tooltip (cantos pretos), nada."""
    row = {(0, 4): BLUE, (0, 5): BLUE, (0, 6): BLUE}
    strong = _logits(same={("v", 0, 4): 9.3, ("v", 0, 5): 11.1})
    relic = Footprint(4, 0, 3, 1)
    seen = hue_cuts(_grid(row), _busy(row), strong)
    assert seen.wide == {relic} and solve(_busy(row), seen) == [relic]
    panel = hue_cuts(_grid({rc: (2, 2, 2) for rc in row}), _busy(row), strong)
    assert not panel.wide and solve(_busy(row), panel) == [Footprint(4, 0, 1, 1), Footprint(5, 0, 2, 1)]
    weak = hue_cuts(_grid(row), _busy(row), _logits(same={("v", 0, 4): 5.0, ("v", 0, 5): 11.1}))
    assert not weak.wide


def test_one_corner_under_a_tooltip_still_counts():
    row = {(1, 6): RED, (1, 7): RED, (1, 8): RED, (1, 9): RED}
    grid = _grid(row)
    grid[round(262 / ROWS):round(262 / ROWS) + 20, round(10 * 630 / COLS) - 20:round(10 * 630 / COLS)] = (15, 15, 15)
    strong = _logits(same={("v", 1, 6): 13.9, ("v", 1, 7): 7.0, ("v", 1, 8): 10.5})
    assert Footprint(6, 1, 4, 1) in hue_cuts(grid, _busy(row), strong).wide


def test_reader_divider_applies_the_cuts():
    cells = {(1, 4): GREEN, (2, 4): BLUE}
    busy, logits = TintDivider.load().predict(_grid(cells))
    assert isinstance(logits, EdgeLogits) and (not busy[1, 4] or not busy[2, 4] or logits[("h", 1, 4)] < -3)


def test_weak_catalog_read_next_to_a_cut_is_not_trusted():
    """Item sob o mouse (verde) ao lado de um orbe meio coberto pela caixa "ALT Inspect" (amostra de medição): o catálogo lia
    o orbe como Omen of Bartering com 0,79. Junto de um corte só vale a leitura confiante."""
    cells = {(0, 0): GREEN, (0, 1): BLUE, (0, 2): BLUE}
    cut = hue_cuts(_grid(cells), _busy(cells), _logits(same={("v", 0, 0): 2.6}))
    assert cut.cut == {("v", 0, 0)}

    def read(row, col, conf, item_id="omen"):
        return DetectedItem(row, col, item_id, "Omen of Bartering" if item_id else None, 2, conf, 1.0, 2.0, 0.0)

    items = [read(0, 0, 0.887), read(0, 1, 0.785), read(0, 2, 0.70), read(1, 1, 0.5, None)]
    assert weak_reads_at_cuts(items, cut, 0.85) == {(0, 1)}  # (0, 0) é confiante; (0, 2) não toca o corte
    assert weak_reads_at_cuts(items, _logits(), 0.85) == set()  # logits comuns (sem a cor): nada
