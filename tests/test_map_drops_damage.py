"""Os mapas de fora da tabela de drops (`map_drops.left_out`) seguem as mesmas regras da tabela: o período pelo instante, a
liga que não se lê como "não registrada" e o nome que não se lê como o que dá para mostrar."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from history_world import World, freeze
from test_engine_resilience import _engine
from test_run_check import BLOB, NOT_UTF8, poison, two_sessions
from truediv.map_drops import left_out, map_drops
from truediv.quotes import Stack
from truediv.runs import Run
from truediv.store import ANY_LEAGUE, RunStore

LEAGUE, OTHER = "Runes of Aldur", "Forbidden Rites"
SINCE = datetime(2026, 11, 29, 0, 0, tzinfo=timezone(timedelta(hours=-3)))


@pytest.fixture
def store(tmp_path):
    found = RunStore(tmp_path / "t.db")
    yield found
    found.close()


def save(store: RunStore, seed: int, at: datetime, missing: int = 0, closed: bool = True, league: str | None = LEAGUE) -> Run:
    run = Run(seed, "MapPit", seed, at, at + timedelta(minutes=5) if closed else None, map_seconds=300.0,
              loot={"chaos": Stack(1, 1.0)}, missing_segments=missing, league=league, league_confirmed=league is not None)
    store.save(run, 1)
    return run


def table(store: RunStore, since: str | None, league: object) -> int:
    return sum(row["runs"] for row in map_drops(store, lambda inventory: [], since, None, league))


def changed(store: RunStore, column: str, value) -> None:
    as_is = "CAST(? AS TEXT)" if isinstance(value, bytearray) else "?"
    store.db.execute(f"UPDATE runs SET {column} = {as_is}", (value,))
    store.db.commit()


# Dois fusos: no banco a hora vem com o fuso de quando foi gravada, e o texto não ordena os instantes
@pytest.mark.parametrize("zone", [-11, -3, 0, 9, 14])
@pytest.mark.parametrize("minutes", [-1, 0, 1, -600, 600])
def test_period_is_of_the_instants_like_the_table(store, zone, minutes):
    at = (SINCE + timedelta(minutes=minutes)).astimezone(timezone(timedelta(hours=zone)))
    save(store, 1, at)
    save(store, 2, at + timedelta(seconds=1), missing=1)
    save(store, 3, at + timedelta(seconds=2), closed=False)
    inside = minutes >= 0
    found = left_out(store, SINCE.isoformat(), None, LEAGUE)
    assert (found["counted"], found["partial"], found["unfinished"]) == ((1, 1, 1) if inside else (0, 0, 0))
    assert table(store, SINCE.isoformat(), LEAGUE) == found["counted"]
    assert [row["partial"] + row["unfinished"] for row in found["areas"]] == ([2] if inside else [])
    assert left_out(store, None, None, LEAGUE)["counted"] == 1, "sem período, conta sempre"


def test_map_whose_date_does_not_read_is_of_no_period(store):
    save(store, 1, SINCE + timedelta(hours=1), missing=1)
    for value in ("ontem", "9", BLOB, NOT_UTF8):
        changed(store, "started_at", value)
        assert left_out(store, SINCE.isoformat(), None, LEAGUE)["unreadable"] == 0, value
        assert left_out(store, None, None, LEAGUE)["unreadable"] == 1, value


# Liga que não se lê: "não registrada", como na tabela
@pytest.mark.parametrize("value", [BLOB, NOT_UTF8, LEAGUE.encode(), bytearray(LEAGUE.encode() + b"\xff"), None, 5])
def test_unreadable_league_is_no_league(store, value):
    save(store, 1, SINCE)
    save(store, 2, SINCE + timedelta(minutes=9), missing=1)
    changed(store, "league", value)
    if value == 5:  # o SQLite guarda o número como texto: é uma liga de nome "5"
        assert left_out(store, None, None, LEAGUE)["other_league"] == 2
        return
    for league in (LEAGUE, OTHER):
        found = left_out(store, None, None, league)
        assert (found["no_league"], found["other_league"], found["counted"], found["areas"]) == (2, 0, 0, [])
    unknown, every = left_out(store, None, None, None), left_out(store, None, None, ANY_LEAGUE)
    for found in (unknown, every):
        assert (found["counted"], found["partial"], found["no_league"], found["other_league"]) == (1, 1, 0, 0)
    assert table(store, None, None) == table(store, None, ANY_LEAGUE) == 1 and table(store, None, LEAGUE) == 0


# Nome que não se lê
@pytest.mark.parametrize("value,shown", [(b"MapPit", "MapPit"), (BLOB, "��"), (bytearray(b"Map\xffPit"), "Map�Pit")])
@pytest.mark.parametrize("closed", [True, False])
def test_unreadable_name_is_shown_as_it_can_be(store, value, shown, closed):
    save(store, 1, SINCE, missing=1, closed=closed)
    changed(store, "area", value)
    save(store, 2, SINCE + timedelta(minutes=9), missing=1)
    found = left_out(store, None, None, LEAGUE)
    assert json.loads(json.dumps(found, allow_nan=False)) == found
    assert {row["area"]: row["partial"] + row["unfinished"] for row in found["areas"]} == (
        {"MapPit": 2} if shown == "MapPit" else {shown: 1, "MapPit": 1})
    assert all(isinstance(row["area"], str) and row["area_name"] for row in found["areas"])


@pytest.mark.parametrize("column,value", [("area", BLOB), ("area", NOT_UTF8), ("league", BLOB), ("league", NOT_UTF8)])
def test_drops_screen_answers_with_a_broken_partial_map(tmp_path, monkeypatch, column, value):
    """Pelo caminho da tela: um mapa parcial com o campo estragado não pode deixar a aba sem resposta."""
    freeze(monkeypatch)
    world = World(_engine(tmp_path))
    first, _ = two_sessions(world)
    victim = world.maps[1][1]
    victim.missing_segments = 1
    world.engine.store.save(victim, first)
    poison(world, victim, column, value)
    for league in (LEAGUE, "unknown"):
        message = world.send(cmd="map_drops", session=first, range="all", league=league)
        json.dumps(message, allow_nan=False)
        outside = message["outside"]
        assert outside["counted"] == sum(row["runs"] for row in message["maps"])
        assert sum(outside[key] for key in ("counted", "partial", "other_league", "no_league")) == 4
        mine = (column == "league") is (league == "unknown")
        assert (outside["partial"], outside["counted"]) == (int(mine), 3 if league == LEAGUE else 0)
    world.engine.store.close()
