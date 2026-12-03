"""A tela com o banco travado nunca mostra um mapa, um selo ou uma taxa mais firme que o banco quando ele libera.

O oráculo é o que está no banco depois de soltar a trava: cada cena roda com a trava, guarda o estado que a memória
mostra, solta, e compara com o estado que o banco dá. Comparam-se a lista, o selo, as taxas da sessão e as dos períodos.
"""

import copy
from datetime import timedelta
import sqlite3

import numpy as np
import pytest

from test_db_locked import GH, GW, Lock, states, watched
from test_engine_capture import HIDEOUT, T0
from test_late_read import open_engine
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.league import BY_PLAYER, Choice
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.quality_store import CellStatus
from truediv.read_quality import Assessment, Quality
from truediv.runs import Run, Stack

RANK = {"firm": 2, "approx": 1, "unknown": 0, None: 0}
SPOTS = [(2, 3), (2, 5), (3, 7)]
COMPLETE = Assessment(Quality.COMPLETE)
# quando o banco trava; "saved": entre gravar a volta e calcular a revelação; "blink": trava e solta antes da volta,
# e trava de novo na tela
WHEN = ["entry", "return", "saved", "screen", "blink"]
KEPT = ["fresh", "old", "other", "absent"]  # o último estado completo que a tela tem
LABEL = ["none", "dismissed", "undone"]


def seen_frame(cells):
    """A grade da volta com `cells` células ocupadas que o leitor não reconhece."""
    frame, items = np.full((GH, GW, 3), 20, np.uint8), []
    for row, col in SPOTS[:cells]:
        y, x = round(row * GH / 5), round(col * GW / 12)
        frame[y:y + GH // 5, x:x + GW // 12] = np.random.default_rng(row * 7 + col).integers(
            0, 255, (GH // 5, GW // 12, 3), np.uint8)
        items.append(DetectedItem(row, col, None, None, 1, 0.3, 0, 0, 0))
    return frame, SnapshotResult(items=items)


def events(at):
    return (AreaGenerated(at, "MapPit", 7), AreaLoaded(at, "MapPit", 7),
            AreaGenerated(at + timedelta(minutes=5), HIDEOUT, 1), AreaLoaded(at + timedelta(minutes=5), HIDEOUT, 1))


class Scene:
    """O motor com a base lida, um mapa e a volta, e a trava que entra no momento pedido."""

    def __init__(self, folder, when, cells, kept, label="none"):
        self.folder, self.when, self.cells = folder, when, cells
        self.engine, self.lock = watched(open_engine(folder)), None
        self.engine.league.choice = Choice("Standard", BY_PLAYER)
        self.engine.publish(force=True)
        self.kept, self.before = kept, self.engine._last_state  # o estado de antes do mapa
        at = T0 + timedelta(minutes=10)
        if when == "entry":
            self.hold()
        self.snap(SnapshotResult(), "passiva", 10, np.full((GH, GW, 3), 20, np.uint8))
        if when == "blink":
            self.hold()
            self.go(at, events(at)[:2])
            self.release()
            self.go(at, events(at)[2:])
        else:
            self.go(at, events(at))
        frame, result = seen_frame(cells)
        if when == "return":
            self.hold()
        if when in ("screen", "blink"):
            self.hold_at("publish")
        elif when == "saved":
            self.hold_at("_revelation")
        self.snap(result, "volta", 12, frame)
        if label != "none":
            self.label(label)

    def hold(self):
        if self.lock is None:
            self.lock = Lock(self.folder)

    def release(self):
        if self.lock is not None:
            self.lock.release()
            self.lock = None
            self.engine.now += 60

    def hold_at(self, name):
        """O banco trava na primeira chamada de `name` (a volta já gravada)."""
        real = getattr(self.engine, name)

        def held(*args, **kw):
            delattr(self.engine, name)  # só a primeira
            self.hold()
            return real(*args, **kw)

        setattr(self.engine, name, held)

    def go(self, at, found):
        for event in found:
            self.engine.tracker.feed(event)

    def snap(self, result, source, count, frame):
        self.engine._snapshot(result, source, {}, 1.0, frame, COMPLETE, inventory={"divine": Stack(count, 1.0)})

    def label(self, how):
        """Depois de a volta gravar: o jogador descarta a célula (e, em "undone", desfaz) e o banco trava em seguida."""
        store = self.engine.quality
        self.release()
        for cell in store.cells(self.key):
            store.dismiss_cell(cell["id"], T0)
            if how == "undone":
                store.counts()  # a tela leu o descarte antes do desfazer
                store.restore_cell(cell["id"], CellStatus.DISMISSED.value, T0)
        self.hold()

    @property
    def key(self):
        run = self.engine.tracker.runs[-1]
        return run.started_at.isoformat(), run.seed

    def shown(self):
        self.engine.publish(force=True)
        return states(self.engine)[-1]

    def keep(self):
        """O último estado completo que a tela tem quando o banco trava: o de agora, o de antes do mapa, o de outra
        sessão ou nenhum (o banco nunca respondeu)."""
        firm = {**(self.before["confidence"] or {"reasons": [], "maps": {}}), "level": "firm"}
        stats = self.before["stats"]
        other = {**stats, "session": {**stats["session"], "rate_level": "firm",
                                      "coverage": {**stats["session"]["coverage"], "counted": 9}},
                 "periods": {name: firmest(group) for name, group in stats["periods"].items()}}
        self.engine._last_state = {
            "fresh": self.engine._last_state, "old": self.before, "absent": None,
            "other": {**self.before, "session_info": {**self.before["session_info"], "id": 999}, "confidence": firm, "stats": other},
        }[self.kept]

    def both(self):
        """O que a memória mostra com a trava, e o que o banco dá depois dela."""
        self.hold()
        self.keep()
        self.engine._db_quiet_until = self.engine.now + 5
        memory = self.shown()
        self.release()
        self.engine._persist_waiting()
        return memory, self.shown()


def firmer(memory, free):
    """O que a memória mostrou mais firme que o banco livre."""
    found = []
    banked = {(r["started_at"], r["seed"]): r for r in free["runs"]}
    for run in memory["runs"]:
        real = banked.get((run["started_at"], run["seed"]))
        if real is None:
            continue
        if RANK[run["confidence"]["level"]] > RANK[real["confidence"]["level"]]:
            found.append(f"lista {run['confidence']['level']} x {real['confidence']['level']}")
        if run["unknown_pending"] < real["unknown_pending"]:
            found.append(f"células {run['unknown_pending']} x {real['unknown_pending']}")
    seals = [(state["confidence"] or {}).get("level") for state in (memory, free)]
    if RANK[seals[0]] > RANK[seals[1]]:
        found.append(f"selo {seals[0]} x {seals[1]}")
    for name in ("session", "stats"):
        ours, real = (memory["session"], free["session"]) if name == "session" else \
            (memory["stats"]["session"], free["stats"]["session"])
        found += rates_firmer(f"taxa {name}", ours, real)
    for period, group in memory["stats"]["periods"].items():
        found += periods_firmer(period, group, free["stats"]["periods"].get(period, {}))
    return found


def rates_firmer(name, ours, real):
    out = []
    if RANK[ours["rate_level"]] > RANK[real["rate_level"]]:
        out.append(f"{name} {ours['rate_level']} x {real['rate_level']}")
    if (ours.get("coverage") or {}).get("counted", 0) > (real.get("coverage") or {}).get("counted", 0):
        out.append(f"{name} conta {ours['coverage']['counted']} x {real['coverage']['counted']}")
    return out


def firmest(node):
    """O mesmo período com toda taxa como firme."""
    if isinstance(node, dict):
        return {key: "firm" if key == "rate_level" and value is not None else firmest(value) for key, value in node.items()}
    return [firmest(value) for value in node] if isinstance(node, (list, tuple)) else node


def levels_in(node):
    """Toda marca de taxa dentro de um período, na ordem."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "rate_level":
                yield value
            else:
                yield from levels_in(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from levels_in(value)


def periods_firmer(period, ours, real):
    worst, true = list(levels_in(ours)), list(levels_in(real))
    return [f"período {period} {a} x {b}" for a, b in zip(worst, true) if RANK[a] > RANK[b]] if len(worst) == len(true) else []


@pytest.mark.parametrize("label", LABEL)
@pytest.mark.parametrize("kept", KEPT)
@pytest.mark.parametrize("cells", [0, 1, 3])
@pytest.mark.parametrize("when", WHEN)
def test_memory_is_never_firmer_than_the_database(tmp_path, when, cells, kept, label):
    scene = Scene(tmp_path, when, cells, kept, label)
    try:
        memory, free = scene.both()
        assert memory["db_busy"] and firmer(memory, free) == []
    finally:
        scene.release()
        scene.engine.store.close()


@pytest.mark.parametrize("stage", ["base", "waiting", "read"])
@pytest.mark.parametrize("cells", [0, 1, 3])
def test_free_database_and_memory_show_the_same_levels(tmp_path, cells, stage):
    """Com o banco livre e nada por ler, a memória (antes da captura da volta) mostra o mesmo que a tela do banco."""
    engine = watched(open_engine(tmp_path))
    engine.league.choice = Choice("Standard", BY_PLAYER)
    at = T0 + timedelta(minutes=10)
    frame, result = seen_frame(cells)
    snap = lambda found, source, count, grid: engine._snapshot(found, source, {}, 1.0, grid, COMPLETE,  # noqa: E731
                                                               inventory={"divine": Stack(count, 1.0)})
    snap(SnapshotResult(), "passiva", 10, np.full((GH, GW, 3), 20, np.uint8))
    for event in events(at)[:2 if stage == "base" else 4]:
        engine.tracker.feed(event)
    if stage == "read":
        snap(result, "volta", 12, frame)
    engine.publish(force=True)
    real = states(engine)[-1]
    engine.publish_memory()
    memory = states(engine)[-1]
    level = lambda state: ([(r["confidence"]["level"], r["unknown_pending"]) for r in state["runs"]],  # noqa: E731
                           state["confidence"], state["stats"])
    assert level(memory) == level(real)
    engine.store.close()


def test_receipt_and_csv_are_refused_while_the_database_is_locked(tmp_path):
    scene = Scene(tmp_path, "screen", 1, "fresh")
    sent = len(scene.engine.sent)
    with pytest.raises(sqlite3.OperationalError):
        scene.engine._receipt_command("session_csv", {})
    assert not [m for m in scene.engine.sent[sent:] if m.get("type") in ("session_csv", "session_receipt", "receipt")]
    scene.release()
    scene.engine.store.close()


def test_what_the_memory_knows_is_not_trusted_after_a_write_it_has_not_read(tmp_path):
    engine = watched(open_engine(tmp_path))
    engine.publish(force=True)
    assert engine._known()[2] is True
    engine.quality._changed()  # alguma gravação mudou o banco e nada o releu
    assert engine._known()[2] is False
    engine.quality.counts()
    engine.quality.manual_bases()
    assert engine._known()[2] is True
    engine._last_state = {**engine._last_state, "session_info": {**engine._last_state["session_info"], "id": 999}}
    assert engine._known()[1:] == (False, False)
    engine.store.close()


class Watched(set):
    """Conta as consultas e as cópias por operador: um conjunto posto no lugar dele deixa de ser consultado."""

    asked = copied = 0

    def __contains__(self, key):
        self.asked += 1
        return super().__contains__(key)

    def __or__(self, other):
        self.copied += 1
        return super().__or__(other)


def many_maps(engine, count):
    for seed in range(count):
        at = T0 + timedelta(minutes=10 * seed)
        engine.tracker.runs.append(Run(seed + 1, "MapPit", seed, at, at + timedelta(minutes=5), map_seconds=300.0,
                                       league="Standard", league_confirmed=True, loot={"divine": Stack(2, 1.0)}))


@pytest.mark.parametrize("blind", [False, True])
@pytest.mark.parametrize("count", [40, 160])
def test_memory_totals_do_not_copy_the_firm_maps_for_each_map(tmp_path, count, blind):
    """Antes de toda captura: um conjunto só, consultado uma vez por mapa, sem copiá-lo a cada um."""
    engine = watched(open_engine(tmp_path))
    engine.league.choice = Choice("Standard", BY_PLAYER)
    many_maps(engine, count)
    firm = Watched()
    seal = engine._memory_totals([], {}, False, blind, firm)["confidence"]
    assert (firm.asked, firm.copied) == (count, 0)
    assert seal["maps"] == {"firm": 0 if blind else count, "approx": count if blind else 0, "unknown": 0}
    engine.store.close()


@pytest.mark.parametrize("blind", [False, True])
def test_memory_totals_keep_their_inputs_and_cache_only_trusted_marks(tmp_path, blind):
    """A memória preserva os dados que recebeu e só guarda as marcas refeitas com contagens atuais."""
    engine = watched(open_engine(tmp_path))
    engine.league.choice = Choice("Standard", BY_PLAYER)
    many_maps(engine, 40)
    listed = engine._memory_runs(T0)["runs"]
    part = engine._confidence(engine.payloads.run(engine.tracker.runs[0], 0.0, False), set(), {})
    assert part["level"] == "firm" and len(listed) == 30
    engine._confidence_cache = {1: (None, part)}
    firm = {(listed[0]["started_at"], listed[0]["seed"])}
    given = (firm, listed, {})
    before = copy.deepcopy(given)
    cached = copy.deepcopy(engine._confidence_cache)
    engine._memory_totals(listed, given[2], True, blind, firm)
    assert given == before
    assert part == cached[1][1]
    if blind:
        assert engine._confidence_cache == cached
    else:
        assert len(engine._confidence_cache) == 10
        assert engine._confidence_cache[1][1] == part
    engine.store.close()
