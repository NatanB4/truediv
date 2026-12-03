"""NCC do leitor monetário quando há pixels encobertos em posições da captura."""

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

FLAT_SPREAD = 1.0  # desvio (soma sobre a máscara) abaixo disso = janela lisa, sem NCC


def visible_scores(region: np.ndarray, blocked: np.ndarray, size: int,
                   templates: np.ndarray, masks: np.ndarray) -> np.ndarray:
    """Compara cada arte só nos pixels livres para cada deslocamento do ícone."""
    shape = (size, size, 3)
    windows = sliding_window_view(region.astype(np.float32), shape).reshape(-1, 1, size * size * 3)
    visible = ~sliding_window_view(blocked, (size, size)).reshape(-1, 1, size * size).repeat(3, axis=2)
    scores = []
    for start in range(0, len(templates), 32):  # limita o tamanho dos tensores de janela × arte × pixel
        art = templates[None, start:start + 32]
        alpha = masks[None, start:start + 32]
        weights = alpha & visible
        count = weights.sum(axis=2)
        denom = np.maximum(count, 1)
        pixels = windows * weights
        icons = art * weights
        sum_pixels, sum_icons = pixels.sum(axis=2), icons.sum(axis=2)
        var_pixels = np.einsum('waf,waf->wa', pixels, pixels) - sum_pixels ** 2 / denom
        var_icons = np.einsum('waf,waf->wa', icons, icons) - sum_icons ** 2 / denom
        cov = np.einsum('waf,waf->wa', pixels, icons) - sum_pixels * sum_icons / denom
        ncc = cov / np.sqrt(np.maximum(var_pixels * var_icons, 1e-12))
        enough = (count > 0) & (2 * count >= alpha.sum(axis=2))
        valid = enough & (var_pixels > FLAT_SPREAD ** 2) & (var_icons > 0.0)
        scores.append(np.where(valid, np.clip(ncc, -1.0, 1.0), -1.0).max(axis=0))
    return np.concatenate(scores)
