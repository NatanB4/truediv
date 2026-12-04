"""Compares color and contours at the center of icons with similar silhouettes."""

import cv2
import numpy as np

_MIN_SILHOUETTE_SIMILARITY = 0.70
_NEAR_IDENTICAL_SILHOUETTE = 0.95
_MIN_DETAIL_CORRELATION = 0.86
_NEAR_IDENTICAL_DETAIL_CORRELATION = 0.95
_MIN_DETAIL_LEAD = 0.10


def _normalized_vectors(pixels: np.ndarray) -> np.ndarray:
    centered = pixels - pixels.mean(axis=1, keepdims=True)
    vectors = centered.reshape(len(centered), -1)
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-6)


def _detail_signal(linear: np.ndarray) -> np.ndarray:
    # Removes smooth lighting variation and preserves contours and color by channel.
    return linear - cv2.GaussianBlur(linear, (0, 0), 1.6)


class IconDetails:
    def __init__(
        self,
        templates: list[tuple[np.ndarray, np.ndarray]],
        valid_pixels: np.ndarray,
        border: int,
        patch_crop: int,
        shifts: list[tuple[int, int, int, int]],
    ) -> None:
        y, x = np.indices(valid_pixels.shape)
        template_size = valid_pixels.shape[0]
        center = (template_size - 1) / 2
        radius = (template_size + 2 * border) * 0.21
        region = ((y - center) ** 2 + (x - center) ** 2 <= radius**2) & valid_pixels
        rows, cols = np.nonzero(region)
        self._shift_rows = rows + patch_crop + np.array([y0 for y0, _, _, _ in shifts])[:, None]
        self._shift_cols = cols + patch_crop + np.array([x0 for _, _, x0, _ in shifts])[:, None]

        if len(templates) < 2 or not rows.size:
            self._neighbors = [np.empty(0, dtype=np.intp) for _ in templates]
            return

        silhouettes = _normalized_vectors(np.stack([shape[valid_pixels] for shape, _ in templates]))
        self._similarities = silhouettes @ silhouettes.T
        self._neighbors = [np.flatnonzero(row >= _MIN_SILHOUETTE_SIMILARITY) for row in self._similarities]
        details = np.stack([_detail_signal(linear)[rows + border, cols + border] for _, linear in templates])
        self._details = _normalized_vectors(details)

    def silhouette_similarity(self, a: int, b: int) -> float:
        """Similarity between silhouettes of two templates (1 = identical). 0 without data."""
        similarities = getattr(self, "_similarities", None)
        return 0.0 if similarities is None else float(similarities[a, b])

    def challenger(self, winner: int, linear_cell: np.ndarray) -> int | None:
        neighbors = self._neighbors[winner]
        if len(neighbors) < 2:
            return None

        pixels = _detail_signal(linear_cell)[self._shift_rows, self._shift_cols]
        scores = (self._details[neighbors] @ _normalized_vectors(pixels).T).max(axis=1)
        best = int(np.argmax(scores))
        candidate = int(neighbors[best])
        if candidate == winner:
            return None

        # A near-identical icon replaces the original only if the detail is well preserved.
        minimum = _MIN_DETAIL_CORRELATION
        if self._similarities[winner, candidate] >= _NEAR_IDENTICAL_SILHOUETTE:
            minimum = _NEAR_IDENTICAL_DETAIL_CORRELATION
        score = scores[best]
        scores[best] = -1
        return candidate if score >= minimum and score - scores.max() >= _MIN_DETAIL_LEAD else None
