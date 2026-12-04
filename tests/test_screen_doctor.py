"""D3: the engine explains why it cannot see the game, avoids false alarms, and removes the warning when the cause clears."""

from functools import partial
from types import SimpleNamespace

import numpy as np
import pytest

from test_late_read import IN_HIDEOUT, open_engine
from truediv import engine as engine_module, engine_capture
from truediv.runs import Location
from truediv.messages import message_text
from truediv.screen_doctor import BLACK_GAP, BLACK_SECONDS, PROBLEMS, STALE_SECONDS, Problem, ScreenDoctor, is_black

BLACK = np.zeros((262, 630, 3), np.uint8)
DARK = np.full((262, 630, 3), 1, np.uint8)
ONE_PIXEL = BLACK.copy()
ONE_PIXEL[131, 317, 1] = 1  # outside the sample of one in every 64 points


class Desktop:
    """What Windows returns. `None` means unknown."""

    def __init__(self, black=True, exclusive=False, focus=True):
        self.black, self.exclusive, self.focus = black, exclusive, focus
        self.asked = []

    def focused_window(self, pid):
        return 99 if self.focus else None

    def window_black(self, window):
        self.asked.append("black")
        return self.black

    def exclusive_fullscreen(self):
        return self.exclusive


@pytest.fixture
def doctor():
    now, told = [1000.0], []
    found = ScreenDoctor(told.append, lambda: now[0])
    found.now, found.told = now, told
    return found


def watch(doctor, desktop, frame, seconds, step=0.1):
    """Passive reader looking at the screen every 0.1 s."""
    for _ in range(round(seconds / step)):
        doctor.now[0] += step
        doctor.frame(desktop, 99, frame)


def problem(doctor):
    return doctor.payload()["problem"]


# D3: black frame
def test_black_capture_with_the_game_in_focus_is_told_after_five_seconds(doctor):
    desktop = Desktop()
    watch(doctor, desktop, BLACK, BLACK_SECONDS)
    assert problem(doctor) is None and doctor.told == []
    watch(doctor, desktop, BLACK, 0.3)
    assert problem(doctor) == "black_screen" and doctor.told == [PROBLEMS[Problem.BLACK]]
    assert doctor.payload()["message"] == PROBLEMS[Problem.BLACK]
    watch(doctor, desktop, BLACK, 60)
    assert doctor.told == [PROBLEMS[Problem.BLACK]]  # once only
    watch(doctor, desktop, DARK, 0.1)
    assert problem(doctor) is None and doctor.payload()["message"] is None  # visibility returns: warning disappears


def test_exclusive_fullscreen_is_only_named_when_windows_confirms_it(doctor):
    watch(doctor, Desktop(exclusive=True), BLACK, BLACK_SECONDS + 1)
    assert problem(doctor) == "exclusive_fullscreen"
    assert doctor.told == [PROBLEMS[Problem.EXCLUSIVE]]


@pytest.mark.parametrize("exclusive", [False, None])
def test_black_without_the_confirmation_of_windows_does_not_claim_a_cause(doctor, exclusive):
    watch(doctor, Desktop(exclusive=exclusive), BLACK, BLACK_SECONDS + 1)
    assert problem(doctor) == "black_screen" and "Se o jogo estiver em tela cheia" in doctor.told[0]


@pytest.mark.parametrize("frame", [DARK, ONE_PIXEL], ids=["dark", "one_pixel"])
def test_dark_scene_is_not_a_black_capture(doctor, frame):
    desktop = Desktop()
    watch(doctor, desktop, frame, 120)
    assert problem(doctor) is None and desktop.asked == []
    assert not is_black(frame) and is_black(BLACK)


@pytest.mark.parametrize("between", [0.1, 1.0, 3.0])
@pytest.mark.parametrize("seconds", [0.5, 2.0, 4.8])
def test_fade_and_loading_are_not_a_black_capture(doctor, seconds, between):
    for _ in range(20):
        watch(doctor, Desktop(), BLACK, seconds)
        watch(doctor, Desktop(), DARK, between)
    assert problem(doctor) is None and doctor.told == []


@pytest.mark.parametrize("whole", [False, None])
def test_only_the_grid_area_being_black_is_the_scene_and_not_the_capture(doctor, whole):
    """The black emptiness of a Hideout in the grid area. The HUD is lit in the full window."""
    watch(doctor, Desktop(black=whole), BLACK, 60)
    assert problem(doctor) is None and doctor.told == []


def test_whole_window_is_only_looked_at_after_the_streak(doctor):
    desktop = Desktop(black=False)
    watch(doctor, desktop, BLACK, BLACK_SECONDS * 4)
    assert 1 <= len(desktop.asked) <= 4  # full capture is expensive: at most one per 5 s of black frames


def test_time_without_looking_does_not_count(doctor):
    desktop = Desktop()
    for _ in range(40):  # alt-tab: one black frame per return to the game
        watch(doctor, desktop, BLACK, 0.1)
        doctor.now[0] += BLACK_GAP + 1
    assert problem(doctor) is None


def test_same_reason_that_comes_and_goes_is_told_once_and_a_new_game_starts_over(doctor):
    desktop = Desktop()
    for _ in range(5):
        watch(doctor, desktop, BLACK, BLACK_SECONDS + 1)
        watch(doctor, desktop, DARK, 1.0)
    assert doctor.told == [PROBLEMS[Problem.BLACK]]
    watch(doctor, desktop, BLACK, BLACK_SECONDS + 1)
    assert problem(doctor) == "black_screen"
    doctor.check(8, None)  # game reopened: nothing from the previous process applies
    assert problem(doctor) is None
    watch(doctor, desktop, BLACK, BLACK_SECONDS + 1)
    assert doctor.told == [PROBLEMS[Problem.BLACK]] * 2


# The warning ends when the cause clears (M3)
@pytest.fixture
def shown(doctor):
    """With the warning on screen: the player's footer and what it emitted."""
    doctor.taken = []
    doctor.retract = doctor.taken.append
    doctor.check(7, True)
    watch(doctor, Desktop(), BLACK, BLACK_SECONDS + 1)
    assert problem(doctor) == "black_screen" and doctor.taken == []
    return doctor


def test_closed_game_ends_the_warning_at_once(shown):
    shown.check(7, False)
    assert problem(shown) is None and shown.payload()["message"] is None
    assert shown.taken == [PROBLEMS[Problem.BLACK]]


@pytest.mark.parametrize("running", [True, None])
def test_game_that_may_be_open_keeps_the_warning_only_while_it_may_still_be_true(shown, running):
    shown.now[0] += STALE_SECONDS - 1
    shown.check(7, running)
    assert problem(shown) == "black_screen"  # alt-tabbing to read the warning does not clear it
    shown.now[0] += 2
    shown.check(7, running)
    assert problem(shown) is None and shown.taken == [PROBLEMS[Problem.BLACK]]
    watch(shown, Desktop(), BLACK, BLACK_SECONDS + 1)
    assert problem(shown) == "black_screen" and shown.told == [PROBLEMS[Problem.BLACK]] * 2  # returned: report it again


def test_warning_that_is_seen_again_and_again_does_not_expire(shown):
    for _ in range(5):
        shown.now[0] += STALE_SECONDS - 10
        watch(shown, Desktop(), BLACK, 0.2)
        shown.check(7, True)
    assert problem(shown) == "black_screen" and shown.taken == []


@pytest.mark.parametrize(("exclusive", "which"), [(True, Problem.EXCLUSIVE), (False, Problem.BLACK)])
def test_image_that_comes_back_takes_the_text_off_the_screen(doctor, exclusive, which):
    doctor.taken = []
    doctor.retract = doctor.taken.append
    watch(doctor, Desktop(exclusive=exclusive), BLACK, BLACK_SECONDS + 1)
    watch(doctor, Desktop(), DARK, 0.5)
    assert doctor.taken == [PROBLEMS[which]]  # once, with the right text


def test_black_seen_before_the_game_was_reopened_does_not_count_for_the_new_one(doctor):
    doctor.check(7, True)
    watch(doctor, Desktop(), BLACK, BLACK_SECONDS - 0.5)
    doctor.check(8, None)
    watch(doctor, Desktop(), BLACK, 0.8)
    assert problem(doctor) is None


def test_windows_is_not_asked_again_while_the_warning_is_on(doctor):
    """Full-window capture is expensive. Once the reason has been stated, check only the frame."""
    desktop = Desktop()
    watch(doctor, desktop, BLACK, BLACK_SECONDS + 1)
    asked = len(desktop.asked)
    desktop.exclusive = True
    watch(doctor, desktop, BLACK, 30)
    assert len(desktop.asked) == asked and problem(doctor) == "black_screen" and doctor.told == [PROBLEMS[Problem.BLACK]]


def test_nothing_is_asked_to_windows_without_a_streak(doctor):
    desktop = Desktop()
    watch(doctor, desktop, BLACK, BLACK_SECONDS - 0.2)
    watch(doctor, desktop, DARK, 600)
    for _ in range(1000):
        doctor.check(7, None)
    assert desktop.asked == []


def test_desktop_without_the_questions_answers_nothing(doctor):
    watch(doctor, SimpleNamespace(), BLACK, 60)
    assert doctor.payload() == {"problem": None, "message": None}


# In the engine
@pytest.fixture
def game(tmp_path, monkeypatch):
    """Engine in the Hideout with black capture and test-controlled clock."""
    sent, now = [], [1000.0]
    monkeypatch.setattr(engine_module, "Health", partial(engine_module.Health, clock=lambda: now[0]))
    engine = open_engine(tmp_path, *IN_HIDEOUT)
    engine.emit = sent.append
    engine.health.doctor.mono = lambda: now[0]
    monkeypatch.setattr(engine_capture.time, "monotonic", lambda: now[0])
    desktop = Desktop()
    desktop.image = BLACK
    desktop.grab_grid = lambda window: desktop.image
    engine._desktop = desktop

    def play(seconds=BLACK_SECONDS + 2):
        for _ in range(round(seconds / 0.11)):
            now[0] += 0.11
            engine._passive_check(desktop)
            engine.health.check_screen()
        engine.publish(force=True)
        return [m for m in sent if m["type"] == "state"][-1]

    yield SimpleNamespace(engine=engine, desktop=desktop, sent=sent, now=now, play=play)
    engine.store.close()


def test_engine_sends_the_reason_in_the_state_and_tells_the_player_once(game):
    game.desktop.exclusive = True
    state = game.play()
    assert state["health"]["screen"] == {
        "problem": "exclusive_fullscreen",
        "code": "engine.screen.exclusive", "params": {},
        "message": PROBLEMS[Problem.EXCLUSIVE]
    }
    assert state["message"] == PROBLEMS[Problem.EXCLUSIVE]
    assert [m["message"] for m in game.sent if m["type"] == "log"] == [PROBLEMS[Problem.EXCLUSIVE]]


@pytest.mark.parametrize("end", ["image", "closed"])
def test_footer_does_not_keep_the_text_of_a_problem_that_is_gone(game, end):
    assert game.play()["message"] == PROBLEMS[Problem.BLACK]
    if end == "image":
        game.desktop.image = DARK
    else:
        game.desktop.focus, game.engine.health.alive = False, lambda pid: False
    state = game.play()
    assert state["health"]["screen"]["problem"] is None and state["message"] == engine_module.WAITING_RETURN


def test_newer_message_is_not_taken_off_the_footer_with_the_old_one(game):
    game.play()
    game.engine.log(message_text("engine.capture.hideout_return", area="Mapa"))
    game.desktop.image = DARK
    assert game.play()["message"] == "Retorno de Mapa ao Refúgio detectado."


def test_process_of_the_game_is_not_asked_by_the_screen_check_without_a_warning(game):
    asked = []
    game.engine.health._game_running = lambda pid: asked.append(pid)
    for _ in range(100):
        game.engine.health.check_screen()
    assert asked == []


def reopened(engine, *lines):
    """Another game process writes to the same Client.txt."""
    with engine.tail.path.open("a", encoding="utf-8") as stream:
        stream.write("".join(f"2026/11/30 12:00:0{n} 1000 b4e1 [INFO Client 999] {line}\n" for n, line in enumerate(lines)))
    engine.tail.poll()
    assert engine.tail.watcher.pid == 999


@pytest.mark.parametrize("lines", [("[ENGINE] Init",), IN_HIDEOUT[:1], IN_HIDEOUT[:2]], ids=["start", "generated", "loading"])
def test_game_that_was_reopened_is_not_accused_while_it_starts(game, lines):
    """The tracker still sees the player in the Hideout. The black screen is the new game starting."""
    reopened(game.engine, *lines)
    assert game.engine.tracker.location is Location.HIDEOUT
    state = game.play(60)
    assert state["health"]["screen"]["problem"] is None and PROBLEMS[Problem.BLACK] not in str(game.sent)
    reopened(game.engine, *IN_HIDEOUT)  # entered the Hideout in this process: count from then on
    assert game.play()["health"]["screen"]["problem"] == "black_screen"


def test_place_that_is_not_the_hideout_is_not_judged_even_if_the_tracker_is_late(game):
    reopened(game.engine, 'Generating level 65 area "MapPit" with seed 7', "[SCENE] Set Source [Pit]",
             "[LOADING SCREEN] (Pit) Duration = 2.5 seconds")
    assert game.engine.tail.watcher.loaded
    assert game.play(60)["health"]["screen"]["problem"] is None


@pytest.mark.parametrize("step", ["window_black", "exclusive_fullscreen"])
def test_question_that_raises_never_interrupts_the_passive_reading(game, step):
    def boom(*args):
        raise OSError("driver de vídeo reiniciando")

    setattr(game.desktop, step, boom)
    reads = []
    game.engine._passive_open = lambda frame, now: reads.append(now)
    real = engine_capture.inventory_is_open
    engine_capture.inventory_is_open = lambda frame: True
    try:
        game.play()
    finally:
        engine_capture.inventory_is_open = real
    assert len(reads) > 60  # reading continued each iteration even though the query failed
    log = (game.engine.log_path).read_text(encoding="utf-8")
    assert "Erro inesperado em verificação da tela: OSError" in log


def test_screen_check_has_no_part_in_the_end_of_a_capture(game):
    """The diagnostic is outside the completion path for capture. It cannot abort the return."""
    def boom(*args):
        raise OSError("driver de vídeo reiniciando")

    game.engine.health.see = game.engine.health.check_screen = boom
    game.engine._set_capture("base", engine_capture._now(), items=1)
    assert game.engine.capture_status["phase"] == "base" and any(m["type"] == "state" for m in game.sent)


def test_engine_loop_ends_the_warning_of_a_game_that_closed(game, monkeypatch):
    game.play()
    game.engine.health.alive, game.desktop.focus = lambda pid: False, False
    game.now[0] += 10
    monkeypatch.setattr(engine_module.time, "sleep", lambda seconds: game.engine.commands.put({"cmd": "quit"}))
    game.engine.run(game.desktop)
    assert game.engine.health.doctor.problem is None
