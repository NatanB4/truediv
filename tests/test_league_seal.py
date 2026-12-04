"""A map run without a chosen league is never firm, even if the "since when" date is missing, unreadable, or does not cover it.
Recorded provenance on all loot proves it dates from after league recording (user decision on 01/12/2026)."""

import csv
from datetime import timedelta
import io

import pytest

from test_league import ALDUR, RITES, T0, LeagueEngine
from test_league_first_open import server, unchosen  # noqa: F401 - fixtures for a PC with no league selected
from test_level_league import everywhere
from truediv import quote_age
from truediv.coverage import stored_figures, totals, tracker_figures
from truediv.quotes import Lot, Stack, combined, fully_recorded, stamped
from truediv.runs import Run

OPEN = ("approx", ["league_unconfirmed"])
FIRM = ("firm", [])
NINJA = (Lot(2, 1.0, "ninja", "2026-11-20T00:00:00+00:00", 400.0),)
OLD, READ = Stack(3, 0.1), Stack(2, 1.0, NINJA)  # from before provenance tracking, read after it


def seals(engine, seed) -> list[tuple]:
    """The map badge everywhere: list, overlay, and session badges (overlay, totals, and receipt), with only this map
    in the session here. Its inclusion level in rates must be the same, as must the Div/h badge."""
    page = engine.send(cmd="history", range="all", session=engine.session_id)[0]
    receipt = next(m for m in engine.send(cmd="session_receipt", session=engine.session_id) if m["type"] == "session_receipt")
    run = next(run for run in engine.tracker.runs if run.seed == seed)
    marks = [next(row for row in page["runs"] if row["seed"] == seed)["confidence"],
             engine._with_quality(engine.payloads.run(run, 0.0, False))["confidence"], engine._runs_confidence([run]),
             page["totals"]["confidence"], receipt["confidence"]]
    found = [(mark["level"], [reason["code"] for reason in mark["reasons"]]) for mark in marks]
    assert everywhere(engine)[seed] == {level for level, _ in found}, "o nível da taxa é o do selo"
    stored = stored_figures(engine.store.db, engine.session_id)[engine.session_id]
    for rows in (stored, tracker_figures(engine.tracker, engine.clock)):
        assert totals(rows)["rate_level"] == found[0][0], "a marca do Div/h"
    return found


def csv_line(engine, seed) -> tuple[str, str]:
    text = next(m for m in engine.send(cmd="session_csv", session=engine.session_id) if m["type"] == "session_csv")["text"]
    row, = csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=";")
    return row["Confiança"], row["Motivos"]


def reopened(engine, tmp_path, **settings) -> LeagueEngine:
    """Close the app, corrupt the date in the database, and reopen."""
    engine._persist()
    db = engine.store.db
    db.execute("UPDATE runs SET ended_at = COALESCE(ended_at, started_at)")
    for value in settings.values():
        db.execute("DELETE FROM settings WHERE key = 'league_open_since'")
        if value is not None:
            db.execute("INSERT INTO settings VALUES ('league_open_since', ?)", (value,))
    db.commit()
    engine.store.close()
    return LeagueEngine(tmp_path)


@pytest.mark.parametrize("since", ["ontem", "", None, "2030-01-01T00:00:00+00:00"], ids=["ilegível", "vazia", "apagada", "posterior"])
@pytest.mark.parametrize("excluded", [False, True], ids=["", "não foi drop"])
def test_map_made_without_a_league_is_never_firm_whatever_the_date_says(unchosen, tmp_path, since, excluded):  # noqa: F811
    engine = unchosen
    engine.play(1, {"divine": 1}, {"divine": 4})
    if excluded:  # loot stays saved with its provenance; it is only excluded from profit
        engine.send(cmd="loot_exclude", started_at=engine.tracker.runs[0].started_at.isoformat(), seed=1, item_id="divine")
    engine = reopened(engine, tmp_path, since=since)
    assert engine.rows("league, league_confirmed") == [(None, 0)]
    assert seals(engine, 1) == [OPEN] * 5
    assert csv_line(engine, 1) == ("estimado (~)", "liga não confirmada")


@pytest.mark.parametrize("hours", [23, 25, 24 * 30])
def test_map_that_the_engine_sees_days_later_is_never_firm(unchosen, tmp_path, monkeypatch, hours):  # noqa: F811
    """PC asleep: the map takes the Client.txt time, and the stored date is one day before the engine sees it."""
    engine = unchosen
    monkeypatch.setattr(quote_age, "now", lambda: engine.clock + timedelta(hours=hours))
    engine.play(1, {"divine": 1}, {"divine": 4})
    run = engine.tracker.runs[0]
    assert engine._with_quality(engine.payloads.run(run, 0.0, True))["confidence"]["level"] == "approx", "ainda em andamento"
    assert seals(reopened(engine, tmp_path), 1) == [OPEN] * 5


@pytest.mark.parametrize("since", ["ontem", None])
def test_map_made_with_a_confirmed_league_stays_firm(unchosen, tmp_path, since):  # noqa: F811
    engine = unchosen
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"divine": 1}, {"divine": 4})
    engine = reopened(engine, tmp_path, since=since)
    assert engine.rows("league, league_confirmed") == [(ALDUR, 1)]
    assert seals(engine, 1) == [FIRM] * 5 and csv_line(engine, 1) == ("firme", "")
    assert not engine.league.unchosen(RITES, T0.isoformat(), True)


# Before league recording (W7): when it is unknown, do not guess a badge
BEFORE = {
    "sem procedência": ({"chaos": OLD}, []), "duas sem procedência": ({"chaos": OLD, "divine": Stack(1, 1.0)}, []),
    "um único nomeado depois": ({"chaos": OLD, "unique:Headhunter": READ}, []),
    "reentrada depois, outra pilha": ({"chaos": OLD, "divine": READ}, []),
    "reentrada depois, na mesma pilha": ({"divine": combined(Stack(1, 1.0), READ)}, []),
    "a velha não foi drop": ({"chaos": OLD, "divine": READ}, ["chaos"]), "a nova não foi drop": ({"chaos": OLD, "divine": READ}, ["divine"]),
    "sem loot": ({}, []),
}


@pytest.mark.parametrize("case", BEFORE)
def test_map_from_before_the_league_was_recorded_keeps_its_seal(unchosen, tmp_path, case):  # noqa: F811
    loot, excluded = BEFORE[case]
    run = Run(1, "MapPit", 1, T0 - timedelta(days=20), T0 - timedelta(days=20) + timedelta(minutes=5), map_seconds=300.0,
              loot=loot, excluded=excluded)
    unchosen.store.save(run, unchosen.session_id)
    engine = reopened(unchosen, tmp_path)
    assert engine.rows("league, league_confirmed") == [(None, 0)]
    assert seals(engine, 1) == [FIRM] * 5 and csv_line(engine, 1) == ("firme", "")


# Remaining cases, explicitly: if the map has no signal, only the date decides; also, the old map with only later-named loot
def test_what_the_loot_cannot_tell(unchosen, tmp_path):  # noqa: F811
    engine = unchosen
    engine.play(1, {"divine": 1}, {"divine": 1})  # run without a league and with no loot: with the date erased, there is no evidence
    engine = reopened(engine, tmp_path)
    assert seals(engine, 1) == [OPEN] * 5
    assert seals(reopened(engine, tmp_path, since=None), 1) == [FIRM] * 5


def test_old_map_whose_only_item_was_named_later_is_marked(unchosen, tmp_path):  # noqa: F811
    run = Run(1, "MapPit", 1, T0 - timedelta(days=20), T0 - timedelta(days=20) + timedelta(minutes=5), map_seconds=300.0,
              loot={"unique:Headhunter": READ})
    unchosen.store.save(run, unchosen.session_id)
    assert seals(reopened(unchosen, tmp_path), 1) == [OPEN] * 5


@pytest.mark.parametrize("loot,expected", [
    ({}, False), ({"a": OLD}, False), ({"a": READ}, True), ({"a": READ, "b": OLD}, False), ({"a": READ, "b": READ}, True),
    ({"a": stamped(1, None, "none")}, True), ({"a": Stack(0, 1.0)}, False), ({"a": READ, "b": Stack(0, 1.0)}, True),
    ({"a": combined(OLD, READ)}, False), ({"a": combined(READ, READ)}, True),
])
def test_fully_recorded(loot, expected):
    assert fully_recorded(loot) is expected
