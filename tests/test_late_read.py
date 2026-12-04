"""Volta sem quadro certificado (L2): a leitura tardia só fecha a entrada com prova.

A captura da volta falhou sem imagem e a passiva lê a grade depois. Essa leitura só vale como a
volta se o motor puder garantir que o inventário não mudou fora da vista dele: item tirado do baú
(ou vindo de troca ou compra) nunca vira loot, e a entrada sem prova fica não lida
(`missing_segments`), com a troca de base à mão ainda disponível.

Mesmo harness de test_passive_base.py: tempo simulado no passo de 50 ms do loop do motor.
"""

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ready_catalog import ready_catalog
from test_capture import NO_ART, Clock, Game, _run
from test_engine_capture import HIDEOUT, INVENTORIES, QUALITY, T0, _StatusEngine
from test_passive_base import A, CLOSED, D, TOOLTIP, harness, show
from truediv import engine_capture, engine_proof
from truediv.capture import Capture, Outcome
from truediv.log_watcher import AreaGenerated, AreaLoaded, HideoutArrival
from truediv.read_quality import Quality
from truediv.runs import Stack

STASH = {"divine": Stack(7, 1.0)}  # D = A + 7 divine que não estavam na bolsa na chegada


@pytest.fixture
def eng(monkeypatch):
    for engine in harness(monkeypatch):
        # As células ocupadas falsas do harness valem também para o primeiro quadro da abertura.
        monkeypatch.setattr(engine_proof, "cell_art", engine_capture.cell_art)
        yield engine


def back_from_map(eng, monkeypatch, capture: Capture):
    """Base A lida no Hideout, um mapa e a volta com a captura dada (sem quadro)."""
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: capture)
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    assert eng.tracker.pending
    return eng.tracker.runs[-1]


def assert_unread(eng, run):
    """A entrada fechou sem loot e marcada; a leitura tardia vira só a base do próximo mapa."""
    assert run.loot == {} and run.missing_segments == 1 and not eng.tracker.pending
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh


def test_capture_exhausting_the_icon_wait_reaches_the_partial_return_path(eng, monkeypatch):
    clock = Clock()
    capture = _run(clock, Game(clock, is_open=True, loading=((0.0, NO_ART),)))
    monkeypatch.setitem(INVENTORIES, int(NO_ART[0, 0, 0]), {})
    monkeypatch.setitem(QUALITY, int(NO_ART[0, 0, 0]), Quality.PARTIAL)
    engine = _StatusEngine()
    engine.clock, engine.desktop = eng.clock, eng.desktop
    run = back_from_map(engine, monkeypatch, capture)
    assert engine.capture_status["phase"] == "pending" and engine.capture_status["reason"] == "blank_cells"
    assert engine._return_image[0] is NO_ART
    assert engine.tracker.return_provable and run.missing_segments == 0


@pytest.mark.parametrize("capture", [
    # Baú aberto na chegada: a imagem nunca parou (o jogador tirava itens) e a captura desistiu.
    lambda: Capture(Outcome.GRID_TIMEOUT, seen_open=True),
    # O TrueDiv abriu o inventário e o jogo perdeu o foco antes de um quadro parado.
    lambda: Capture(Outcome.NO_FOCUS, attempts=1, seen_open=True),
], ids=["unstable_grid", "no_focus_with_grid"])
def test_capture_that_saw_the_grid_without_a_frame_is_never_closed_by_a_late_read(eng, monkeypatch, capture):
    run = back_from_map(eng, monkeypatch, capture())
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.5)  # quando a passiva vê a grade de novo, os 7 divine do baú já estão na bolsa
    assert_unread(eng, run)


def test_capture_error_without_knowing_what_was_seen_is_never_closed_by_a_late_read(eng, monkeypatch):
    show(eng, A, 0.5)
    show(eng, CLOSED, 0.5)
    at = T0 + timedelta(minutes=10)
    eng._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        eng.tracker.feed(event)

    def broken(*args):
        raise OSError("a janela do jogo ficou indisponível no meio da captura")

    monkeypatch.setattr(engine_capture, "capture_grid", broken)
    eng._on_arrival(HideoutArrival(42, "MapPlantation", 1), eng.desktop)
    show(eng, D, 0.5)
    assert_unread(eng, eng.tracker.runs[-1])


@pytest.mark.parametrize("capture", [
    Capture(Outcome.GRID_TIMEOUT, attempts=1),  # a tecla não abriu a grade (chat aberto)
    Capture(Outcome.NO_FOCUS),  # o jogo ficou sem foco no loading: nada foi visto
    Capture(Outcome.KEY_BLOCKED),
], ids=["grid_timeout", "no_focus", "key_blocked"])
def test_capture_that_never_saw_the_grid_is_still_recovered_by_the_first_read(eng, monkeypatch, capture):
    run = back_from_map(eng, monkeypatch, capture)
    show(eng, CLOSED, 1.0)  # inventário fechado à vista da passiva o tempo todo
    show(eng, D, 0.5)  # primeira abertura: é a grade da chegada (os 7 divine caíram no mapa)
    assert run.loot == STASH and run.missing_segments == 0 and not eng.tracker.pending


def test_key_that_opened_nothing_leaves_no_blind_second_after_the_failure(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))  # a tecla virou letra no chat
    show(eng, A, 0.3)  # o jogador abre o baú logo depois: a grade da chegada, sem drops
    show(eng, D, 1.0)  # e tira 7 divine do baú ainda dentro do primeiro segundo
    assert run.loot == {} and run.missing_segments == 0, "a chegada foi lida na primeira imagem: zero confirmado"
    assert eng.tracker.last_inventory == INVENTORIES[30] and eng.tracker.last_inventory_fresh  # os divine são só base


def test_opening_closed_under_a_tooltip_ends_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    show(eng, TOOLTIP, 0.5)  # a grade da chegada (A) à vista, mas com o mouse em cima: não dá para ler
    show(eng, CLOSED, 0.5)  # fecha sem leitura completa
    assert eng.tracker.pending
    show(eng, D, 0.5)  # reabre com 7 divine que não estavam na grade vista antes
    assert_unread(eng, run)


def test_partial_read_then_close_ends_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    QUALITY[10] = Quality.PARTIAL
    show(eng, A, 0.5)  # a passiva lê a grade da chegada pela metade: segue pendente
    assert eng.tracker.pending
    show(eng, CLOSED, 0.5)  # fecha antes de uma leitura completa
    QUALITY.clear()
    show(eng, D, 0.5)  # a grade seguinte já tem os 7 divine do baú
    assert_unread(eng, run)


def test_partial_read_completed_in_the_same_opening_still_recovers_the_return(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    QUALITY[30] = Quality.PARTIAL
    show(eng, D, 0.3)  # a grade da chegada lida pela metade (item novo ainda sem leitura)
    assert eng.tracker.pending
    QUALITY.clear()
    show(eng, D, 1.0)  # a mesma abertura, a mesma grade: a releitura completa fecha a volta
    assert run.loot == STASH and run.missing_segments == 0 and not eng.tracker.pending


def test_quick_open_and_close_without_a_still_frame_keeps_the_recovery(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.05)  # um quadro só: nada parado ficou à vista sem leitura
    show(eng, CLOSED, 0.5)
    show(eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def _blind(eng, monkeypatch, seconds):
    """A captura de tela falha por `seconds` (o jogador segue jogando: o motor não vê nada)."""
    from mss.exception import ScreenShotError

    def failing(window):
        raise ScreenShotError("tela indisponível")

    monkeypatch.setattr(eng.desktop, "grab_grid", failing, raising=False)
    show(eng, CLOSED, seconds)
    monkeypatch.undo()


@pytest.fixture
def blind_eng(monkeypatch):
    """Como `eng`, com um monkeypatch próprio para a falha de tela poder ser desfeita no meio do teste."""
    for engine in harness(monkeypatch):
        monkeypatch.setattr(engine_proof, "cell_art", engine_capture.cell_art)
        yield engine


def test_engine_that_could_not_see_the_screen_ends_the_recovery(blind_eng, monkeypatch):
    """Volta sem quadro; a tela fica sem captura enquanto o jogador abre o baú e tira 7 divine. A
    primeira grade que a passiva vê já tem os itens do baú: essa leitura não prova a chegada."""
    run = back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(blind_eng, CLOSED, 1.0)
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 1.0)
    show(blind_eng, D, 0.5)
    assert_unread(blind_eng, run)


def test_two_missed_screenshots_do_not_cost_the_read(blind_eng, monkeypatch):
    run = back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(blind_eng, CLOSED, 1.0)
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 0.1)  # duas checagens da passiva (uma a cada 0,1 s): ninguém mexe no baú nisso
    show(blind_eng, CLOSED, 0.5)
    show(blind_eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def test_blind_screen_goes_to_the_capture_log(blind_eng, monkeypatch, tmp_path):
    import json

    blind_eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(blind_eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    with pytest.MonkeyPatch.context() as patch:
        _blind(blind_eng, patch, 1.0)
    lines = [json.loads(line) for line in blind_eng.capture_log_path.read_text().splitlines()]
    assert [(line.get("reason"), line.get("pending")) for line in lines if line.get("event") == "dirty"] == [
        ("screen_blind", True)]


def test_engine_loop_stalled_for_seconds_ends_the_recovery(eng, monkeypatch):
    """O laço do motor parou 5 s (disco, suspensão) com a volta pendente: dá tempo de abrir o baú,
    mexer e fechar sem o motor ver."""
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 1.0)
    eng.clock.now += 5.0
    show(eng, D, 0.5)
    assert_unread(eng, run)


def test_long_wait_with_the_engine_watching_still_recovers(eng, monkeypatch):
    run = back_from_map(eng, monkeypatch, Capture(Outcome.GRID_TIMEOUT, attempts=1))
    show(eng, CLOSED, 120.0)  # dois minutos com o inventário fechado e a passiva checando a cada 0,1 s
    show(eng, D, 0.5)
    assert run.loot == STASH and run.missing_segments == 0


def test_unproven_return_goes_to_the_capture_log_with_its_reason(eng, monkeypatch, tmp_path):
    import json

    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(eng, monkeypatch, Capture(Outcome.NO_ICONS))
    lines = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    failed = next(line for line in lines if line.get("trigger") == "return")
    assert failed["reason"] == "no_icons" and failed["seen_open"] is True and failed["quality"] == "failed"
    assert [(line.get("event"), line.get("reason"), line.get("pending")) for line in lines if line.get("event")][-1] == (
        "dirty", "capture_saw_grid", True)


# Motor reaberto com um mapa aberto: a entrada sem volta lida fica marcada (e só uma vez).
CACHE = Path(__file__).resolve().parents[1] / "data" / "cache"
PREFIX = "2026/11/23 05:08:09 123794375 2caa22f9 [DEBUG Client 34116] "
IN_MAP = ['Generating level 79 area "MapPit" with seed 240446755', "[SCENE] Set Source [Pit]",
          "[LOADING SCREEN] (Pit) Duration = 9.65118 seconds"]
IN_HIDEOUT = ['Generating level 65 area "HideoutRemidusMonastery_" with seed 1',
              "[SCENE] Set Source [Saints End Monastery Hideout]",
              "[LOADING SCREEN] (Saints End Monastery Hideout) Duration = 2.50205 seconds"]


def open_engine(tmp_path, *client_lines):
    """O `Engine` de verdade num banco temporário, com o Client.txt dizendo onde o jogo está."""
    from truediv.engine import Engine

    log = tmp_path / "Client.txt"
    log.write_text("".join(f"{PREFIX}{line}\n" for line in client_lines), encoding="utf-8")
    with ready_catalog():
        return Engine(log, CACHE, tmp_path / "live", tmp_path / "truediv.db", lambda message: None)


def play_until_the_return(engine, *, read_return: bool):
    """Base lida, entrada no MapPit e volta ao Hideout; com `read_return`, a volta foi lida e gravada."""
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)
    if read_return:
        back = {"chaos": Stack(14, 0.1)}
        read_id = engine.quality.add_read(at + timedelta(minutes=5), "volta", engine.session_id, back)
        tracker.snapshot(back, at + timedelta(minutes=5), ref=read_id)
        engine.quality.link_return(read_id, tracker.last_return)
    engine._persist()
    engine.store.close()  # o processo morre aqui: sem `quit`, a sessão não foi encerrada


def test_reopened_engine_marks_the_entry_left_without_a_return_read(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=False)  # a volta falhou e o motor caiu
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)  # reabre com o jogador no Hideout
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1 and run.loot == {}, "entrada sem prova fica não lida, não some em silêncio"
    assert engine.store.history()[0]["missing_segments"] == 1
    engine.tracker.snapshot({"chaos": Stack(30, 0.1)}, T0 + timedelta(hours=1))  # a leitura tardia é só a base
    assert run.loot == {} and run.missing_segments == 1
    engine.store.close()
    again = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)  # reabrir de novo não marca outra vez
    assert again.tracker.runs[-1].missing_segments == 1
    again.store.close()


def test_reopened_engine_keeps_an_entry_whose_return_was_read(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=True)
    engine = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 0 and run.loot == {"chaos": Stack(4, 0.1)}
    engine.store.close()


def test_reopened_engine_inside_the_same_map_marks_the_entry_only_at_the_return(tmp_path):
    play_until_the_return(open_engine(tmp_path), read_return=False)
    engine = open_engine(tmp_path, *IN_MAP)  # o jogador reentrou e ainda está dentro do mapa
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 0  # a entrada em andamento segue; a volta dela é que marca (sem base)
    engine.store.close()


def test_unproven_return_shows_its_own_reason_and_becomes_a_notice(eng, monkeypatch, tmp_path):
    """O estado e o log dizem o motivo exato (não "sem base"), e a caixa de avisos oferece a base à mão."""
    import json

    from test_engine_capture import _StatusEngine
    from truediv.notices import LOST_RETURN

    monkeypatch.setattr(engine_capture, "median_comparison", lambda store, run: None)
    clock, desktop = eng.clock, eng.desktop
    eng = _StatusEngine()  # com o `_snapshot` de verdade: state.capture e a linha da leitura no log
    eng.clock, eng.desktop = clock, desktop
    eng.capture_log_path = tmp_path / "capture_log.jsonl"
    back_from_map(eng, monkeypatch, Capture(Outcome.NO_ICONS))
    show(eng, CLOSED, 1.0)
    show(eng, D, 0.5)
    status = eng.capture_status
    assert status["phase"] == "base" and status["reason"] == "return_unproven" and not status["return_pending"]
    assert status["reason"] in LOST_RETURN
    reads = [json.loads(line) for line in eng.capture_log_path.read_text().splitlines()]
    assert [r["reason"] for r in reads if r.get("trigger") == "passive" and "quality" in r][-1] == "return_unproven"
    assert eng.tracker.runs[-1].missing_segments == 1 and eng.tracker.runs[-1].loot == {}


# Primeira abertura com os ícones ainda carregando: o que chegou depois do primeiro quadro não é a volta.
GH, GW = 262, 630
CLOSED_GRID = np.zeros((GH, GW, 3), np.uint8)


def _box(r, c):
    return round(r * GH / 5), round((r + 1) * GH / 5), round(c * GW / 12), round((c + 1) * GW / 12)


def grid(loaded=(), loading=(), numbered=(), stacks=None, covered=()):
    """Grade no tamanho real: vazias cinza e lisas; ocupadas com o fundo tingido, já com a arte
    (`loaded`) ou ainda sem ela (`loading`, como o jogo desenha logo depois de abrir). `numbered`:
    sem a arte, mas já com o número da pilha (três algarismos passam do canto que o selo ignora).
    `stacks`: {célula: algarismos} do número da pilha, com ou sem a arte. `covered`: células sob a
    caixa de um tooltip (escura, com texto, sem o fundo de ocupada)."""
    out, rng = np.full((GH, GW, 3), 20, np.uint8), np.random.default_rng(7)
    digits = {**{cell: 3 for cell in numbered}, **(stacks or {})}
    for r, c in (*loaded, *loading, *numbered):
        y0, y1, x0, x1 = _box(r, c)
        out[y0:y1, x0:x1] = (60, 20, 15)
    for r, c in loaded:
        y0, y1, x0, x1 = _box(r, c)
        out[y0 + 9:y1 - 9, x0 + 9:x1 - 9] = rng.integers(0, 255, (y1 - y0 - 18, x1 - x0 - 18, 3))
    for (r, c), count in digits.items():  # o número fica por cima da arte
        y0, _, x0, _ = _box(r, c)
        for digit in range(count):
            out[y0 + 6:y0 + 16, x0 + 7 + 9 * digit:x0 + 13 + 9 * digit] = 235
    for r, c in covered:
        y0, y1, x0, x1 = _box(r, c)
        out[y0:y1, x0:x1] = np.random.default_rng(r * 12 + c).integers(5, 70, (y1 - y0, x1 - x0, 1))
    return out


BASE_GRID = grid(loaded=[(2, 0)])  # antes do mapa: chaos 3
ARRIVING = grid(loaded=[(2, 0)], loading=[(3, 0)])  # a chegada: o divine do mapa ainda sem ícone
STASH_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0), (1, 6)])  # ctrl+clique num espelho do baú
ARRIVING_NUMBERED = grid(loaded=[(2, 0)], numbered=[(3, 0)])  # idem, com o "120" da pilha já desenhado
FULL = grid(loaded=[(2, 0), (3, 0)])
FULL_STASH = grid(loaded=[(2, 0), (3, 0), (1, 6)])
GRIDS = {id(BASE_GRID): {"chaos": Stack(3, 1.0)}, id(FULL): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0)},
         id(FULL_STASH): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0), "mirror": Stack(1, 100.0)}}


@pytest.fixture
def grid_eng(monkeypatch):
    from test_engine_capture import FakeEngine, _Clock, _Desktop

    clock = _Clock()
    monkeypatch.setattr(engine_capture.time, "monotonic", clock)
    monkeypatch.setattr(engine_capture, "inventory_is_open", lambda frame: frame is not CLOSED_GRID)
    # Os quadros com ícone por chegar não passam no teste de ícones: a célula (3,0) está sem arte.
    monkeypatch.setattr(engine_capture, "art_report", lambda frame: SimpleNamespace(
        ready=id(frame) in GRIDS, missing=() if id(frame) in GRIDS else ((3, 0),)))
    monkeypatch.setattr(engine_capture, "save_capture", lambda *args, **kwargs: None)

    class GridEngine(FakeEngine):
        def _read_grid(self, frame):
            self.reads += 1
            return None, GRIDS[id(frame)], 1.0

    engine = GridEngine()
    engine.clock, engine.desktop = clock, _Desktop()
    return engine


def _failed_return_on_the_real_grid(engine, monkeypatch):
    show(engine, BASE_GRID, 0.5)
    show(engine, CLOSED_GRID, 0.5)
    at = T0 + timedelta(minutes=10)
    engine._leave_hideout()
    for event in (AreaGenerated(at, "MapPlantation", 1), AreaLoaded(at, "MapPlantation", 1),
                  AreaGenerated(at, HIDEOUT, 1), AreaLoaded(at, HIDEOUT, 1)):
        engine.tracker.feed(event)
    monkeypatch.setattr(engine_capture, "capture_grid", lambda *args: Capture(Outcome.GRID_TIMEOUT, attempts=1))
    engine._on_arrival(HideoutArrival(42, "MapPlantation", 1), engine.desktop)
    show(engine, CLOSED_GRID, 1.0)
    return engine.tracker.runs[-1]


def test_item_that_arrives_while_icons_load_in_the_first_opening_is_not_the_return(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)  # abre o baú: a grade da chegada, um ícone ainda carregando
    show(grid_eng, STASH_LOADING, 0.1)  # tira o espelho do baú antes de a imagem parar
    show(grid_eng, FULL_STASH, 0.5)  # os ícones chegam e a grade para
    assert run.loot == {} and run.missing_segments == 1, "o espelho do baú não é loot do mapa"
    assert grid_eng.tracker.last_inventory == GRIDS[id(FULL_STASH)] and grid_eng.tracker.last_inventory_fresh


def test_item_arriving_in_an_opening_that_closed_before_any_still_frame_is_not_the_return(grid_eng, monkeypatch):
    """Os ícones ainda chegavam (nenhum quadro parado) quando o jogador tirou o espelho do baú e
    fechou. A leitura da abertura seguinte tem de bater com a primeira vista da bolsa depois da
    volta, não com o primeiro quadro dela mesma."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)  # a chegada à vista por um quadro
    show(grid_eng, STASH_LOADING, 0.1)  # o espelho entra, tudo ainda carregando
    show(grid_eng, CLOSED_GRID, 0.5)  # fecha (ou o jogo perde o foco) sem a imagem ter parado
    assert grid_eng.tracker.pending
    show(grid_eng, FULL_STASH, 0.5)  # reabre: a grade já completa, com o espelho
    assert run.loot == {} and run.missing_segments == 1, "o espelho do baú não é loot do mapa"


def test_arrival_seen_for_one_frame_and_read_in_the_next_opening_still_recovers(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.1)
    show(grid_eng, CLOSED_GRID, 0.5)
    show(grid_eng, FULL, 0.5)  # a mesma bolsa da primeira vista, agora com o ícone
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_icons_that_finish_loading_in_the_first_opening_still_recover_the_return(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING, 0.2)
    show(grid_eng, FULL, 0.5)  # só os ícones chegaram: as mesmas células ocupadas do primeiro quadro
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_icon_arriving_in_a_cell_that_already_shows_its_stack_number_still_recovers(grid_eng, monkeypatch):
    """A célula com o número da pilha não é "lisa" para o selo: antes, a chegada do ícone dela na
    primeira abertura passava por mexida e a volta legítima ficava não lida."""
    from truediv.read_quality import flat_cells

    assert (3, 0) in flat_cells(ARRIVING) and (3, 0) not in flat_cells(ARRIVING_NUMBERED)
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, ARRIVING_NUMBERED, 0.25)  # parada e ainda sem o ícone
    show(grid_eng, FULL, 0.5)
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


# O que o primeiro quadro da abertura mostrou tem de bater com a leitura: ocupação e número das pilhas.
STACK_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0)], stacks={(3, 0): 2})  # a pilha de 2 divine, sem a arte
STACK_SAME = grid(loaded=[(2, 0), (3, 0)], stacks={(3, 0): 2})
STACK_GREW = grid(loaded=[(2, 0), (3, 0)], stacks={(3, 0): 3})  # ctrl+clique num divine do baú: cai na mesma pilha
TWO_LOADING = grid(loaded=[(2, 0)], loading=[(3, 0), (3, 1)])  # caíram no mapa o divine e mais um item
TIP_ON_ITEM = grid(loaded=[(2, 0)], covered=[(3, 0), (3, 1)])  # o tooltip cobre a célula do divine
TIP_ON_EMPTY = grid(loaded=[(2, 0), (3, 0)], covered=[(0, 5), (0, 6)])  # a caixa só cobre células vazias
GRIDS.update({id(STACK_SAME): {"chaos": Stack(3, 1.0), "divine": Stack(2, 1.0)},
              id(STACK_GREW): {"chaos": Stack(3, 1.0), "divine": Stack(3, 1.0)}})
# Peças lidas com posição (o que o leitor de verdade devolve em `SnapshotResult.items`).
PIECES = {id(STACK_SAME): [(2, 0, "chaos", 3), (3, 0, "divine", 2)], id(STACK_GREW): [(2, 0, "chaos", 3), (3, 0, "divine", 3)]}


def _digits(cell_bgr) -> int:
    """Leitor de pilha das grades de teste: quantos algarismos (blocos claros) há no canto."""
    count = sum(1 for digit in range(3) if cell_bgr[6:16, 7 + 9 * digit:13 + 9 * digit].mean() > 200)
    return count or 1


@pytest.fixture
def stack_eng(grid_eng):
    """`grid_eng` com as peças da leitura (posição e item) e um leitor do número da pilha."""
    from truediv.contracts import DetectedItem, SnapshotResult

    def read(frame):
        grid_eng.reads += 1
        items = [DetectedItem(row, col, key, key, quantity, 0.99, 1.0, quantity, 0.0)
                 for row, col, key, quantity in PIECES.get(id(frame), ())]
        return SnapshotResult(items=items), GRIDS[id(frame)], 1.0

    grid_eng._read_grid = read
    grid_eng.reader = SimpleNamespace(read_quantity=_digits)
    return grid_eng


def test_stack_that_grows_while_icons_load_in_the_first_opening_is_not_the_return(stack_eng, monkeypatch, tmp_path):
    """Nenhuma célula nova: só o número da pilha muda enquanto o ícone dela chega."""
    import json

    stack_eng.capture_log_path = tmp_path / "capture_log.jsonl"
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)  # a chegada: 2 divine, o ícone ainda carregando
    show(stack_eng, STACK_GREW, 0.5)  # o divine do baú caiu na pilha antes de a grade ficar legível
    assert run.loot == {} and run.missing_segments == 1, "o divine do baú não é loot do mapa"
    lines = [json.loads(line) for line in stack_eng.capture_log_path.read_text().splitlines()]
    assert ("dirty", "stack_after_open") in [(line.get("event"), line.get("reason")) for line in lines]


def test_same_stack_number_when_its_icon_arrives_still_recovers_the_return(stack_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)
    show(stack_eng, STACK_SAME, 0.5)
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_stack_whose_number_cannot_be_read_in_the_first_frame_is_never_proven(stack_eng, monkeypatch):
    stack_eng.reader = None  # leitor sem a leitura de pilha: a célula que mudou não tem como ser provada
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_LOADING, 0.25)
    show(stack_eng, STACK_SAME, 0.5)
    assert run.loot == {} and run.missing_segments == 1


def test_first_frame_already_complete_needs_no_stack_reader(stack_eng, monkeypatch):
    stack_eng.reader = None
    run = _failed_return_on_the_real_grid(stack_eng, monkeypatch)
    show(stack_eng, STACK_SAME, 0.5)  # o primeiro quadro é o lido: nada entre os dois
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_item_stashed_while_icons_load_in_the_first_opening_is_not_a_smaller_confirmed_loot(grid_eng, monkeypatch):
    """O jogador guarda no baú um item que caiu no mapa antes de a grade ficar legível: a leitura não
    tem mais o item, e a entrada não pode fechar "lida" com o loot a menos."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TWO_LOADING, 0.25)
    show(grid_eng, FULL, 0.5)  # a célula (3, 1) esvaziou
    assert run.loot == {} and run.missing_segments == 1


def test_tooltip_over_an_item_in_the_first_frame_ends_the_recovery(grid_eng, monkeypatch):
    """A célula estava coberta no primeiro quadro: não dá para saber se o item já estava lá."""
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TIP_ON_ITEM, 0.3)
    show(grid_eng, FULL, 0.5)  # o mouse sai: a grade fica legível, com o divine onde o tooltip cobria
    assert run.loot == {} and run.missing_segments == 1


def test_tooltip_over_empty_cells_in_the_first_frame_still_recovers(grid_eng, monkeypatch):
    run = _failed_return_on_the_real_grid(grid_eng, monkeypatch)
    show(grid_eng, TIP_ON_EMPTY, 0.3)
    show(grid_eng, FULL, 0.5)  # o que a caixa cobria continua vazio: nada entrou
    assert run.loot == {"divine": Stack(2, 1.0)} and run.missing_segments == 0


def test_only_icons_arriving_between_the_first_frame_and_the_read_proves_the_arrival():
    """Grades com as artes do catálogo e o leitor de pilha de verdade."""
    import cv2
    from synthetic_grids import grids
    from test_capture import _erase_icon
    from truediv import covered_read
    from truediv.catalog import LocalCatalog
    from truediv.vision import InventoryReader

    quantity = InventoryReader(LocalCatalog(CACHE)).read_quantity
    checked = stacks = 0
    for k, (full, items) in enumerate(grids(6)):
        name = f"grade {k}"
        cells = [(r, c) for r in range(5) for c in range(12)]
        busy = [cell for cell in cells if covered_read._state(full, cell) == "tinted"]
        empty = [cell for cell in cells if covered_read._state(full, cell) == "empty"]
        assert full.shape[:2] == (GH, GW) and len(busy) >= 4 and empty
        # Itens reconhecidos de uma célula: são as pilhas que o motor confere.
        known = {(item.row, item.col) for item in items}
        loading = full
        for row, col in busy:  # todas as ocupadas ainda sem o ícone (o fundo tingido e o número já aparecem)
            loading = _erase_icon(loading, row, col)
        reason, both = covered_read.since_first(loading, full)
        assert reason is None, f"{name}: ícone chegando não é mudança ({reason})"
        assert not covered_read.stack_changes(loading, full, both & known, quantity), f"{name}: o número não mudou"
        (r, c), (er, ec) = busy[len(busy) // 2], empty[0]
        y0, y1, x0, x1 = _box(r, c)
        ey0, ey1, ex0, ex1 = _box(er, ec)
        without = full.copy()  # a mesma grade com essa célula vazia
        without[y0:y1, x0:x1] = cv2.resize(full[ey0:ey1, ex0:ex1], (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
        assert covered_read.since_first(without, full) == ("item_after_open", frozenset({(r, c)})), name
        assert covered_read.since_first(full, without) == ("item_gone_after_open", frozenset({(r, c)})), name
        tip = full.copy()  # um tooltip por cima dessa célula no primeiro quadro
        tip[y0:y1, x0:x1] = np.random.default_rng(3).integers(5, 70, (y1 - y0, x1 - x0, 1))
        assert covered_read.since_first(tip, full) == ("hidden_at_open", frozenset({(r, c)})), name
        numbers = {cell: quantity(covered_read._cell(full, *cell)) for cell in busy if cell in known}
        pair = next(((a, b) for a in numbers for b in numbers if numbers[a] != numbers[b] and min(numbers[a], numbers[b]) > 1), None)
        if pair is not None:  # duas pilhas com números diferentes: a primeira mostrava o número da outra
            a, b = pair
            ay0, ay1, ax0, ax1 = _box(*a)
            by0, by1, bx0, bx1 = _box(*b)
            other = _erase_icon(full, *b)
            grew = _erase_icon(full, *a)
            grew[ay0:ay1, ax0:ax1] = cv2.resize(other[by0:by1, bx0:bx1], (ax1 - ax0, ay1 - ay0), interpolation=cv2.INTER_NEAREST)
            assert covered_read.stack_changes(grew, full, {a}, quantity) == {a}, f"{name}: {numbers[b]} virou {numbers[a]}"
            stacks += 1
        checked += 1
    assert checked >= 3 and stacks >= 1


def _engine_at_the_return(tmp_path):
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1)):
        tracker.feed(event)
    engine._persist()
    return engine


def _read_the_return(engine):
    from truediv.contracts import SnapshotResult
    from truediv.read_quality import Assessment, Quality

    engine._snapshot(SnapshotResult(), "volta", {}, 1.0, np.full((GH, GW, 3), 20, np.uint8),
                     Assessment(Quality.COMPLETE), inventory={"chaos": Stack(14, 0.1)})


def _quantities(loot):
    return {key: stack.quantity for key, stack in loot.items()}


def _saved(tmp_path):
    """(loot, entradas marcadas, leituras ligadas ao mapa) como ficou gravado."""
    import json
    import sqlite3

    db = sqlite3.connect(tmp_path / "truediv.db")
    try:
        loot, missing = db.execute("SELECT loot_json, missing_segments FROM runs").fetchone()
        linked = db.execute("SELECT COUNT(*) FROM inventory_reads WHERE run_started_at IS NOT NULL").fetchone()[0]
        return {key: value[0] for key, value in json.loads(loot).items()}, missing, linked
    finally:
        db.close()


@pytest.mark.parametrize("dies_at", ["link", "save"])
def test_engine_killed_while_writing_a_return_leaves_nothing_of_it_and_the_entry_is_marked(tmp_path, monkeypatch, dies_at):
    """A ligação da leitura, as células não reconhecidas e o loot do mapa entram numa transação só. Se
    o processo morrer no meio, nada da volta fica gravado e a entrada volta marcada como não lida:
    nunca "lida" sem o loot, nem com o loot e sem a leitura que o explica."""
    engine = _engine_at_the_return(tmp_path)

    def killed(*args, **kwargs):
        raise KeyboardInterrupt  # o processo morre aqui

    target = engine.quality if dies_at == "link" else engine.store
    monkeypatch.setattr(target, "link_return" if dies_at == "link" else "save", killed)
    with pytest.raises(KeyboardInterrupt):
        _read_the_return(engine)
    engine.store.db.close()  # sem commit: o que estava pendente se perde, como numa queda
    assert _saved(tmp_path) == ({}, 0, 0)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = reopened.tracker.runs[-1]
    assert (run.loot, run.missing_segments) == ({}, 1)
    reopened.store.close()


def test_return_written_whole_survives_a_restart_without_a_mark(tmp_path):
    engine = _engine_at_the_return(tmp_path)
    _read_the_return(engine)
    engine.store.db.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 0, 1)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    run = reopened.tracker.runs[-1]
    assert (_quantities(run.loot), run.missing_segments) == ({"chaos": 4}, 0)
    reopened.store.close()


def test_disk_error_while_writing_the_evidence_of_a_return_marks_the_entry_once(tmp_path, monkeypatch):
    """O motor segue vivo (erro de disco só na evidência): o loot lido fica, mas a entrada não fica
    como "lida" sem a leitura gravada; reabrir não marca de novo."""
    import sqlite3

    engine = _engine_at_the_return(tmp_path)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(engine.quality, "link_return", broken)
    _read_the_return(engine)
    run = engine.tracker.runs[-1]
    assert (_quantities(run.loot), run.missing_segments) == ({"chaos": 4}, 1)
    engine.store.db.close()
    assert _saved(tmp_path) == ({"chaos": 4}, 1, 0)
    reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
    assert reopened.tracker.runs[-1].missing_segments == 1
    reopened.store.close()


def test_disk_error_on_the_evidence_of_a_return_already_without_base_does_not_mark_it_twice(tmp_path, monkeypatch):
    import sqlite3

    engine = _engine_at_the_return(tmp_path)
    engine.tracker.inventory_moved()  # a volta já não é comprovável: a leitura fecha a entrada sem loot, marcada

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(engine.quality, "link_return", broken)
    _read_the_return(engine)
    run = engine.tracker.runs[-1]
    assert (run.loot, run.missing_segments) == ({}, 1)
    engine.store.db.close()
    assert _saved(tmp_path) == ({}, 1, 0)


def test_entry_abandoned_at_the_next_map_loading_is_not_marked_again_when_the_engine_reopens(tmp_path):
    """A volta ficou sem leitura e o próximo mapa começou a carregar (a entrada já foi marcada); o
    motor caiu no loading. Ao reabrir, a conta do que falta marcar dá zero."""
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1),
                  AreaGenerated(at + timedelta(minutes=6), "MapIceCave", 9)):
        tracker.feed(event)
    assert tracker.runs[-1].missing_segments == 1
    engine._persist()
    engine.store.close()
    for _ in range(2):
        reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
        assert reopened.tracker.runs[-1].missing_segments == 1
        reopened.store.close()


def test_reopen_marks_only_the_entry_in_progress_of_a_map_that_already_has_a_marked_entry(tmp_path):
    engine = open_engine(tmp_path)
    tracker, at = engine.tracker, T0 + timedelta(minutes=10)
    tracker.snapshot({"chaos": Stack(10, 0.1)}, T0)
    for event in (AreaGenerated(at, "MapPit", 240446755), AreaLoaded(at, "MapPit", 240446755),
                  AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1),
                  AreaGenerated(at + timedelta(minutes=6), "MapPit", 240446755),  # a volta 1 ficou sem leitura: marcada
                  AreaLoaded(at + timedelta(minutes=6), "MapPit", 240446755)):  # entrada 2 em andamento
        tracker.feed(event)
    assert (tracker.runs[-1].entries, tracker.runs[-1].missing_segments) == (2, 1)
    engine._persist()
    engine.store.close()  # o motor cai com o jogador dentro do mapa
    for _ in range(2):  # reabre com o jogador já no Hideout: só a entrada 2 ganha a marca, uma vez
        reopened = open_engine(tmp_path, *IN_MAP, *IN_HIDEOUT)
        assert (reopened.tracker.runs[-1].entries, reopened.tracker.runs[-1].missing_segments) == (2, 2)
        reopened.store.close()
