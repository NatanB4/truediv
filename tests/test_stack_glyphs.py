"""Reuse corner grayscale and saturation across threshold attempts (stack_glyphs.CornerPlanes)."""
import cv2
import numpy as np

from truediv.stack_glyphs import CornerPlanes, _extract_glyphs, digit_candidates
from truediv.vision import VisionConfig


def _cell(seed=3):
    rng = np.random.default_rng(seed)
    cell = cv2.GaussianBlur(rng.integers(0, 120, (56, 56, 3), dtype=np.uint8), (3, 3), 0)
    cv2.putText(cell, "47", (2, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return cell


def test_planes_match_the_crop_computed_alone_at_any_size():
    cell = _cell()
    planes = CornerPlanes(cell)
    for roi_h, roi_w in ((15, 13), (22, 41), (50, 54), (3, 3)):  # the third extends past the cached corner: recompute a larger crop
        roi = np.ascontiguousarray(cell[:roi_h, :roi_w])
        gray, sat = planes.get(roi_h, roi_w)
        assert np.array_equal(gray, cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY))
        assert np.array_equal(sat, roi.max(axis=2).astype(np.int16) - roi.min(axis=2).astype(np.int16))


def test_digit_candidates_are_the_same_with_shared_planes():
    cfg = VisionConfig()
    for seed in range(4):
        cell = _cell(seed)
        planes = CornerPlanes(cell)
        for threshold in (cfg.digit_threshold, 120, 60):
            for height in (0.30, cfg.stack_roi_height_frac):
                alone = list(digit_candidates(cell, cfg, None, None, threshold, height))
                shared = list(digit_candidates(cell, cfg, None, None, threshold, height, planes))
                assert [(len(g), p) for g, p in alone] == [(len(g), p) for g, p in shared]
                for (ga, _), (gb, _) in zip(alone, shared):
                    assert all(a.x == b.x and a.y == b.y and np.array_equal(a.pixels, b.pixels) for a, b in zip(ga, gb))
                a, b = _extract_glyphs(cell, cfg, threshold=threshold), _extract_glyphs(cell, cfg, threshold=threshold,
                                                                                          planes=planes)
                assert a[1:] == b[1:] and len(a[0]) == len(b[0])
