"""Passiva com tempo real: base suja só por mudança vista de verdade (teste ao vivo de 2026-11-26).

- 08:13: o usuário pôs um item e fechou rápido; a passiva sujou a base e a volta saiu `no_base`.
- 08:15: reentrada sem abrir o inventário; o fade do fechamento feito pelo TrueDiv sujava a base.
"""

from datetime import timedelta

from types import SimpleNamespace

from mss.exception import ScreenShotError
import numpy as np
import pytest

from test_engine_capture import HIDEOUT, INVENTORIES, QUALITY, T0, FakeEngine, _Clock, _Desktop
from truediv import engine_capture
from truediv.capture import Capture, Outcome
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Assessment, Quality
from truediv.runs import Stack

A = np.full((50, 120, 3), 10, np.uint8)  # 13 itens lidos
D = np.full((50, 120, 3), 30, np.uint8)  # o mesmo + o item de 7 div posto no Hideout
D2 = np.full((50, 120, 3), 35, np.uint8)  # item ainda sendo arrastado
TIP_CELLS = tuple((r, c) for r in (2, 3) for c in (6, 7, 8))  # células cobertas pelo tooltip


def tooltip(frame):
    """O mesmo inventário com um tooltip parado por cima: as células cobertas ficam sem arte."""
    out = frame.copy()
    out[20:40, 60:90] = 40
    return out


TOOLTIP = tooltip(np.full((50, 120, 3), 10, np.uint8))  # sobre A
READY = SimpleNamespace(ready=True, missing=())
UNDER_TIP = SimpleNamespace(ready=False, missing=TIP_CELLS)
FADE = np.full((50, 120, 3), 70, np.uint8)  # fechamento do inventário (a grade sumindo)
FADE2 = np.full((50, 120, 3), 90, np.uint8)
CLOSED = np.full((50, 120, 3), 5, np.uint8)
M = np.full((50, 120, 3), 10, np.uint8)  # A + um item novo numa célula (mexida de mão, local)
M[0:10, 30:40] = 200
M[0, 0] = 12  # só a chave da leitura falsa
E = np.full((50, 120, 3), 50, np.uint8)  # células sob a área do tooltip vazias
F = E.copy()  # E + item novo do baú numa célula vazia sob a área do tooltip
F[22:28, 62:68] = 200
F[0, 0] = 55  # só a chave da leitura falsa: 1 pixel não muda a miniatura
TICK = 0.05  # o loop do motor


def harness(monkeypatch):
    """Motor falso com o tempo simulado e as leituras por cor da tela (usado também em test_hand_jump)."""
    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: frame is not CLOSED)
    monkeypatch.setattr(engine_capture, "art_report",
                        lambda frame: UNDER_TIP if (frame[25, 75] == 40).all() else READY)
    # Células ocupadas: em A, D e D2 há itens sob a área do tooltip; em E, essas células estão vazias.
    monkeypatch.setattr(engine_capture, "cell_art",
                        lambda frame: dict.fromkeys(TIP_CELLS) if int(frame[0, 0, 0]) in (10, 30, 35) else {})
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)
    INVENTORIES.update({30: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)},
                        35: {"chaos": Stack(10, 0.1)}, 70: {"chaos": Stack(10, 0.1)},
                        50: {"chaos": Stack(10, 0.1)}, 55: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)},
                        90: {"chaos": Stack(10, 0.1)}, 12: {"chaos": Stack(10, 0.1), "divine": Stack(7, 1.0)}})
    fake = FakeEngine()
    fake.clock, fake.desktop = clock, _Desktop()
    yield fake
    for key in (30, 35, 70, 50, 55, 90, 12):
        INVENTORIES.pop(key, None)
    QUALITY.clear()


@pytest.fixture
def eng(monkeypatch):
    yield from harness(monkeypatch)


def show(engine, frame, seconds):
    """A tela mostra `frame` por `seconds`, com o loop do motor chamando a passiva a cada 50 ms."""
    engine.desktop.frame = frame
    for _ in range(round(seconds / TICK)):
        engine.clock.now += TICK
        engine._passive_check(engine.desktop)


def map_and_back(engine, monkeypatch, seed, frame, attempts=2):
    """Mapa e volta com a captura do TrueDiv (abre e fecha o inventário: `attempts` teclas)."""
    at = T0 + timedelta(minutes=10 * seed)
    engine._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", seed), AreaLoaded(at, "MapPlantation", seed),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        engine.tracker.feed(event)
        engine._track_base("map_exit")  # como o Engine._feed_log
    monkeypatch.setattr(engine_capture, "capture_grid",
                        lambda *args: Capture(Outcome.CAPTURED, frame, attempts=attempts))
    engine._on_arrival(HideoutArrival(42, "MapPlantation", seed), engine.desktop)


def test_0813_item_put_in_hideout_and_closed_fast_becomes_the_base(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)  # volta completa: base A
    show(eng, CLOSED, 1.0)
    show(eng, A, 1.0)  # usuário abre o inventário
    show(eng, D, 0.2)  # põe o item de 7 div e fecha logo
    show(eng, CLOSED, 1.0)
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 2, D)  # sem drops no mapa
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 0, "item posto no Hideout não é loot nem tira a base"


def test_0815_reentry_without_opening_keeps_the_return_as_base(eng, monkeypatch):
    show(eng, A, 0.5)  # base antes do mapa
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, FADE, 0.3)  # o fechamento feito pelo TrueDiv ainda parece aberto e diferente
    show(eng, CLOSED, 2.0)
    assert eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 1, A)  # reentrada no mesmo mapa sem abrir o inventário
    run = eng.tracker.runs[-1]
    assert run.entries == 2 and run.loot == {} and run.missing_segments == 0


def test_tooltip_over_the_grid_neither_dirties_the_base_nor_counts_as_moved(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, TOOLTIP, 1.0)  # mouse parado em cima de um item
    show(eng, A, 0.5)
    assert eng.tracker.last_inventory_fresh
    # Com a volta pendente, o tooltip também não bloqueia a leitura que a resolve.
    eng.tracker.feed(AreaGenerated(T0 + timedelta(hours=1), "MapPlantation", 9))
    eng.tracker.feed(AreaLoaded(T0 + timedelta(hours=1), "MapPlantation", 9))
    eng.tracker.feed(AreaGenerated(T0 + timedelta(hours=1, minutes=2), HIDEOUT, 1))
    eng.tracker.feed(AreaLoaded(T0 + timedelta(hours=1, minutes=2), HIDEOUT, 1))
    eng._passive = engine_capture._Passive()
    QUALITY[30] = Quality.PARTIAL
    show(eng, D, 0.3)  # a volta (D) lida pela metade: segue pendente
    assert eng.tracker.pending
    QUALITY.clear()
    show(eng, tooltip(D), 1.0)  # tooltip por cima da mesma grade
    show(eng, D, 0.3)  # releitura completa resolve a volta (o tooltip não é "mexeu")
    assert eng.tracker.runs[-1].loot == {"divine": Stack(7, 1.0)} and eng.tracker.runs[-1].missing_segments == 0


def test_0837_normal_close_with_animation_keeps_the_base(eng, monkeypatch):
    """Sequência real das 08:37 (a714730): leitura completa, o usuário fecha (a grade some em
    alguns quadros que ainda passam como abertos), entra no mapa e volta igual."""
    eng.capture_log_path = None
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 1.0)  # abre: a passiva confere a grade
    for frame in (FADE, FADE2):  # fechamento: a grade sumindo, quadros diferentes a cada checagem
        eng.desktop.frame = frame
        eng.clock.now += 0.1
        eng._passive_check(eng.desktop)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh
    eng._leave_hideout()
    map_and_back(eng, monkeypatch, 1, A)  # volta igual
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 0


def test_unsettled_frames_never_dirty_the_base(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    for frame in (D2, D, D2):  # quadros que nunca param (arrastando ou sumindo)
        eng.desktop.frame = frame
        eng.clock.now += 0.1
        eng._passive_check(eng.desktop)
    eng._leave_hideout()  # sai com eles: só quadro parado confirma mudança
    assert eng.tracker.last_inventory_fresh
    show(eng, D2, 0.1)
    show(eng, CLOSED, 0.3)
    assert eng.tracker.last_inventory_fresh


def test_dirty_and_clean_base_events_go_to_the_capture_log(eng, monkeypatch, tmp_path):
    import json

    from test_engine_capture import _StatusEngine
    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    clock, desktop = eng.clock, eng.desktop
    eng = _StatusEngine()  # com o _snapshot de verdade
    eng.clock, eng.desktop = clock, desktop
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    show(eng, A, 0.5)  # base
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, tooltip(D), 0.6)  # mudança parada sob um tooltip: não dá para ler
    show(eng, CLOSED, 0.5)
    events = [(r.get("event"), r.get("reason")) for r in map(json.loads, eng.capture_log_path.read_text().splitlines())
              if r.get("event") in ("dirty", "base_clean")]
    # A grade parada sob o tooltip difere fora das células cobertas: mexeu (confirmado por quadro parado).
    assert events == [("base_clean", None), ("dirty", "map_exit"), ("base_clean", None), ("dirty", "moved")]


def test_last_settled_partial_grid_is_reread_when_the_inventory_closes(eng, monkeypatch):
    seen = []

    def assess(frame, result):  # 1ª leitura de D parcial (item novo incerto); a 2ª já completa
        seen.append(int(frame[0, 0, 0]))
        partial = seen.count(30) == 1 and int(frame[0, 0, 0]) == 30
        return Assessment(Quality.PARTIAL if partial else Quality.COMPLETE, new_uncertain=int(partial))

    eng._assess = assess
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, D, 0.3)  # parada: lida, mas parcial; a releitura espera o intervalo mínimo
    assert not eng.tracker.last_inventory_fresh
    show(eng, CLOSED, 0.2)  # fecha antes do intervalo: o último quadro parado é lido na hora
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_screenshot_error_does_not_dirty_the_base(eng, monkeypatch):
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)

    def broken(window):
        raise ScreenShotError("falhou")

    monkeypatch.setattr(eng.desktop, "grab_grid", broken)
    show(eng, A, 1.0)
    assert eng.tracker.last_inventory_fresh


def test_stash_then_tooltip_then_close_keeps_the_change_and_dirties_the_base(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, D2, 0.1)  # tira orbs do baú: a grade mexe
    show(eng, tooltip(D), 0.6)  # para o mouse em cima de um item: tooltip parado
    show(eng, CLOSED, 0.5)  # fecha com o cursor ainda lá
    assert not eng.tracker.last_inventory_fresh and eng.capture_status["reason"] == "no_base"
    map_and_back(eng, monkeypatch, 2, D)  # sem drops: o item veio do baú
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1


def test_only_tooltip_then_close_keeps_the_base(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, A)
    show(eng, CLOSED, 1.5)
    show(eng, A, 0.5)
    show(eng, TOOLTIP, 0.6)
    show(eng, CLOSED, 0.5)
    assert eng.tracker.last_inventory_fresh
    map_and_back(eng, monkeypatch, 1, A)
    assert eng.tracker.runs[-1].missing_segments == 0 and eng.tracker.runs[-1].loot == {}


def _failed_return(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    # A grade não apareceu (tecla sem resposta): o inventário nunca ficou à vista da captura.
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.GRID_TIMEOUT, attempts=1))
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    show(eng, CLOSED, 1.5)
    assert eng.tracker.pending


def test_pending_return_opened_and_moved_right_away_is_never_resolved(eng, monkeypatch):
    _failed_return(eng, monkeypatch)
    show(eng, A, 0.1)  # abre (1 quadro) e já tira itens com ctrl+clique, sem a imagem parar
    show(eng, D2, 0.1)
    show(eng, D, 0.5)  # para
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1 and not eng.tracker.pending
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_pending_return_with_tooltip_then_moved_is_never_resolved(eng, monkeypatch):
    _failed_return(eng, monkeypatch)
    show(eng, TOOLTIP, 0.5)  # abre com o mouse em cima de um item: tooltip parado
    show(eng, D2, 0.1)  # tira itens
    show(eng, D, 0.5)  # para
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_new_item_dropped_under_its_own_tooltip_is_a_change_not_a_tooltip(eng, monkeypatch):
    show(eng, E, 0.5)
    show(eng, CLOSED, 0.5)
    map_and_back(eng, monkeypatch, 1, E)  # volta completa: base E (célula sob o tooltip vazia)
    show(eng, CLOSED, 1.5)
    show(eng, E, 0.5)
    show(eng, tooltip(F), 0.6)  # solta o item e o tooltip dele já aparece no 1º quadro mudado
    show(eng, CLOSED, 0.5)  # fecha com o cursor em cima
    assert not eng.tracker.last_inventory_fresh and eng.capture_status["reason"] == "no_base"
    map_and_back(eng, monkeypatch, 2, F)  # sem drops: o item veio do baú
    run = eng.tracker.runs[-1]
    assert run.loot == {} and run.missing_segments == 1
