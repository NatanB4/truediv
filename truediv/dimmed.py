"""Inventory cell dimmed by the search filter.

When the inventory search contains text, the game dims nonmatching items. The entire cell (art, stack
count, and Roman numeral) drops to ~1/4 brightness on a navy-blue background. The item stays in the inventory
and counts as loot. Correlation tolerates gain and offset, but absolute thresholds do not. Roman numerals require
white >= 190, stack reading cuts out corner gray, and art at 1/4 contrast loses to similar dark art.
`brighten` reverses the gain (subtracts the background and stretches the brightest channel to 255).
The cell reader retries with this image when the normal reading fails or cannot see the Roman numeral.

Threshold basis: 68 currency cells labeled as dimmed.
- p99 of the brightest channel in the cell center: 60–128 for dimmed cells (two dimming levels across
  screenshots), versus 137–255 for ordinary currency from the same batch (5% below 186). DIM_MAX = 140 covers all 68
  with ~10% headroom and remains below almost all normal currency. A normal dark cell (part of a large item
  or dark equipment) can also pass, so the dimmed path is only a second attempt.
- Standard deviation of the most varied center channel: >= 9.3 for dimmed cells (MIN_STD = 8). Dark plain cells
  from native screenshots are around 1.5. Mean blue minus red: >= -6.6 for dimmed cells (Vaal Orb, red art,
  MIN_BLUE_MINUS_RED = -12). Red background (unmet requirements) ranges from -20 to -41. Both
  cutoffs remove most unhelpful second reads on native screenshots (which are not dimmed).
- DIM_RECHECK_BELOW = 0.87. In labeled dimmed cells (measurement samples), wrong out-of-family normal
  readings scored 0.834 (Greater Essence of Enhancement read as Abrasion) and 0.861
  (Whetstone read as Vaal Infuser). Of the 97 correct readings, 44 score below 0.87 and all agree with the brightened cell
  (the reading stays). Above that there is no second read. R2's second read on every dimmed cell replaced
  good stack counts from the first read (20 Vaal Orbs read as 2) and cost ~25 ms on dimmed screenshots.
- Currency reader's screening step (NCC 24x24) on the brightened cell, best currency match: dimmed
  cells scored 0.85 at p5 (the lowest, 0.77 and 0.59, were two Omens already read by the currency catalog without brightening).
  For dark cells that passed in the 12 native screenshots, the median was 0.70. DIM_COARSE_MIN = 0.75
  eliminates half of the fine NCC work in native captures without losing a dimmed reading. Lowered to 0.70 in r4 after a dimmed
  Exalted Orb in measurement sample batch 03 (stack of 7) scored 0.721 in screening and 0.806 in fine NCC.
- Fitting the dimmed cell against the same currency without dimming (same resolution): per-channel gain
  0.14–0.36 and an added background of ~20 in blue and ~3 in green and red, with almost no channel mixing.
- Second currency catalog reading requires correlation >= unstacked_min_confidence (0.83). In the 68 samples,
  correct readings on the brightened cell scored 0.80–0.95 (the currency reader reads the two below 0.83), and
  a dimmed icon outside the catalog (synthetic test) reached 0.77 on the strength of a "1" in the stretched art.
  In r4, the second reading also qualifies from 0.76 to 0.83 when the brightened cell reads a stack with at least 2 digits
  (DIM_STACKED_MIN): a dimmed stack of 26 Scrolls of Wisdom in the measurement sample scored 0.825.
"""
import cv2
import numpy as np

from .stack_counter import STRONG_COUNTER, CounterReading, agreed_counter, counter_crops

DIM_MAX = 140  # p99 of the brightest channel in the center. Above this, the cell is not dimmed.
_BRIGHT_FRACTION = 0.01  # The p99 above: more than 1% of pixels exceed DIM_MAX.
MIN_STD = 8.0  # Standard deviation of the most varied center channel. Below this, the cell is plain (no art).
MIN_BLUE_MINUS_RED = -12.0  # Mean blue minus red. Below this, a red background indicates unmet requirements.
DIM_RECHECK_BELOW = 0.87  # An out-of-family catalog match below this score gets a second reading.
DIM_COARSE_MIN = 0.70  # Currency reader screening on the brightened cell. Below this, skip the fine NCC to save work.
DIM_STACKED_MIN = 10  # Stack read from the brightened cell required for a second reading below the unstacked correlation threshold.
_MARGIN = 0.08  # Cell edge (grid frame) excluded from the test.
_FLOOR_PCT = 2.0  # Background: low percentile of the cell itself.
_TOP_PCT = 99.5  # What maps to 255 after subtracting the background.
_MAX_GAIN = 6.0  # An almost empty cell will not turn into amplified noise.
# Dark, colorless item (measurement sample: The Adorned and Ryslatha's Coil, art entirely gray, median saturation 44 and 37 in the
# brightened crop). Items dimmed by the search filter retain their color (measured in unique_art._grey_scores).
GREY_SAT_MAX = 60.0
_GREY_LIT, _GREY_MIN_PIXELS = 60, 200  # Bright pixel (HSV V) and the minimum number needed to measure.
_GREY_TOP_PCT = 33.0  # grey_art: brightest fraction of the visible part, used as the art.


def _interior(cell: np.ndarray) -> np.ndarray:
    h, w = cell.shape[:2]
    dy, dx = round(h * _MARGIN), round(w * _MARGIN)
    return cell[dy:h - dy, dx:w - dx]


def is_dimmed(cell: np.ndarray) -> bool:
    """Dimmed item: dark center (almost nothing above DIM_MAX), art (contrast), and no red background
    from unmet requirements. Cheap (~10 µs), used only on cells the normal reading did not resolve."""
    return _dark(cell, MIN_BLUE_MINUS_RED)


def is_dark(cell: np.ndarray) -> bool:
    """Same test without the red background cutoff: dark center with art. For a piece under a tooltip
    (unique_art._dimmed_scores), with its covered part already excluded. A red background from unmet requirements does not
    stop the game from drawing dark, colorless art (measurement sample: Atziri's Disdain, mean blue minus red of -26)."""
    return _dark(cell, -255.0)


def _dark(cell: np.ndarray, min_blue_minus_red: float) -> bool:
    inner = np.ascontiguousarray(_interior(cell)[::2, ::2])  # One pixel out of four is enough for all three measurements.
    if inner.size == 0:
        return False
    b, g, r = cv2.split(inner)
    brightest = cv2.max(cv2.max(b, g), r)
    if cv2.countNonZero(cv2.compare(brightest, DIM_MAX, cv2.CMP_GT)) > _BRIGHT_FRACTION * brightest.size:
        return False
    mean, std = cv2.meanStdDev(inner)
    return float(std.max()) >= MIN_STD and float(mean[0, 0] - mean[2, 0]) >= min_blue_minus_red


def grey_art(cell: np.ndarray, keep: np.ndarray) -> bool:
    """Art is gray in the original cell, measured only in `keep` (outside the tooltip). The median saturation of the
    brightest pixels (top third by brightness, representing the art rather than the background) is below GREY_SAT_MAX. Works
    for any background color. Brightening tints the art with a red background from unmet requirements
    (Atziri's Disdain in the measurement sample: cyan, saturation 63 after brightening versus 20 in the original cell)."""
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV)
    value, saturation = hsv[:, :, 2][keep], hsv[:, :, 1][keep]
    if value.size < 3 * _GREY_MIN_PIXELS:
        return False
    top = value >= np.percentile(value, 100 - _GREY_TOP_PCT)
    return float(np.median(saturation[top])) < GREY_SAT_MAX


def is_grey(bright: np.ndarray) -> bool:
    """The game draws the item dark and colorless (gray art above a navy-blue background). In the brightened crop
    (`brighten`), the median saturation of bright pixels is below GREY_SAT_MAX."""
    hsv = cv2.cvtColor(bright, cv2.COLOR_BGR2HSV)
    lit = hsv[:, :, 2] > _GREY_LIT
    return int(lit.sum()) >= _GREY_MIN_PIXELS and float(np.median(hsv[:, :, 1][lit])) < GREY_SAT_MAX


def brighten(image: np.ndarray, ref: np.ndarray | None = None, *, neutral: bool = False) -> np.ndarray:
    """`image` with dimming removed, using the background and gain measured in `ref` (the cell itself by default.
    The currency reader passes the cell as `ref` for a crop with extra space).

    Default (matching and stack reading): per-channel background subtraction removes the blue added by dimming and restores
    art colors. `neutral=True` (Roman numerals): a single background for all three channels. Dimmed white
    stays neutral (with per-channel subtraction it turns yellow, and the Roman numeral white cutoff loses strokes)."""
    ref = image if ref is None else ref
    pixels = ref.reshape(-1, 3).astype(np.float32)
    if neutral:
        floor = np.float32(np.percentile(pixels.min(axis=1), _FLOOR_PCT))
    else:
        floor = np.percentile(pixels, _FLOOR_PCT, axis=0).astype(np.float32)
    top = float(np.percentile((pixels - floor).max(axis=1), _TOP_PCT))
    gain = min(_MAX_GAIN, 255.0 / max(top, 1.0))
    return np.clip((image.astype(np.float32) - floor) * gain, 0, 255).astype(np.uint8)


def prefer_dimmed(first, second, families: dict, member_of):
    """(item, score) chosen between the normal reading (`first`) and the brightened cell reading (`second`).
    Without a normal reading, use the second. If the readings disagree across families, use the higher
    score. Across the 121 labeled dimmed cells in the measurement samples where both returned a result, the normal
    one was never right in such a disagreement, and the brightened one was right with a higher score in 2 cases (Whetstone vs. Vaal
    Infuser, Greater Essence of Enhancement vs. Abrasion). Items from a family with identical art (Greater/Perfect:
    {tier: item}, "(Level N)": {level: item}) are decided by the Roman numeral read in the brightened cell (`member_of(family)`,
    which returns the member or None)."""
    item, score = first
    other, other_score = second
    if item is None:
        item, score = other, other_score
    elif other is not None and other.id != item.id and other.id not in {i.id for i in families.get(item.id, {}).values()}:
        if other_score <= score:
            return first
        item, score = other, other_score
    family = families.get(item.id) if item is not None else None
    if family:  # Tier outside the catalog family (e.g. Greater Orb of Transmutation) stays with the currency reader.
        item = member_of(family)
    return (item, score) if item is not None else (None, 0.0)


def numeral(cell: np.ndarray, read, read_dim=None) -> int | None:
    """Roman numeral in the dimmed cell: the maximum across the neutral-white version and the version with color restored
    (`read`: bright-cell reader), plus the original dark cell with a relative threshold when `read_dim` is supplied. For
    dimmed currency families in the measurement samples, each version misses strokes in some screenshots (different dimming
    levels) and none added strokes. The dark version catches thin-stroked III that both
    brightened versions miss (web measurement sample: Perfect Orb of Transmutation read as Greater)."""
    levels = [read(brighten(cell, neutral=True)), read(brighten(cell))]
    if read_dim is not None:
        levels.append(read_dim(cell))
    return max((v for v in levels if v), default=None)


def recover_counter(cell: np.ndarray, raw: CounterReading, read) -> int | None:
    # A lone digit in a dimmed crop may be the visible part of a longer counter.
    if raw.confirmed and raw.score >= STRONG_COUNTER and raw.count >= 10:
        return raw.count

    def validate(img, max_digits, expected):
        count, supported, score = read(img, max_digits=max_digits, counter_check="isolated")
        return supported and count == expected and score >= STRONG_COUNTER

    return dimmed_stack(
        cell, lambda img, max_digits: read(img, max_digits=max_digits), validate, raw=raw,
        isolate=lambda img: counter_crops(img, lambda ink: read(ink, counter_check="isolated")),
    )


def dimmed_stack(cell: np.ndarray, read, validate, *, isolate=None, raw: CounterReading | None = None) -> int | None:
    """Corroborate the count across the raw, color-restored and neutral views."""
    views = ((cell, None), (brighten(cell), None), (brighten(cell, neutral=True), 2))
    raw = CounterReading(*read(*views[0])) if raw is None else raw
    readings = [raw, *(CounterReading(*read(img, limit)) for img, limit in views[1:])]
    original_count = raw.count if raw.confirmed else None
    agreed = agreed_counter(readings, original=original_count, validate=lambda i: validate(*views[i], readings[i].count))
    colour, neutral = readings[1:]
    if not raw.confirmed and colour.confirmed and neutral.confirmed and max(colour.score, neutral.score) < 0.70:
        # Both restorations can amplify the same weak artwork stroke.
        agreed = None
    if not isolate or agreed == raw.count and raw.confirmed and any(view.confirmed for view in readings[1:]):
        return agreed if any(ink.score > 0 for ink in readings) else 1
    ink = isolate(cell)
    original = agreed_counter(ink, original=original_count)
    if original is not None and (
        not any(view.confirmed for view in readings)
        or original == raw.count and raw.confirmed and raw.score >= STRONG_COUNTER and validate(*views[0], original)
        or all(not view.confirmed or view.count == original or str(original).startswith(str(view.count))
               for view in readings)
    ):
        # The restored views can drop strokes which remain in the original counter.
        return original
    if agreed == raw.count and any(view and view.confirmed and view.count != raw.count for view in ink):
        return None
    if agreed is None:
        plausible = {view.count for view in readings if view.confirmed}
        for count in plausible:
            if all(str(count).startswith(str(other)) for other in plausible) and any(
                view and view.count == count and view.score >= (0.55 if count == 1 else STRONG_COUNTER)
                and (original_count in (None, count) or view.confirmed)
                for view in ink
            ):
                return count
        if raw.count > 1 and raw.score >= 0.60 and all(
            view and view.count == raw.count and view.score >= 0.75 for view in ink
        ):
            return raw.count
        if not any(view.score > 0 for view in readings) and not any(ink):
            return 1
    return agreed


def corroborate_restored_counter(
    cell: np.ndarray, read, *, allow_soft_original: bool = False,
    ink: tuple[CounterReading | None, CounterReading | None] | None = None,
) -> int | None:
    """Require the same isolated count before and after removing the tinted background."""
    if ink is None:
        ink = counter_crops(cell, read)
    original = {view.count for view in ink if view and view.confirmed}
    if not original and allow_soft_original and all(view and view.score >= 0.75 for view in ink):
        original = {view.count for view in ink}
    if len(original) != 1:
        return None
    restored = {view.count for view in counter_crops(brighten(cell), read) if view and view.confirmed}
    if not restored and allow_soft_original:
        restored = {view.count for view in counter_crops(brighten(cell, neutral=True), read) if view and view.confirmed}
    return original.pop() if original == restored else None
