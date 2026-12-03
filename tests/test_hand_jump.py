"""Mexida de mão (salto local) e o indicador ao vivo depois de leituras completas.

Separado de test_passive_base.py (mesmo harness: tempo simulado no passo de 50 ms do loop).
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from test_engine_capture import HIDEOUT, INVENTORIES, READY, T0
from test_passive_base import A, CLOSED, D, D2, FADE, FADE2, M, TIP_CELLS, TOOLTIP, harness, map_and_back, show
from truediv import engine_capture
from truediv.capture import Capture, Outcome
from truediv.capture_art import ArtReport, cell_art
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.return_view import Piece


@pytest.fixture
def eng(monkeypatch):
    yield from harness(monkeypatch)


def _events(path):
    import json
    return [(r.get("event"), r.get("reason")) for r in map(json.loads, path.read_text().splitlines())
            if r.get("event") in ("dirty", "base_clean")]


def _status_engine(eng, monkeypatch, tmp_path):
    from test_engine_capture import _StatusEngine
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    status = _StatusEngine()  # com o _snapshot de verdade (eventos base_clean no log)
    status.clock, status.desktop = eng.clock, eng.desktop
    status.capture_log_path = tmp_path / "capture_log.jsonl"
    return status


@pytest.mark.parametrize("with_fade", [False, True], ids=["fecha_direto", "com_fade"])
def test_hand_move_then_fast_close_dirties_the_base(eng, monkeypatch, tmp_path, with_fade):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, M, 0.1)  # tira um item do baú (uma célula muda) e fecha antes de a imagem parar
    if with_fade:
        show(eng, (M * 0.4).astype(M.dtype), 0.3)
    show(eng, CLOSED, 0.5)
    assert not eng.tracker.last_inventory_fresh and eng.capture_status["reason"] == "no_base"
    assert _events(eng.capture_log_path)[-1] == ("dirty", "close_jump")
    map_and_back(eng, monkeypatch, 2, M)  # sem drops: o item veio do baú
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1


@pytest.mark.parametrize("changed", [False, True], ids=["mesma_bolsa", "item_pego_com_bolsa_fechada"])
@pytest.mark.parametrize("clear_frame", [True, False], ids=["quadro_nitido_e_fade", "so_quadro_esmaecido"])
def test_short_opening_after_inventory_changed_while_closed(eng, monkeypatch, tmp_path, changed, clear_frame):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    base = A.copy()
    base[10:20, 10:20] = 100  # arte de uma célula que continua igual ao pegar o item do chão
    show(eng, base, 0.5)
    show(eng, CLOSED, 0.5)
    reads = eng.reads

    inventory = base.copy()
    if changed:
        inventory[:10, 30:40] = M[:10, 30:40]
        inventory[0, 0] = M[0, 0]  # chave da leitura sintética com o item novo
    if clear_frame:
        show(eng, inventory, 0.1)
    show(eng, (inventory * 0.4).astype(inventory.dtype), 0.2 if clear_frame else 0.1)
    show(eng, CLOSED, 0.5)

    assert eng.reads == reads
    assert eng.tracker.last_inventory_fresh is (not changed)
    assert _events(eng.capture_log_path)[-1] == (("dirty", "close_unread") if changed else ("base_clean", None))
    map_and_back(eng, monkeypatch, 1, inventory)
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == int(changed)


def test_icon_still_loading_then_fast_close_keeps_the_base(eng, monkeypatch, tmp_path):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    loading = A.copy()
    loading[20:30, 60:70] = (70, 20, 12)  # célula (2, 6), ocupada e ainda sem arte
    base = loading.copy()
    base[22:28, 62:68] = 160  # a arte da mesma célula na leitura anterior
    partial = ArtReport(busy=1, blank=1, missing=((2, 6),))
    monkeypatch.setattr(engine_capture, "art_report", lambda f: partial if f is loading else READY)
    show(eng, base, 0.5)
    show(eng, CLOSED, 0.5)
    reads = eng.reads

    show(eng, loading, 0.1)
    show(eng, CLOSED, 0.5)

    assert eng.reads == reads and eng.tracker.last_inventory_fresh
    assert _events(eng.capture_log_path) == [("base_clean", None)]


@pytest.mark.parametrize(("change", "dirty"), [
    ("icone_carregando", False), ("pilha_maior", True), ("pilha_maior_arte_ainda_carregando", True),
    ("outra_cor", True),
    ("outra_cor_depois_arte", True), ("realce", False), ("outra_arte_mesma_cor", True),
])
def test_short_opening_compares_loading_items_and_ignores_hover(eng, monkeypatch, tmp_path, change, dirty):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    cell = (2, 6)
    base = A.copy()
    base[20:30, 60:70] = (70, 20, 12)
    base[23:28, 63:68] = 150  # arte do item
    base[20:22, 60:62] = 150  # número: dez
    first = base.copy()
    if change == "realce":
        first[20:30, 60:70] += 35
    elif change == "outra_arte_mesma_cor":
        first[23:28, 63:68] = 230
    else:
        tint = (12, 20, 70) if change.startswith("outra_cor") else (70, 20, 12)
        first[20:30, 60:70] = tint
        first[20:22, 60:62] = 230 if change.startswith("pilha_maior") else 150
        partial = ArtReport(busy=1, blank=1, missing=(cell,))
        monkeypatch.setattr(engine_capture, "art_report", lambda f: partial if f is first else READY)
    monkeypatch.setattr(engine_capture, "cell_art", cell_art)
    eng.reader = SimpleNamespace(read_quantity=lambda crop: 11 if crop[0, 0, 0] > 200 else 10)
    monkeypatch.setattr(eng, "_pieces", lambda _: [Piece(frozenset({cell}), "chaos", 10)])
    show(eng, base, 0.5)
    show(eng, CLOSED, 0.5)
    reads = eng.reads

    show(eng, first, 0.3 if change == "pilha_maior_arte_ainda_carregando" else 0.1)
    if change == "outra_cor_depois_arte":
        loaded = first.copy()
        loaded[23:28, 63:68] = 230
        show(eng, loaded, 0.1)
    show(eng, CLOSED, 0.5)

    assert eng.reads == reads
    assert eng.tracker.last_inventory_fresh == (not dirty)


@pytest.mark.parametrize("with_tooltip", [False, True], ids=["sem_tooltip", "com_tooltip"])
def test_hand_move_then_leaving_hideout_dirties_the_base(eng, monkeypatch, tmp_path, with_tooltip):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    frame = M.copy()  # item novo na célula (0, 3)
    if with_tooltip:
        frame[2:8, 22:28:2] = 80  # texto sobre o fundo escuro da célula vizinha (0, 2)
        assert engine_capture.covered_read.is_box(frame, (0, 2))
    show(eng, frame, 0.1)  # a mudança e o tooltip aparecem no mesmo quadro
    assert eng.tracker.last_inventory_fresh
    eng._leave_hideout()  # entra no mapa com o inventário aberto
    assert not eng.tracker.last_inventory_fresh
    assert _events(eng.capture_log_path)[-1] == ("dirty", "leave_jump")


def test_closing_fade_after_reading_never_counts_as_hand_move(eng, monkeypatch, tmp_path):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, M, 0.5)  # mexeu e a imagem parou: lida, vira a base
    for frame in (FADE, FADE2):  # fechamento: a grade inteira some de uma vez
        eng.desktop.frame = frame
        eng.clock.now += 0.1
        eng._passive_check(eng.desktop)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh and eng.tracker.last_inventory == INVENTORIES[12]
    assert _events(eng.capture_log_path)[-1] == ("base_clean", None)


def test_a_dimmed_grid_that_stays_open_is_read(eng, monkeypatch):
    show(eng, M, 0.5)
    reads = eng.reads
    dimmed = (M * 0.4).astype(M.dtype)
    monkeypatch.setitem(INVENTORIES, int(dimmed[0, 0, 0]), INVENTORIES[12])
    show(eng, dimmed, 0.5)
    assert eng.reads == reads and eng.tracker.last_inventory_fresh
    show(eng, dimmed, engine_capture.CLOSE_QUIET_SECONDS)
    assert eng.reads == reads + 1 and eng.tracker.last_inventory_fresh


def test_complete_passive_read_clears_failed_and_pending_from_the_live_indicator(eng, monkeypatch, tmp_path):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.LEFT_HIDEOUT, attempts=0))
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)  # 08:56: failed left_hideout
    failed = dict(eng.capture_status)
    assert failed["phase"] == "failed" and failed["reason"] == "left_hideout" and failed["return_pending"]
    show(eng, A, 0.5)  # o usuário abre: a passiva lê completa (a entrada não tinha base: fica marcada)
    live = eng.capture_status
    assert live["phase"] == "base" and live["reason"] == "no_base" and not live["return_pending"]
    assert live["at"] != failed["at"] and eng.tracker.runs[-1].missing_segments == 1


def test_complete_return_without_base_shows_the_new_base_live(eng, monkeypatch, tmp_path):
    eng = _status_engine(eng, monkeypatch, tmp_path)
    map_and_back(eng, monkeypatch, 1, A)  # primeira entrada sem base: volta completa vira a base
    assert eng.capture_status["phase"] == "base" and eng.capture_status["reason"] == "no_base"
    assert eng.tracker.runs[-1].missing_segments == 1
    show(eng, CLOSED, 1.5)
    show(eng, D2, 0.1)
    show(eng, D, 0.5)  # mexe e lê: base nova, indicador segue em "base" com o at novo
    assert eng.capture_status["phase"] == "base" and eng.capture_status["reason"] is None
    assert eng.tracker.last_inventory == INVENTORIES[30]


BUSY30 = {(r, c): None for r in range(5) for c in range(6)} | dict.fromkeys(TIP_CELLS)


def _busy30(monkeypatch):
    monkeypatch.setattr(engine_capture, "cell_art", lambda f: BUSY30 if int(f[0, 0, 0]) in (10, 30, 35) else {})


def test_tooltip_parked_over_items_then_close_keeps_the_base(eng, monkeypatch):
    _busy30(monkeypatch)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, TOOLTIP, 0.5)  # mouse parado num item: tooltip sobre células ocupadas
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh


def test_hover_highlight_then_close_keeps_the_base(eng, monkeypatch):
    _busy30(monkeypatch)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    lit = A.copy()
    lit[10:20, 10:20] = 25  # realce do item sob o mouse, por um quadro
    show(eng, lit, 0.05)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh


def test_adding_to_an_existing_stack_then_fast_close_dirties_the_base(eng, monkeypatch, tmp_path):
    _busy30(monkeypatch)
    eng = _status_engine(eng, monkeypatch, tmp_path)
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    stack = A.copy()
    stack[10:15, 10:15] = 22  # ctrl+clique do baú: só o número da pilha em (1,1) muda
    show(eng, stack, 0.1)
    show(eng, CLOSED, 0.5)
    assert not eng.tracker.last_inventory_fresh
    assert _events(eng.capture_log_path)[-1] == ("dirty", "close_jump")
