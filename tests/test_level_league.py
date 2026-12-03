"""O selo da lista e o nível das taxas dizem o mesmo da liga de um mapa (truediv/league_open.py): sem liga, de antes da W7,
sem confirmar, e quando a data de "desde quando se joga sem liga" muda ou ainda não foi gravada."""

from datetime import timedelta, timezone

import pytest

from history_world import NOW, World, freeze
from test_league import ALDUR, LeagueEngine
from test_engine_resilience import _engine
from test_league_first_open import server, unchosen  # noqa: F401 - fixtures do PC sem liga escolhida
from test_rate_rule import LEAGUE, add, free, mapa, priced
from truediv import history_cache
from truediv.costs import CostLine, RunCost
from truediv.quotes import Stack
from truediv.run_level import LEVEL, LiveLevels, live_level

TYPED = RunCost("profile", [CostLine("Taxa", 1, 0.5, None, "manual")], "Farm", 1)
# O que o mapa tem, o nível dele se a liga é certa, e se o loot inteiro tem a procedência gravada (sem liga, isso prova que
# o mapa é de depois do registro dela).
LOOTS = {
    "loot vazio": ({}, {}, "firm", False), "só custo digitado": ({}, {"cost": TYPED}, "firm", False),
    "com procedência": ({"a": priced(3)}, {}, "firm", True), "sem procedência": ({"a": Stack(3, 0.5)}, {}, "firm", False),
    "só um único nomeado depois": ({"a": Stack(10, 0.05), "unique:Foo": priced(1, 40.0)}, {}, "firm", False),
    "tudo marcado que não foi drop": ({"a": priced(3)}, {"excluded": ["a"]}, "firm", True),
    "a pilha velha não foi drop": ({"a": priced(3), "b": Stack(3, 0.5)}, {"excluded": ["b"]}, "firm", False),
    "metade sem preço": ({"a": priced(3), "b": free()}, {}, "approx", True),
    "tudo sem preço": ({"a": free()}, {}, "unknown", True),
    "base velha": ({"a": priced(3)}, {"stale_baseline_entries": [1]}, "approx", True),
    "sem leitura": ({"a": priced(3)}, {"missing_segments": 1}, "unknown", True),
}
LEAGUES = {"sem liga": (None, False), "confirmada": (LEAGUE, True), "não confirmada": (LEAGUE, False),
           "sem liga e confirmada": (None, True), "liga vazia": ("", False)}


@pytest.fixture
def world(tmp_path, monkeypatch):
    freeze(monkeypatch)
    built = World(_engine(tmp_path))
    yield built
    built.engine.store.close()


def build(world: World) -> tuple[int, dict]:
    """Uma sessão com um mapa de cada tipo em cada situação de liga; {seed: (mapa, nível sem a dúvida da liga, prova)}."""
    session, made = world.session("A"), {}
    for league, confirmed in LEAGUES.values():
        for loot, extra, level, proof in LOOTS.values():
            run = add(world, session, loot, league=league, league_confirmed=confirmed, **extra)
            made[run.seed] = (run, level, proof)
    return session, made


def expect(made: dict, since) -> dict[int, str]:
    """A regra, à mão: a dúvida é a liga sem confirmar ou, sem liga, o mapa de quando já se jogava sem escolher uma, pela data
    ou pelo loot inteiro com procedência. Ela tira o mapa dos firmes."""
    def doubt(run, proof) -> bool:
        return not run.league_confirmed if run.league else proof or (since is not None and run.started_at >= since)

    return {seed: "approx" if level == "firm" and doubt(run, proof) else level for seed, (run, level, proof) in made.items()}


def assert_agree(world: World, session: int, made: dict, since) -> None:
    expected = expect(made, since)
    world.activate(session)
    world.engine.stats.invalidate()
    tracker, db = world.engine.tracker, world.engine.store.db
    found = {
        "lista": {run["seed"]: run["confidence"]["level"] for run in world.history(session)["runs"]},
        "banco": dict(db.execute(f"SELECT seed, {LEVEL} FROM runs")),
        "tracker": {run.seed: tracker.levels.of(run, unread=run.missing_segments > 0) for run in tracker.runs},
        "mapa lido agora": {run.seed: live_level(db, run) for run in tracker.runs},
    }
    for where, levels in found.items():
        assert levels == expected, where
    shown = state(world)  # o overlay só traz os últimos mapas, e o selo da sessão é o de todos
    assert {run["seed"]: run["confidence"]["level"] for run in shown["runs"]}.items() <= expected.items()
    counts = [list(expected.values()).count(level) for level in ("firm", "approx", "unknown")]
    for mark in (shown["confidence"], world.history(session)["totals"]["confidence"]):
        assert [mark["maps"][level] for level in ("firm", "approx", "unknown")] == counts


def state(world: World) -> dict:
    world.engine.publish(force=True)
    return world.engine.emitted[-1]


def test_seal_and_rates_agree_on_the_league_of_every_map(world):
    """Desde quando: nunca, no futuro, desde o último mapa, um segundo depois de um do meio, desde ele e de antes de todos
    (a data só anda para trás: é o relógio atrasado que a muda com o motor aberto)."""
    session, made = build(world)
    starts = sorted(run.started_at for run, *_ in made.values())
    middle = starts[len(starts) // 2]
    assert_agree(world, session, made, None)
    for since in (NOW + timedelta(days=1), starts[-1], middle + timedelta(seconds=1), middle, starts[0] - timedelta(days=1)):
        world.without_league_since(since)
        assert_agree(world, session, made, since)
    world.without_league_since(middle)  # o relógio voltou ao certo: vale a mais antiga
    assert_agree(world, session, made, starts[0] - timedelta(days=1))


def test_seal_and_rates_agree_outside_the_list_too(world, monkeypatch):
    monkeypatch.setattr(history_cache, "HISTORY_LIMIT", 3)
    session, made = build(world)
    for since in (None, sorted(run.started_at for run, *_ in made.values())[20]):
        if since is not None:
            world.without_league_since(since)
        expected = list(expect(made, since).values())
        page = world.history(session)
        assert len(page["runs"]) == 3 and page["totals"]["confidence"]["maps"] == {
            level: expected.count(level) for level in ("firm", "approx", "unknown")}
        overall = world.send(cmd="stats", session=session, league="unknown")["periods"]["all"]["overall"]
        counted = [level for (run, *_), level in zip(made.values(), expected) if run.league is None and level != "unknown"]
        assert (overall["runs"], overall["rate_level"]) == (len(counted), "approx" if "approx" in counted else "firm")


def test_statistics_are_redone_when_the_date_changes(world):
    session = world.session("A")
    run = add(world, session, {"a": Stack(3, 1.0)}, league=None, league_confirmed=False)
    for expected in ("firm", "approx"):
        overall = world.send(cmd="stats", session=session, league="unknown")["periods"]["all"]["overall"]
        assert (overall["runs"], overall["rate_level"]) == (1, expected)
        world.without_league_since(run.started_at)


def test_seal_and_rates_agree_before_the_date_is_saved(world):
    """O banco recusou gravar a data: o motor sabe dela, e o selo e as taxas também."""
    session, made = build(world)
    middle = sorted(run.started_at for run, *_ in made.values())[7]
    world.engine.store.db.execute("PRAGMA query_only = ON")
    world.without_league_since(middle)
    world.engine.store.db.execute("PRAGMA query_only = OFF")
    assert world.engine.store.setting("league_open_since") is None
    assert_agree(world, session, made, middle)


@pytest.mark.parametrize("saved", ["ontem", "", "2026-13-40", "7", b"\xff\xfe", b"2026-11-01\xff10:00:00-03:00"])
def test_date_that_does_not_read_marks_nothing(world, saved):
    session, made = build(world)
    world.engine.store.db.execute("INSERT INTO settings VALUES ('league_open_since', CAST(? AS TEXT))", (saved,))
    world.engine.store.db.commit()
    assert_agree(world, session, made, None)


def test_date_saved_in_another_time_zone_is_the_same_instant(world):
    session, made = build(world)
    middle = sorted(run.started_at for run, *_ in made.values())[20]
    world.without_league_since(middle.astimezone(timezone(timedelta(hours=9))))
    assert_agree(world, session, made, middle)


def test_rates_without_the_engine_use_the_date_that_is_saved(world):
    """Banco aberto sem o `LeagueDesk`: vale o gravado, também no mapa lido agora."""
    session, made = build(world)
    middle = sorted(run.started_at for run, *_ in made.values())[12]
    world.without_league_since(middle)
    db = world.engine.store.db
    db.level.open_since = lambda: None
    expected = expect(made, middle)
    assert dict(db.execute(f"SELECT seed, {LEVEL} FROM runs")) == expected
    assert {seed: live_level(db, run) for seed, (run, *_) in made.items()} == expected


def test_choosing_the_league_later_does_not_make_firm_what_was_made_without_one(world):
    session, made = build(world)
    middle = sorted(run.started_at for run, *_ in made.values())[20]
    world.without_league_since(middle)
    for choice in (LEAGUE, "Forbidden Rites"):
        world.engine.store.set_setting("league", choice)
        world.engine.store.set_setting("league_chosen_by", "player")
        assert_agree(world, session, made, middle)
    other = world.session("B")  # trocar de sessão não perde a marca
    world.activate(other)
    assert_agree(world, session, made, middle)


def everywhere(engine) -> dict[int, set[str]]:
    """seed → todo nível com que o mapa aparece: na lista, no banco (as taxas), no tracker, no overlay e no mapa lido agora."""
    db, tracker = engine.store.db, engine.tracker
    found = {}
    for where in ({run["seed"]: run["confidence"]["level"] for run in engine.send(cmd="history", range="all", session="all")[0]["runs"]},
                  dict(db.execute(f"SELECT seed, {LEVEL} FROM runs")),
                  {run.seed: str(tracker.levels.of(run, unread=run.missing_segments > 0)) for run in tracker.runs},
                  {run.seed: str(live_level(db, run)) for run in tracker.runs},
                  {run.seed: engine._with_quality(engine.payloads.run(run, 0.0, run is tracker.current))["confidence"]["level"]
                   for run in tracker.runs}):
        for seed, level in where.items():
            found.setdefault(seed, set()).add(level)
    return found


def test_no_map_made_without_a_league_is_ever_firm_anywhere(unchosen, tmp_path):  # noqa: F811
    """Decisão do usuário. Mapas jogados de verdade num PC sem liga escolhida, com tudo cotado (só Divines), loot vazio, só
    custo digitado, "não foi drop" e pilha sem procedência: nunca firmes, nem depois de escolher a liga, trocar de sessão,
    reabrir o app, atrasar o relógio ou o banco recusar a data. Os feitos com liga confirmada são, para o teste valer."""
    engine = unchosen
    made = set()

    def play(before, after):
        seed = len(made) + 1
        engine.play(seed, {"divine": before}, {"divine": after})
        made.add(seed)
        return engine.tracker.runs[-1]

    def check(firm=()):
        engine.stats.invalidate()
        found = everywhere(engine)
        assert found.keys() == made | ({*firm, 101} if firm else set())  # o 101 é o que fechou o 100
        assert all("firm" not in found[seed] for seed in made), found
        assert all(found[seed] == {"firm"} for seed in firm), found

    engine.store.db.execute("PRAGMA query_only = ON")  # o banco recusa a data na hora do primeiro mapa
    engine.league.tag()
    engine.store.db.execute("PRAGMA query_only = OFF")
    assert engine.store.setting("league_open_since") is None
    play(3, 3)  # loot vazio
    check()
    engine.tracker.pricing = lambda: TYPED
    play(3, 3)
    engine.tracker.pricing = lambda: None
    play(3, 5)
    run = play(5, 8)
    engine.send(cmd="loot_exclude", started_at=run.started_at.isoformat(), seed=run.seed, item_id="divine")
    run = play(8, 9)
    run.loot = {"divine": Stack(1, 1.0)}  # a volta resolvida pela passiva: pilha sem procedência
    engine._persist()
    check()
    engine.clock -= timedelta(days=400)
    play(9, 10)
    engine.clock += timedelta(days=400)
    check()
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(in_map=False)
    engine.play(100, {"divine": 10}, {"divine": 12})
    engine.play(101, {"divine": 12}, {"divine": 13})
    check(firm=[100])
    engine.send(cmd="session_new")
    check(firm=[100])
    engine.send(cmd="session_activate", id=1)
    check(firm=[100])
    engine._persist()
    engine.store.close()
    engine = LeagueEngine(tmp_path)  # o app reaberto
    check(firm=[100])


# O cache do nível no tracker: cada coisa de que ele sai o refaz
def test_live_level_is_redone_when_anything_it_comes_from_changes():
    cells = {}
    levels = LiveLevels(lambda: cells)
    run = mapa({"a": priced()})(1, NOW - timedelta(hours=1))
    key = (run.started_at.isoformat(), run.seed)
    unpriced = RunCost("profile", [CostLine("Runa", 1, 0.0, unpriced=True)])
    steps = [
        ("loot", {"a": free()}, {"a": priced()}, "unknown"), ("loot", {"a": priced(), "b": free()}, {"a": priced()}, "approx"),
        ("excluded", ["a"], [], "firm"), ("stale_baseline_entries", [1], [], "approx"), ("league_confirmed", False, True, "approx"),
        ("cost", unpriced, None, "approx"), ("damaged", True, False, "approx"),
    ]
    assert levels.of(run, unread=False) == "firm"
    for field, value, back, expected in steps:
        setattr(run, field, value)
        assert levels.of(run, unread=False) == expected, field
        setattr(run, field, back)
        assert levels.of(run, unread=False) == "firm", f"{field} de volta"
    for status, expected in (("pending", "unknown"), ("dismissed", "approx")):
        cells[key] = {status: 1}
        assert levels.of(run, unread=False) == expected
        cells.clear()
        assert levels.of(run, unread=False) == "firm"
    assert levels.of(run, unread=True) == "unknown"
    assert levels.of(run, unread=False) == "firm"
    run.loot, run.excluded = {"a": priced(), "b": free(), "c": free()}, ["b", "c"]  # o que não foi drop não conta
    assert levels.of(run, unread=False) == "firm"
    run.excluded = []
    assert levels.of(run, unread=False) == "unknown"
    run.loot, run.league, run.league_confirmed = {"a": Stack(1, 1.0)}, None, False
    assert levels.of(run, unread=False) == "firm", "de antes da liga"
    since = []
    levels.open_since = lambda: since[0] if since else None
    for at, expected in ((run.started_at, "approx"), (run.started_at + timedelta(seconds=1), "firm"), (None, "firm")):
        since[:] = [at]
        assert levels.of(run, unread=False) == expected
    for loot, excluded, expected in (({"a": priced()}, [], "approx"), ({"a": priced()}, ["a"], "approx"),
                                     ({"a": priced(), "b": Stack(1, 1.0)}, ["b"], "firm"), ({}, [], "firm")):
        run.loot, run.excluded = loot, excluded  # sem data nenhuma: quem prova é o loot inteiro
        assert levels.of(run, unread=False) == expected, (loot, excluded)
    run.league = LEAGUE
    assert levels.of(run, unread=False) == "approx"
