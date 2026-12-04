"""F5 of the 28/11 audit: visiting a map subarea neither loses loot nor invents a re-entry.

Real Client.txt area names (Abyss_Depths1, Abyss_Boss2, Delirium_HungerBoss, IncursionHubEndgame,
IncursionTemple, G_Endgame_Town, Delirium_Act1Town). Log lines are synthetic, in the same format.
"""

import pytest

from test_runs import HIDEOUT, at, go, inv
from truediv.log_watcher import AreaGenerated, AreaLoaded, AreaWatcher, ClientTail, Death, is_subarea
from truediv.runs import Location, RunTracker, Stack

MAP = ("MapPit", 7)


def _with_detour(t, *detour):
    """Baseline in Hideout, enter the map, visit the `detour` areas, and return to Hideout with 3 divine."""
    t.snapshot(inv(chaos=10), at(-5))
    go(t, *MAP, 0, 2)
    clock = 10
    for area, seed in detour:
        go(t, area, seed, clock, clock + 2)
        clock += 30
    go(t, *HIDEOUT, clock, clock + 2)
    return t.snapshot(inv(chaos=10, divine=3), at(clock + 3))


@pytest.mark.parametrize("detour", [
    [("Abyss_Depths1", 91), MAP],  # subarea name used by the game
    [("Abyss_Boss2", 92), MAP],
    [("Delirium_HungerBoss", 93), MAP],
    [("IncursionHubEndgame", 94), ("IncursionTemple", 95), ("IncursionHubEndgame", 96), MAP],  # hub and temple
    [("Abyss_Depths1", 97), ("Abyss_Depths1", 97), MAP],  # the same subarea reloaded
    [("Abyss_Depths2", 98)],  # directly from the subarea to the Hideout
    [MAP],  # died and respawned in the map: the game generates the same map again, with no Hideout
])
def test_subarea_is_part_of_the_same_entry(detour):
    t = RunTracker()
    assert _with_detour(t, *detour) == inv(divine=3)
    run = t.current
    assert (run.entries, run.missing_segments, run.loot) == (1, 0, inv(divine=3))


def test_town_from_inside_the_map_still_marks_the_entry():
    """Town has a stash and vendor: behavior stays the same (return cannot be verified), even when returning to the same map."""
    t = RunTracker()
    assert _with_detour(t, ("G_Endgame_Town", 1), MAP) is None
    assert t.current.missing_segments == 2 and t.current.loot == {}


def test_unknown_area_from_inside_the_map_fails_closed():
    t = RunTracker()
    assert _with_detour(t, ("ExpeditionSubArea_UhtredBoss", 5), MAP) is None
    assert t.current.loot == {} and t.current.missing_segments == 2


def test_names_that_are_and_are_not_subareas():
    assert all(map(is_subarea, ["Abyss_Depths3", "Abyss_Boss1", "Delirium_HungerBoss", "IncursionHub",
                                "IncursionTemple", "IncursionTemplePresent"]))
    assert not any(map(is_subarea, ["Delirium_Act1Town", "G_Endgame_Town", "G3_4", "MapPit", "HideoutSummit",
                                    "ExpeditionLogBook_Atoll", "Abyss_Hub", "Abyss_Intro", "Abyss_Pinnacle"]))


def test_subarea_time_deaths_and_waiting_count_in_the_map():
    t = RunTracker()
    t.snapshot(inv(chaos=10), at(-5))
    go(t, *MAP, 0, 2)
    t.feed(AreaGenerated(at(60), "Abyss_Depths1", 91))
    assert t.waiting  # loading the subarea: the entry still awaits the return
    t.feed(AreaLoaded(at(62), "Abyss_Depths1", 91))
    assert t.location is Location.MAP and t.waiting
    t.feed(Death(at(80), "someone"))
    go(t, *MAP, 120, 122)
    go(t, *HIDEOUT, 182, 184)
    run = t.current
    assert run.deaths == 1 and run.map_seconds == 58 + 58 + 60


def test_session_closed_inside_a_subarea_marks_the_entry_once():
    t = RunTracker()
    t.snapshot(inv(chaos=10), at(-5))
    go(t, *MAP, 0, 2)
    t.feed(AreaGenerated(at(60), "Abyss_Depths1", 91))  # closed while the subarea was loading
    t.close_session(at(61))
    assert t.runs[0].missing_segments == 1 and t.runs[0].entries == 1


def test_reentry_after_the_hideout_is_still_a_new_entry():
    t = RunTracker()
    _with_detour(t, ("Abyss_Depths1", 91), MAP)
    go(t, *MAP, 500, 502)
    go(t, "Abyss_Depths2", 99, 520, 522)
    go(t, *MAP, 540, 542)
    go(t, *HIDEOUT, 600, 602)
    assert t.snapshot(inv(chaos=10, divine=5), at(603)) == inv(divine=2)
    assert (t.current.entries, t.current.missing_segments) == (2, 0)


# Lines in Client.txt format (only the fields the reader uses, with synthetic content).
def _line(seconds, text):
    stamp = at(seconds).astimezone().strftime("%Y/%m/%d %H:%M:%S")  # the log records local time
    return f"{stamp} 1000 abc [DEBUG Client 4242] {text}"


def _go_lines(seconds, area, seed, scene, level=80):
    return [_line(seconds, f'Generating level {level} area "{area}" with seed {seed}'),
            _line(seconds, f"[SCENE] Set Source [{scene}]"),
            _line(seconds + 2, f"[LOADING SCREEN] ({scene}) Duration = 2.5 seconds")]


HIDEOUT_LINES = ("HideoutSummit", 1, "Summit Hideout")


def _feed(watcher, lines):
    return [event for event in (watcher.feed(line) for line in lines) if event is not None]


@pytest.mark.parametrize("detour", [
    [("Abyss_Depths1", 91, "Abyssal Depths")],
    [("Abyss_Depths1", 91, "Abyssal Depths"), ("MapPit", 7, "Pit")],
    [("IncursionHubEndgame", 94, "Hub"), ("IncursionTemple", 95, "Temple"), ("IncursionHubEndgame", 96, "Hub")],
])
def test_return_to_the_hideout_from_a_subarea_starts_the_capture_with_the_map(detour):
    watcher = AreaWatcher()
    lines = _go_lines(0, "MapPit", 7, "Pit")
    for i, step in enumerate(detour):
        lines += _go_lines(60 * (i + 1), *step)
    lines += _go_lines(600, *HIDEOUT_LINES, level=65)
    _feed(watcher, lines)
    assert watcher.arrival is not None and (watcher.arrival.map_area, watcher.arrival.map_seed) == MAP


def test_return_from_a_town_starts_no_capture():
    watcher = AreaWatcher()
    _feed(watcher, _go_lines(0, "MapPit", 7, "Pit") + _go_lines(60, "G_Endgame_Town", 3, "Town")
          + _go_lines(120, *HIDEOUT_LINES, level=65))
    assert watcher.arrival is None


def test_watcher_counts_map_entries_not_moves_inside_the_instance():
    watcher = AreaWatcher()
    _feed(watcher, _go_lines(0, *HIDEOUT_LINES, level=65) + _go_lines(10, "MapPit", 7, "Pit")
          + _go_lines(60, "Abyss_Depths1", 91, "Abyssal Depths") + _go_lines(120, "MapPit", 7, "Pit")
          + _go_lines(180, *HIDEOUT_LINES, level=65) + _go_lines(240, "MapPit", 7, "Pit"))
    assert [(area, seed) for _, area, seed in watcher.entries] == [MAP, MAP]
    assert watcher.instance == MAP and watcher.first_at == at(0)


def test_log_with_a_subarea_through_the_tail_gives_the_loot(tmp_path):
    """From Client.txt to profit: the tail reads new lines and the tracker measures the entire entry."""
    log = tmp_path / "Client.txt"
    log.write_text("\n".join(_go_lines(-60, *HIDEOUT_LINES, level=65)) + "\n", encoding="utf-8")
    tail, t = ClientTail(log), RunTracker()
    t.snapshot(inv(chaos=10), at(-5))
    lines = (_go_lines(0, "MapPit", 7, "Pit") + _go_lines(60, "Abyss_Depths1", 91, "Abyssal Depths")
             + _go_lines(120, "MapPit", 7, "Pit") + _go_lines(180, *HIDEOUT_LINES, level=65))
    with log.open("a", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    arrival = tail.poll()
    for event in tail.drain():
        t.feed(event)
    assert arrival is not None and arrival.map_seed == 7
    assert t.snapshot(inv(chaos=10, divine=3), at(190)) == {"divine": Stack(3, 1.0)}
    assert (t.current.entries, t.current.missing_segments) == (1, 0)


def test_engine_restarted_inside_a_subarea_keeps_the_entry_in_the_map():
    """Engine reopened with player in a subarea (Client.txt identifies its map). The entry remains without a baseline,
    as inside the map itself, and going back to the map does not count as re-entry."""
    t = RunTracker()
    t.snapshot(inv(chaos=10), at(-5))
    go(t, *MAP, 0, 2)
    fresh = RunTracker()
    fresh.runs = t.runs
    fresh.resume("Abyss_Depths1", 91, at(70), instance=MAP)
    assert fresh.location is Location.MAP and fresh.waiting
    go(fresh, *MAP, 100, 102)
    go(fresh, *HIDEOUT, 160, 162)
    assert fresh.snapshot(inv(chaos=10, divine=3), at(163)) is None  # no baseline after restart
    assert (fresh.current.entries, fresh.current.missing_segments) == (1, 1)


def test_engine_that_fell_inside_a_subarea_marks_the_entry_only_at_the_return(tmp_path):
    """Engine crashed (no `quit`) with the player in a subarea. On startup the map remains open, and its entry
    in progress is flagged only on return, once (previously flagged on startup and again on return)."""
    from test_late_read import IN_MAP, open_engine

    abyss = ['Generating level 80 area "Abyss_Depths1" with seed 91', "[SCENE] Set Source [Abyssal Depths]",
             "[LOADING SCREEN] (Abyssal Depths) Duration = 2.5 seconds"]
    engine, seed = open_engine(tmp_path), 240446755
    engine.tracker.snapshot(inv(chaos=10), at(-5))
    go(engine.tracker, "MapPit", seed, 0, 2)
    go(engine.tracker, "Abyss_Depths1", 91, 60, 62)
    engine._persist()
    engine.store.close()  # the process dies here
    reopened = open_engine(tmp_path, *IN_MAP, *abyss)
    tracker, run = reopened.tracker, reopened.tracker.runs[-1]
    assert tracker.current is run and tracker.location is Location.MAP and run.missing_segments == 0
    go(tracker, "MapPit", seed, 120, 122)
    go(tracker, *HIDEOUT, 180, 182)
    assert tracker.snapshot(inv(chaos=10, divine=3), at(183)) is None  # no baseline after the crash
    assert (run.entries, run.missing_segments) == (1, 1)
    reopened.store.close()
