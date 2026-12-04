import cv2
import pytest

from test_capture import ALL, FULL, H, NO_ART, W, Clock, Game, _inventory, _run
from truediv.capture import Outcome
from truediv.capture_art import art_report


def _thin_icons(seed):
    occupied = set(ALL if seed == 0 else ALL[::2])
    loading = _inventory(digits=occupied)
    for r, c in set(ALL) - occupied:
        y0, y1 = round(r * H / 5), round((r + 1) * H / 5)
        x0, x1 = round(c * W / 12), round((c + 1) * W / 12)
        loading[y0 + 1:y1, x0 + 1:x1] = 14
    cv2.circle(loading, (26, 26), 16, (140, 140, 140), 4)
    cv2.circle(loading, (26, 26), 13, (8, 8, 9), -1)
    painted = loading.copy()
    for r, c in occupied:
        y, x = round(r * H / 5), round(c * W / 12)
        # Dark, thin, low-contrast artwork in the gray thumbnail.
        painted[y + 44 - seed:y + 47 - seed, x + 6:x + 47] = (85, 16, 10)
    return loading, painted


def _with_tooltip(frame):
    tip = frame.copy()
    y0, y1, x1 = round(H / 5), round(2 * H / 5), round(2 * W / 12)
    tip[y0:y1, :x1] = 14  # the panel also covers the divider between cells
    for y in (y0 + 18, y0 + 29, y0 + 40):
        cv2.putText(tip, "Item description", (4, y), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (200, 200, 200), 1)
    return tip


def test_final_full_resolution_frame_is_checked_for_art_in_both_grids(monkeypatch):
    from truediv import capture

    report = capture.art_report
    checked = []

    def check(frame):
        checked.append(frame)
        return report(frame)

    monkeypatch.setattr(capture, "art_report", check)
    for seed in (0, 1):
        blank, ready = _thin_icons(seed)
        assert not report(blank).ready and report(ready).ready
        assert capture.same_picture(ready, blank)
        clock = Clock()
        game = Game(clock, is_open=True, loading=((0, ready), (0.30, blank), (0.45, ready)))
        result = _run(clock, game)
        assert result.frame is ready and any(frame is blank for frame in checked)
        assert 100 <= result.timings["stable"] - 310 <= 200
        assert game.keys == [] and result.tries == 1
        checked.clear()


def test_dark_thin_icons_are_accepted_without_retry():
    _, ready = _thin_icons(0)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, ready),))
    result = _run(clock, game)
    assert result.frame is ready and result.timings["stable"] == pytest.approx(310)
    assert game.keys == []


def test_mostly_blank_confirmation_gives_late_icons_the_full_window():
    blank, ready = _thin_icons(0)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, ready), (0.30, blank), (1.20, ready)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED_OPEN and result.frame is ready
    assert 1200 <= result.timings["stable"] <= 2500
    assert game.keys == [] and game.open


@pytest.mark.parametrize("finishes", [True, False])
def test_staged_loading_keeps_waiting_below_the_strong_threshold(finishes):
    incomplete = _inventory(ALL[24:])
    interim = art_report(incomplete)
    assert (len(interim.missing), interim.busy) == (24, 60)
    frames = ((0.0, NO_ART), (0.8, incomplete))
    if finishes:
        frames += ((1.1, FULL),)
    clock = Clock()
    game = Game(clock, is_open=True, loading=frames)
    result = _run(clock, game)
    assert result.frame is (FULL if finishes else incomplete)
    assert 1100 <= result.timings["stable"] <= 1230
    assert game.keys == [] and game.open


@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("icon_at", [0.45, 0.60, 1.10])
def test_stack_counters_without_art_wait_for_the_icons(count, icon_at):
    missing = set(ALL[:count])
    incomplete = _inventory(set(ALL) - missing, missing)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0.0, incomplete), (icon_at, FULL)))
    result = _run(clock, game)
    assert result.frame is FULL and icon_at * 1000 <= result.timings["stable"] <= icon_at * 1000 + 130
    assert game.keys == [] and game.open


def test_inventory_that_stabilizes_just_before_the_deadline_is_read():
    other = FULL.copy()
    other[14:38, 14:38] = 230
    moving = tuple((i / 10, other if i % 2 else FULL) for i in range(22))
    clock = Clock()
    game = Game(clock, is_open=True, loading=(*moving, (2.24, FULL)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED_OPEN and result.frame is FULL
    assert 2390 <= result.timings["stable"] <= 2500
    assert game.keys == [] and game.open


def test_mostly_blank_confirmation_passes_the_last_frame_at_the_deadline():
    blank, ready = _thin_icons(0)
    last = blank.copy()
    last[20, 20] = (46, 16, 10)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, ready), (0.30, blank), (2.45, last)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED_OPEN and result.frame is last
    assert result.timings["stable"] == pytest.approx(2500)
    assert game.keys == [] and game.open


def test_two_suspicious_cells_get_at_most_two_quick_retries():
    a, b = (0, 4), (3, 5)
    weak = _inventory(set(ALL) - {a, b})
    last = weak.copy()
    last[20, 20] = (46, 16, 10)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, weak), (0.49, last)))
    result = _run(clock, game)
    assert result.outcome is Outcome.CAPTURED_OPEN and result.frame is last
    assert result.timings["stable"] == pytest.approx(510)
    assert game.keys == [] and game.open


def test_bright_weapon_tip_crossing_a_cell_border_stays_weak():
    r, c = 1, 4
    y, x = round(r * H / 5), round(c * W / 12)
    weak = _inventory(set(ALL) - {(r, c)})
    cv2.line(weak, (x + 20, y - 2), (x + 13, y + 9), (235, 235, 235), 2)
    assert art_report(weak).missing == ((r, c),)
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, weak),))
    result = _run(clock, game)
    assert result.frame is weak and result.timings["stable"] == pytest.approx(510)
    assert game.keys == [] and game.open


def test_weak_retry_budget_does_not_wait_for_a_final_art_check(monkeypatch):
    from truediv import capture

    suspect = {(0, 4), (3, 5)}
    weak = _inventory(set(ALL) - suspect)
    clock = Clock()
    report = capture.art_report
    checked = []

    def check(frame):
        verdict = report(frame)
        clock.sleep(0.05 if len(checked) < 2 else 0.15)
        checked.append(clock())
        return verdict

    monkeypatch.setattr(capture, "art_report", check)
    result = _run(clock, Game(clock, is_open=True, loading=((0, weak),)))
    assert result.frame is weak
    assert result.timings["stable"] <= checked[0] * 1000 + 200


def test_tooltip_goes_to_the_reader_at_the_first_confirmation():
    suspect = {(0, 4), (3, 5)}
    tip = _with_tooltip(_inventory(set(ALL) - suspect))
    clock = Clock()
    game = Game(clock, is_open=True, loading=((0, tip), (0.45, FULL)))
    grabs = []
    grab = game.grab_grid

    def record(window):
        grabs.append(clock())
        return grab(window)

    game.grab_grid = record
    result = _run(clock, game)
    assert result.frame is tip
    assert grabs[-1] == pytest.approx(0.31)
    assert game.keys == [] and game.open


@pytest.mark.parametrize("already_open", [True, False])
def test_persistent_tooltip_is_passed_through_without_recapturing(already_open):
    from truediv.covered_read import covered_cells

    tip = _with_tooltip(FULL)
    clock = Clock()
    game = Game(clock, is_open=already_open, loading=((0, tip),))
    result = _run(clock, game)
    assert result.frame is tip and result.timings["stable"] == pytest.approx(310)
    assert covered_cells(result.frame, frozenset()) == {(1, 0), (1, 1)}
    assert game.open == already_open
    assert [opened for _, opened in game.keys] == ([] if already_open else [False, True])


def test_covered_tooltip_does_not_include_the_visible_orange_bordered_cell(monkeypatch):
    from truediv import capture_tooltip

    tip = FULL.copy()
    y0, y1 = round(H / 5), round(2 * H / 5)
    x2, x3 = round(2 * W / 12), round(3 * W / 12)
    tip[y0:y1, :x3] = 14
    cv2.putText(tip, "Item description and more", (4, y0 + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (200,) * 3, 1)
    cv2.rectangle(tip, (x2 + 7, y0 + 6), (x3 - 7, y1 - 7), (12, 105, 245), 2)
    text = tip[:, :, 0] == 200
    evidence = cv2.dilate(text.astype("uint8"), cv2.getStructuringElement(cv2.MORPH_RECT, (9, 7))) > 0
    monkeypatch.setattr(capture_tooltip, "text_mask", lambda frame: evidence)
    assert capture_tooltip.tooltip_cells(tip) == {(1, 0), (1, 1), (1, 2)}
    assert capture_tooltip.covered_tooltip_cells(tip) == {(1, 0), (1, 1)}


def test_alt_shift_box_is_limited_to_its_two_covered_cells():
    from truediv.capture_tooltip import covered_tooltip_cells, tooltip_cells

    tip = FULL.copy()
    y0, y1, x1 = round(H / 5), round(2 * H / 5), round(2 * W / 12)
    tip[y0:y1, :x1] = 14
    for y in (y0 + 14, y0 + 34):
        tip[y - 4:y + 2, 7:30] = (90, 120, 150)
        cv2.putText(tip, "Inspect item", (36, y + 2), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (180,) * 3, 1)
    assert tooltip_cells(tip)
    assert covered_tooltip_cells(tip) == {(1, 0), (1, 1)}
