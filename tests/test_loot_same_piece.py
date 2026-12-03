"""F3 da auditoria de 28/11: o mesmo único parado na bolsa, lido com outra chave na volta, não é loot.

O leitor dá `unique_unidentified` ou `unique:<nome>` pela confiança da leitura, e um drop encostado ou o
cursor mudam o recorte entre a base e a volta. Pela chave, a troca virava loot (40 Div num mapa sem drop, na
reprodução do caso). O diff casa as peças pelo contorno (ou pela posição, se o contorno mudou) antes da chave.
"""

import numpy as np

from test_late_read import GH, GW, open_engine
from test_runs import HIDEOUT, at, go
from truediv import base_choice
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY as UNID, SnapshotResult
from truediv.grid_shapes import Footprint
from truediv.loot_diff import Spot, held
from truediv.read_quality import Assessment, Quality
from truediv.runs import RunTracker, Stack

MAGE = "unique:Mageblood"
HEAD = "unique:Headhunter"
P = frozenset({(0, 0), (1, 0)})  # belt 1x2 no canto: linha 0-1, coluna 0
Q = frozenset({(0, 5), (1, 5), (2, 5)})  # outra peça, longe de P


def _unique(qty=1, value=0.0):
    return Stack(qty, value)


def _map_and_back(t, seed=7, start=0):
    go(t, "MapPit", seed, start, start + 2)
    go(t, *HIDEOUT, start + 60, start + 62)


def test_unidentified_in_base_named_in_the_return_is_not_loot():
    """base com o único sem nome, volta com o nome, nenhum drop."""
    t = RunTracker()
    t.snapshot({UNID: _unique(), "chaos": Stack(10, 0.1)}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    loot = t.snapshot({MAGE: _unique(value=40.0), "chaos": Stack(10, 0.1)}, at(63), spots=(Spot(P, MAGE),))
    assert loot == {}
    assert t.current.loot == {} and t.current.profit_divine == 0.0 and t.current.missing_segments == 0


def test_named_in_base_unidentified_in_the_return_is_not_a_unique_to_confirm():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({UNID: _unique()}, at(63), spots=(Spot(P, UNID),)) == {}
    assert UNID not in t.current.loot


def test_two_different_names_in_the_same_place_are_the_same_piece():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({HEAD: _unique(value=20.0)}, at(63), spots=(Spot(P, HEAD),)) == {}


def test_flip_in_one_place_and_a_real_drop_in_another_counts_only_the_drop():
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    back = {MAGE: _unique(2, 40.0)}  # o mesmo Mageblood lido com nome em P e um Mageblood novo em Q
    assert t.snapshot(back, at(63), spots=(Spot(P, MAGE), Spot(Q, MAGE))) == {MAGE: Stack(1, 40.0)}


def test_flip_plus_a_new_unidentified_drop_counts_the_new_one():
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    back = {UNID: _unique(2)}  # P sem nome agora e um único novo sem nome em Q
    assert t.snapshot(back, at(63), spots=(Spot(P, UNID), Spot(Q, UNID))) == {UNID: Stack(1, 0.0)}


def test_unique_in_a_place_with_no_piece_in_the_base_is_still_loot():
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    back = {UNID: _unique(), MAGE: _unique(value=40.0)}
    assert t.snapshot(back, at(63), spots=(Spot(P, UNID), Spot(Q, MAGE))) == {MAGE: Stack(1, 40.0)}


def test_same_corner_with_a_different_outline_is_the_same_piece():
    """Drop encostado muda o contorno lido; o canto de cima à esquerda continua o mesmo."""
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    wider = P | {(0, 1), (1, 1)}
    assert t.snapshot({MAGE: _unique(value=40.0)}, at(63), spots=(Spot(wider, MAGE),)) == {}


def test_moved_piece_keeps_the_key_diff():
    """Peça que mudou de lugar não casa: sem contorno em comum, vale o diff pela chave (limite conhecido)."""
    t = RunTracker()
    t.snapshot({UNID: _unique()}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    assert t.snapshot({MAGE: _unique(value=40.0)}, at(63), spots=(Spot(Q, MAGE),)) == {MAGE: Stack(1, 40.0)}


def test_moved_unique_with_another_dropped_in_its_place_counts_the_new_drop():
    """Revisão do cálculo de loot: o Mageblood da base sai de P para Q e uma Astramentis cai em P. O Mageblood não sumiu
    (a chave dele não perdeu unidade), então P não é a mesma peça: o loot é a Astramentis, sem os 37,5 div
    inventados de casar as duas."""
    astra = "unique:Astramentis"
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    back = {astra: _unique(value=2.5), MAGE: _unique(value=40.0)}
    assert t.snapshot(back, at(63), spots=(Spot(P, astra), Spot(Q, MAGE))) == {astra: Stack(1, 2.5)}
    assert t.current.profit_divine == 2.5


def test_unique_that_left_with_another_dropped_in_its_place_is_an_accepted_undercount():
    """Limite aceito, para menos: o Mageblood saiu da bolsa e uma Astramentis caiu exatamente no lugar dele.
    O diff por chave não distingue isso de uma leitura que trocou de nome: a Astramentis não conta."""
    astra = "unique:Astramentis"
    t = RunTracker()
    t.snapshot({MAGE: _unique(value=40.0)}, at(-5), spots=(Spot(P, MAGE),))
    _map_and_back(t)
    assert t.snapshot({astra: _unique(value=2.5)}, at(63), spots=(Spot(P, astra),)) == {}


def test_without_outlines_the_diff_is_by_key_as_before():
    base, back = {UNID: _unique()}, {MAGE: _unique(value=40.0)}
    assert held(base, (), back, (Spot(P, MAGE),)) == (base, back)
    assert held(base, (Spot(P, UNID),), back, ()) == (base, back)


def test_piece_named_by_the_player_between_two_entries_adds_nothing_on_the_second():
    """Entrada 1 traz o único sem nome; o jogador escolhe o nome na dashboard (a troca no loot do mapa);
    na volta da entrada 2 o leitor nomeia a mesma peça parada: o mapa continua com um Mageblood só."""
    t = RunTracker()
    t.snapshot({"chaos": Stack(10, 0.1)}, at(-5), spots=())
    _map_and_back(t)
    assert t.snapshot({"chaos": Stack(10, 0.1), UNID: _unique()}, at(63), spots=(Spot(P, UNID),)) == {UNID: _unique()}
    run = t.current
    run.loot = base_choice.swap_entry_loot(run.loot, {UNID: _unique()}, {MAGE: Stack(1, 40.0)})  # o nome escolhido
    _map_and_back(t, start=100)  # reentrada no mesmo mapa
    assert t.snapshot({"chaos": Stack(10, 0.1), MAGE: _unique(value=40.0)}, at(163), spots=(Spot(P, MAGE),)) == {}
    assert run.entries == 2 and run.loot == {MAGE: Stack(1, 40.0)}
    _map_and_back(t, seed=9, start=200)  # o próximo mapa também não ganha o Mageblood
    assert t.snapshot({"chaos": Stack(10, 0.1), MAGE: _unique(value=40.0)}, at(263), spots=(Spot(P, MAGE),)) == {}
    assert t.current.seed == 9 and t.current.loot == {}


def test_return_through_the_engine_sends_the_outlines_of_the_read(tmp_path):
    """No motor de verdade: `_last_value_items` da leitura vira o contorno de cada único (Footprint é
    coluna, linha, largura, altura)."""
    engine = open_engine(tmp_path)
    frame = np.full((GH, GW, 3), 20, np.uint8)
    belt = Footprint(0, 0, 1, 2)

    def read(source, extras, key):
        engine._last_value_items = ((belt, key, 1),)
        engine._snapshot(SnapshotResult(), source, extras, 1.0, frame, Assessment(Quality.COMPLETE))

    read("passiva", {UNID: _unique(), "chaos": Stack(10, 0.1)}, UNID)
    go(engine.tracker, "MapPit", 7, 0, 2)
    go(engine.tracker, *HIDEOUT, 60, 62)
    read("volta", {MAGE: _unique(value=40.0), "chaos": Stack(10, 0.1)}, MAGE)
    run = engine.tracker.runs[-1]
    assert MAGE not in run.loot and run.missing_segments == 0
    assert engine.store.history()[0]["loot_divine"] == 0.0
    engine.store.close()


def test_consumed_does_not_list_a_unique_that_only_changed_key():
    t = RunTracker()
    t.snapshot({UNID: _unique(), "exalted": Stack(4, 0.002)}, at(-5), spots=(Spot(P, UNID),))
    _map_and_back(t)
    t.snapshot({MAGE: _unique(value=40.0), "exalted": Stack(4, 0.002)}, at(63), spots=(Spot(P, MAGE),))
    t.snapshot({UNID: _unique(), "exalted": Stack(1, 0.002)}, at(70), spots=(Spot(P, UNID),))
    go(t, "MapIceCave", 9, 100, 102)
    assert t.current.consumed == {"exalted": Stack(3, 0.002)}
