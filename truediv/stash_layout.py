"""Locate common and quad stash tabs in BGR screenshots or grid crops."""

from dataclasses import dataclass

import cv2
import numpy as np

from .contracts import GridRect

TAB_SIZES = {"normal": 12, "quad": 24}
_SCREEN_HEIGHT = 1080
_MAX_FIT_HEIGHT = 1440
_SCREEN_LEFT, _SCREEN_TOP, _SCREEN_SPAN = 16, 124, 630
_PROFILE_SAMPLES = 192


class StashLayoutError(ValueError):
    """The image does not confirm the requested full stash grid."""


@dataclass(frozen=True)
class _Axis:
    start: float
    step: float
    score: float


def _profile(gray: np.ndarray, flank: int) -> np.ndarray:
    """Local contrast coverage along each potential divider."""
    stride = max(1, (len(gray) + _PROFILE_SAMPLES - 1) // _PROFILE_SAMPLES)
    gray = gray[::stride]
    left, middle, right = gray[:, :-2 * flank], gray[:, flank:-flank], gray[:, 2 * flank:]
    delta = np.maximum(np.abs(middle - (left + right) * 0.5), np.abs(left - right) * 0.5)
    return np.pad(np.minimum(delta, 24).mean(axis=0), flank)


def _axes(profile: np.ndarray, period: tuple[float, float], offset: tuple[int, int], size: int) -> list[_Axis]:
    """Keep distinct alignment candidates in order of divider evidence."""
    end = len(profile)
    dividers = np.arange(1, size)
    min_dividers = round(0.8 * (size - 1))
    starts = np.arange(max(0, offset[0]), min(end, offset[1]) + 1)
    steps = np.arange(max(8, period[0]), min(end / size, period[1]) + 0.5 / size, 2.4 / size)
    if not starts.size or not steps.size:
        return []
    positions = starts[None, :, None] + steps[:, None, None] * dividers
    indexes = np.clip(np.rint(positions).astype(np.intp), 0, end - 1)
    peak = np.maximum.reduce((np.roll(profile, 1), profile, np.roll(profile, -1)))
    distance = np.maximum(3, np.rint(steps / 8).astype(int))[:, None, None]
    sides = (profile[(indexes - distance).clip(0, end - 1)]
             + profile[(indexes + distance).clip(0, end - 1)]) * 0.5
    evidence = peak[indexes] - sides
    count = (evidence >= 1.0).sum(axis=2)
    valid = (starts + size * steps[:, None] <= end + 1) & (count >= min_dividers)
    scores = np.where(valid, np.sort(evidence, axis=2)[:, :, 2:].mean(axis=2), -np.inf)
    out = []
    for _ in range(8):
        i, j = np.unravel_index(scores.argmax(), scores.shape)
        if scores[i, j] < 1.6:
            break
        start, step = starts[j], steps[i]
        # Refine the fit using the original peaks near the predicted dividers.
        at = indexes[i, j]
        around = (at[:, None] + np.arange(-1, 2)).clip(0, end - 1)
        peaks = around[np.arange(len(at)), profile[around].argmax(axis=1)]
        good = evidence[i, j] >= 1.0
        fitted_step, fitted_start = np.polyfit(dividers[good], peaks[good], 1)
        out.append(_Axis(float(fitted_start), float(fitted_step), float(scores[i, j])))
        scores[(np.abs(steps - step) < 1.2)[:, None] & (np.abs(starts - start) < step * 0.5)] = -np.inf
    return out


def _extent(gray: np.ndarray, axis: _Axis, cross: _Axis, flank: int, size: int) -> float:
    """Divider evidence beyond the border indicates a shifted alignment."""
    start = round(cross.start)
    stop = round(cross.start + size * cross.step)
    band = max(4, round(cross.step * 0.45))
    near = np.rint(axis.start + axis.step * np.arange(1, size)).astype(int)
    near = near[(near >= flank + 2) & (near < gray.shape[1] - flank - 2)]
    offset = max(3, round(axis.step / 8))

    def support(lo: int, hi: int) -> float:
        region = gray[max(0, lo):min(len(gray), hi)]
        profile = _profile(region, flank)
        peak = np.maximum.reduce((profile[near - 1], profile[near], profile[near + 1]))
        sides = (profile[(near - offset).clip(0)] + profile[(near + offset).clip(max=len(profile) - 1)]) * .5
        return float(np.median(peak - sides))

    outside = []
    for a, b, c in ((start - band, start, start + band), (stop + band, stop, stop - band)):
        lo, hi = sorted((a, b))
        if lo < 0 or hi > len(gray):
            continue
        ins = support(*sorted((b, c)))
        out = support(lo, hi)
        outside.append(max(0.0, out) / max(2.0, ins))
    return max(outside, default=0.0)


def _half_dividers(profile: np.ndarray, axis: _Axis, size: int) -> int:
    samples = np.rint(axis.start + (np.arange(size) + .5) * axis.step).astype(int)
    gap = max(3, round(axis.step / 8))
    near = (samples[:, None] + np.arange(-3, 4)).clip(0, len(profile) - 1)
    peak = profile[near].max(axis=1)
    background = (profile[(samples - gap).clip(0)]
                  + profile[(samples + gap).clip(max=len(profile) - 1)]) * 0.5
    return int((peak - background >= max(1.4, axis.score * .28)).sum())


def _regular(gray: np.ndarray, axis: _Axis, flank: int, size: int) -> bool:
    edges = np.rint(axis.start + axis.step * np.arange(1, size)).astype(int)
    gap = max(3, round(axis.step / 8))
    near = (edges[:, None] + np.arange(-2, 3)).clip(0, gray.shape[1] - 1)
    for strip in np.array_split(gray, 3):
        profile = _profile(strip, flank)
        background = (profile[(edges - gap).clip(0)] + profile[(edges + gap).clip(max=len(profile) - 1)]) * .5
        if (profile[near].max(axis=1) - background >= 1.7).sum() < round(0.64 * (size - 1)):
            return False
    return True


def _fit(gray: np.ndarray, size: int, *, screen: bool, cut: bool = False) -> GridRect | None:
    height, width = gray.shape
    if screen:
        scale = height / _SCREEN_HEIGHT
        cell = _SCREEN_SPAN * scale / size
        period = (cell * (1.10 if cut else 0.90), cell * (1.38 if cut else 1.10))
        x_range = (0, round((_SCREEN_LEFT + 72) * scale))
        # UI scaling can place the first row lower than the nominal 1080p anchor.
        y_range = (round((_SCREEN_TOP - 36) * scale), round((_SCREEN_TOP + (72 if cut else 52)) * scale))
    else:
        cell = min(height, width) / size
        period = (cell * 0.70, cell * 1.01)
        x_range = (0, min(width // 6, 115))
        y_range = (0, height // 3)
    flank = max(1, round(cell / 28))
    y0, y1 = max(0, y_range[0]), min(height, round(y_range[1] + size * period[1]))
    xs = _axes(_profile(gray[y0:y1], flank), period, x_range, size)
    pairs = []
    for x in xs:
        left, right = max(0, round(x.start)), min(width, round(x.start + size * x.step))
        ys = _axes(_profile(gray[:, left:right].T, flank), (x.step * 0.975, x.step * 1.025), y_range, size)
        for y in ys:
            top, bottom = max(0, round(y.start)), min(height, round(y.start + size * y.step))
            aligned = _axes(_profile(gray[top:bottom], flank),
                            (y.step * 0.975, y.step * 1.025), (left - 2, left + 2), size)
            if aligned:
                a = x if abs(aligned[0].step - x.step) > .4 else aligned[0]
                leak = max(_extent(gray, a, y, flank, size), _extent(gray.T, y, a, flank, size))
                pairs.append((min(a.score, y.score) / (1 + leak), a, y))
    if not pairs:
        return None
    score, x, y = max(pairs, key=lambda pair: pair[0])
    if any(other >= 0.92 * score and (abs(a.start - x.start) > x.step / 2 or abs(b.start - y.start) > y.step / 2)
           for other, a, b in pairs):
        return None
    left, top = max(0, round(x.start)), max(0, round(y.start))
    right, bottom = round(x.start + size * x.step), round(y.start + size * y.step)
    if right > width + 2 or bottom > height + 2 or min(x.start, y.start) < -2:
        return None
    if not _regular(gray[top:bottom], x, flank, size) or not _regular(gray[:, left:right].T, y, flank, size):
        return None
    if (_half_dividers(_profile(gray[top:bottom], flank), x, size) >= size * 0.58
            and _half_dividers(_profile(gray[:, left:right].T, flank), y, size) >= size * 0.58):
        return None
    return GridRect(left, top, min(width, right) - left, min(height, bottom) - top, size, size)


def locate_stash(frame_bgr: np.ndarray, *, tab: str = "normal") -> GridRect:
    """Require periodic boundaries on both axes of the requested tab."""
    if tab not in TAB_SIZES:
        raise StashLayoutError(f"Unknown stash tab: {tab}")
    size = TAB_SIZES[tab]
    if frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3 or frame_bgr.dtype != np.uint8:
        raise StashLayoutError(f"Expected a uint8 BGR image for the {size}x{size} grid.")
    height, width = frame_bgr.shape[:2]
    if min(height, width) < size * 8:
        raise StashLayoutError(f"The image is too small for a {size}x{size} grid.")
    # A quad divider can be one pixel wide. Keep the native pixels up to 1440p.
    scale = min(1.0, _MAX_FIT_HEIGHT / height)
    # Include the left panel even in an ultrawide screenshot.
    left_panel = frame_bgr[:, :min(width, round(height * 1.15))]
    gray = cv2.cvtColor(left_panel, cv2.COLOR_BGR2GRAY)
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = gray.astype(np.float32)
    screen = width / height >= 1.35
    rect = _fit(gray, size, screen=screen)
    if rect is None and screen:
        rect = _fit(gray, size, screen=True, cut=True)
    if rect is None:
        raise StashLayoutError(f"Insufficient or ambiguous dividers for a {size}x{size} grid.")
    x, y, right, bottom = (round(v / scale) for v in
                           (rect.left, rect.top, rect.left + rect.width, rect.top + rect.height))
    return GridRect(x, y, min(width, right) - x, min(height, bottom) - y, size, size)
