"""Volta parcial resolvida pela passiva: só conta o que a imagem da volta permite.

Caso de medição: a volta saiu parcial (texto do mapa e o "ALT Inspect" por cima da
parte de cima do inventário) e 7 s depois a passiva leu ~10 células a mais. As de baixo do texto
estavam ocupadas na volta; as que estavam vazias na imagem da volta não podem ser loot.
"""

from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from test_engine_capture import HIDEOUT, T0, _Clock, _Desktop, _StatusEngine
from truediv import engine_capture, return_view
from truediv.capture import Capture, Outcome
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack
from truediv.segmenter import Footprint

H, W = 262, 630
RNG = np.random.default_rng(7)


def cell_box(r, c):
    return round(r * H / 5), round((r + 1) * H / 5), round(c * W / 12), round((c + 1) * W / 12)


def frame(items=(), overlay=(), veil=()):
    """Grade: vazias cinza lisas, itens com fundo tingido e arte. `overlay`: texto do mapa por
    cima da célula inteira (sem fundo de ocupada); `veil`: texto por cima do miolo de um item
    (os cantos tingidos aparecem, a arte não dá para ler)."""
    out = np.full((H, W, 3), 20, np.uint8)
    for r, c in list(items) + list(veil):
        y0, y1, x0, x1 = cell_box(r, c)
        out[y0:y1, x0:x1] = (60, 20, 15)
        out[y0 + 9:y1 - 9, x0 + 9:x1 - 9] = RNG.integers(0, 255, (y1 - y0 - 18, x1 - x0 - 18, 3))
    for r, c in overlay:
        y0, y1, x0, x1 = cell_box(r, c)
        gray = RNG.integers(0, 120, (y1 - y0, x1 - x0, 1))
        out[y0:y1, x0:x1] = np.repeat(gray, 3, axis=2)
    return out


def coin(r, c, key, qty):
    return DetectedItem(r, c, key, key, qty, 0.9, 1.0, 1.0 * qty, 0.0)


def stacks(**items):
    return {key: Stack(qty, 1.0) for key, qty in items.items()}


# Volta: chaos (2,0) e divine (3,0) legíveis; texto do mapa por cima de (0,0) e (0,1), que estavam
# ocupadas (cantos tingidos), e de (0,2), que estava vazia (sem fundo de ocupada).
RET = frame(items=[(2, 0), (3, 0)], veil=[(0, 0), (0, 1)], overlay=[(0, 2)])
RET_READ = (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2)]), (), ())
RET_INV = stacks(chaos=10, divine=2)


def test_return_image_marks_cells_under_the_overlay_as_unknown_and_the_rest_as_empty():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    assert image.unknown == {(0, 0), (0, 1), (0, 2)} and image.legible == RET_INV
    assert image.unknown & image.tinted == {(0, 0), (0, 1)}


def test_items_under_the_overlay_count_and_items_in_empty_cells_do_not():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(
        SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5),
                              coin(1, 6, "mirror", 1)]),  # o espelho veio do baú: (1,6) estava vazia
        (), ((Footprint(1, 0, 1, 1), True),))  # anel comum sob o texto em (0,1)
    view = return_view.resolve(image, passive, stacks(chaos=10, divine=2, exalted=5, mirror=1))
    assert view == stacks(chaos=10, divine=2, exalted=5)


def test_item_under_text_over_a_cell_without_occupied_background_is_never_confirmed():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(SnapshotResult(items=[coin(0, 0, "exalted", 5), coin(0, 2, "divine", 10)]),
                                 (), ((Footprint(1, 0, 1, 1), True),))  # divine do baú sob o texto em (0,2)
    assert return_view.resolve(image, passive, stacks(exalted=5, divine=10)) is None


# Fixture local de desenvolvimento, fornecida separadamente.
RELEASED = Path(__file__).resolve().parents[1] / "data" / "experiment" / "volta_com_texto"
REAL_RETURN = RELEASED / "inventario"


def test_return_image_with_chest_items_under_the_map_text_is_not_confirmed():
    if not REAL_RETURN.with_suffix(".png").exists():
        pytest.skip("fixture opcional de inventário com texto sobreposto indisponível")
    data = json.loads(REAL_RETURN.with_suffix(".json").read_text(encoding="utf-8"))
    read = SnapshotResult(items=[DetectedItem(**item) for item in data["inventory"]["items"]])
    legible = {i.item_id: Stack(i.quantity, i.value_divine_unit) for i in read.items if i.item_id}
    image = return_view.return_image(cv2.imread(str(REAL_RETURN.with_suffix(".png"))), read, (), None, legible)
    chest = {(0, 0), (0, 1), (1, 2)}  # Headhunter e divine x10 do baú, sob o texto do mapa (vazias na base)
    assert chest <= image.unknown and not chest & image.tinted
    rest = tuple((Footprint(c, r, 1, 1), True) for r, c in sorted(image.unknown & image.tinted))  # o resto bate
    passive = return_view.pieces(SnapshotResult(items=[coin(1, 2, "divine", 10)]),
                                 ((Footprint(0, 0, 2, 1), "unique:Headhunter", 1),), rest)
    assert return_view.resolve(image, passive, stacks(divine=10, **{"unique:Headhunter": 1})) is None


def test_piece_crossing_the_border_of_the_unknown_cells_makes_the_return_unreadable():
    image = return_view.return_image(RET, *RET_READ, RET_INV)
    passive = return_view.pieces(SnapshotResult(items=[coin(0, 0, "exalted", 5)]),
                                 ((Footprint(1, 0, 2, 1), "unique:Staff", 1),), ())  # (0,1)-(0,2): cruza
    assert return_view.resolve(image, passive, stacks(exalted=5)) is None


@pytest.fixture
def eng(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda f: f is not CLOSED)
    monkeypatch.setattr(engine_capture, "art_report", lambda f: SimpleNamespace(ready=True, missing=()))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    e = _ReaderEngine()
    e.clock, e.desktop = clock, _Desktop()
    return e


CLOSED = np.zeros((H, W, 3), np.uint8)
BASE = frame(items=[(2, 0), (0, 0), (0, 1)])  # antes do mapa: chaos 3, e (0,0)/(0,1) ocupadas
PAS = frame(items=[(2, 0), (3, 0), (0, 0), (0, 1), (1, 6)])  # 7 s depois da volta
PAS_MOVED = frame(items=[(2, 0), (3, 0), (0, 0), (0, 1), (0, 2)])  # peça (0,1)-(0,2) cruza a borda
READS = {
    id(BASE): (SnapshotResult(items=[coin(2, 0, "chaos", 3), coin(0, 0, "exalted", 1)]), (),
               ((Footprint(1, 0, 1, 1), True),), stacks(chaos=3, exalted=1)),
    id(RET): (*RET_READ, RET_INV),
    id(PAS): (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5),
                                    coin(1, 6, "mirror", 1)]), (), ((Footprint(1, 0, 1, 1), True),),
              stacks(chaos=10, divine=2, exalted=5, mirror=1)),
    id(PAS_MOVED): (SnapshotResult(items=[coin(2, 0, "chaos", 10), coin(3, 0, "divine", 2), coin(0, 0, "exalted", 5)]),
                    ((Footprint(1, 0, 2, 1), "unique:Staff", 1),), (), stacks(chaos=10, divine=2, exalted=5)),
}


class _ReaderEngine(_StatusEngine):
    def _read_grid(self, f):
        result, items, others, inventory = READS[id(f)]
        self._last_value_items, self._last_others = items, others
        return result, {key: s for key, s in inventory.items() if key not in {i.item_id for i in result.items}}, 1.0

    def _assess(self, f, result):
        partial = f is RET
        return Assessment(Quality.PARTIAL if partial else Quality.COMPLETE, uncertain=int(partial),
                          new_uncertain=int(partial))


def show(e, f, seconds):
    e.desktop.frame = f
    for _ in range(round(seconds / 0.05)):
        e.clock.now += 0.05
        e._passive_check(e.desktop)


def map_and_back_partial(e, monkeypatch):
    at = T0 + timedelta(minutes=10)
    e._leave_hideout()
    for event in (AreaGenerated(at, "MapAridPlains", 1), AreaLoaded(at, "MapAridPlains", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        e.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.CAPTURED, RET, attempts=2))
    e._on_arrival(HideoutArrival(42, "MapAridPlains", 1), e.desktop)
    show(e, CLOSED, 1.5)
    assert e.tracker.pending


def test_0850_partial_return_resolved_by_passive_counts_only_what_the_return_image_allows(eng, monkeypatch):
    show(eng, BASE, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back_partial(eng, monkeypatch)
    show(eng, PAS, 0.5)  # a passiva lê completa 7 s depois: o espelho do baú não é loot
    run = eng.tracker.runs[-1]
    assert run.loot == {"chaos": Stack(7, 1.0), "divine": Stack(2, 1.0), "exalted": Stack(4, 1.0)}
    assert run.missing_segments == 0 and not eng.tracker.pending
    assert eng.tracker.last_inventory == stacks(chaos=10, divine=2, exalted=5, mirror=1)  # base nova


def test_0850_passive_that_does_not_match_the_return_image_leaves_the_entry_unread(eng, monkeypatch, tmp_path):
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    show(eng, BASE, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back_partial(eng, monkeypatch)
    show(eng, PAS_MOVED, 0.5)
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1 and eng.tracker.last_inventory_fresh
    assert eng.capture_status["phase"] == "base" and eng.capture_status["reason"] == "return_mismatch"
    lines = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    read = [r for r in lines if r.get("trigger") == "passive" and "quality" in r][-1]
    assert read["reason"] == "return_mismatch" and read["quality"] == "complete"
