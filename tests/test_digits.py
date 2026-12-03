from __future__ import annotations

import cv2
import numpy as np
import pytest

from truediv.digits import DigitClassifier, features


def _glyph(digit: int, scale: float, thickness: int) -> np.ndarray:
    canvas = np.zeros((40, 30), np.uint8)
    cv2.putText(canvas, str(digit), (4, 32), cv2.FONT_HERSHEY_SIMPLEX, scale, 255, thickness, cv2.LINE_AA)
    return canvas


def _classifier() -> DigitClassifier:
    vectors, labels = [], []
    for digit in range(10):
        for scale, thickness in ((1.0, 2), (0.9, 2), (1.1, 3)):
            vectors.append(features(_glyph(digit, scale, thickness)))
            labels.append(digit)
    return DigitClassifier(np.stack(vectors), np.array(labels))


def test_classifies_unseen_size_of_each_digit() -> None:
    knn = _classifier()
    for digit in range(10):
        found = knn.classify(_glyph(digit, 0.95, 2))
        assert found is not None and found[0] == digit
        assert 0.0 < found[1] <= 1.0001


def test_empty_component_is_rejected() -> None:
    assert _classifier().classify(np.zeros((10, 8), np.uint8)) is None


def test_load_missing_file_returns_none(tmp_path) -> None:
    assert DigitClassifier.load(tmp_path / "nao-existe.npz") is None


def test_rejects_too_few_exemplars() -> None:
    with pytest.raises(ValueError):
        DigitClassifier(np.zeros((2, 4), np.float32), np.array([1, 2]))
