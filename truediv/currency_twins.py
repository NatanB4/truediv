"""Desempate entre ícones gêmeos do catálogo (runas, essências, líquidos da mesma família).

A correlação global quase empata entre ícones que só diferem no glifo da runa ou na cor do
cristal/líquido. Aqui cada par perto do melhor é comparado só nos pixels onde os dois ícones
diferem, numa resolução maior que a canônica e com correlação conjunta dos três canais
(a cor conta, ao contrário do detalhe passa-alta). Cantos de texto (pilha e tier) ficam de fora.
"""

from __future__ import annotations

import cv2
import numpy as np

SIZE = 64
_SHIFT = 3
_MIN_DIFF = 0.035  # diferença mínima (0–1, norma dos 3 canais) para um pixel entrar na comparação
_DIFF_QUANTILE = 0.80  # e só os 20% de pixels que mais diferem
_MIN_PIXELS = 24  # menos que isso: arte idêntica, nada a desempatar
_MIN_LEAD = 0.04  # vantagem da correlação no detalhe para trocar o vencedor


def _signal(bgr: np.ndarray) -> np.ndarray:
    return cv2.GaussianBlur(bgr.astype(np.float32) / 255, (0, 0), 0.8)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 1e-9 else 0.0


class TwinResolver:
    def __init__(self, icons: list[np.ndarray | None], background_bgr: np.ndarray) -> None:
        self._templates: list[np.ndarray | None] = []
        self._alpha: list[np.ndarray | None] = []
        self._gray: list[np.ndarray | None] = []
        for rgba in icons:
            if rgba is None:
                self._templates.append(None)
                self._gray.append(None)
                self._alpha.append(None)
                continue
            rgba = cv2.resize(rgba, (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
            alpha = rgba[:, :, 3:4] / 255
            bgr = rgba[:, :, 2::-1] * alpha + background_bgr * (1 - alpha)  # PNG em RGBA
            self._templates.append(_signal(bgr))
            self._gray.append(cv2.cvtColor(self._templates[-1], cv2.COLOR_BGR2GRAY))
            self._alpha.append(alpha[:, :, 0] > 0.3)
        y, x = np.indices((SIZE, SIZE))
        corners = ((y < SIZE * 0.36) & (x < SIZE * 0.60)) | ((y >= SIZE * 0.67) & (x >= SIZE * 0.66))
        self._valid = ~corners
        self._pairs: dict[tuple[int, int], np.ndarray | None] = {}

    def _diff_mask(self, a: int, b: int) -> np.ndarray | None:
        key = (min(a, b), max(a, b))
        if key not in self._pairs:
            ta, tb = self._templates[a], self._templates[b]
            mask = None
            if ta is not None and tb is not None:
                diff = np.linalg.norm(ta - tb, axis=2)
                region = self._valid & (self._alpha[a] | self._alpha[b])
                if region.any():
                    cut = max(_MIN_DIFF, float(np.quantile(diff[region], _DIFF_QUANTILE)))
                    picked = region & (diff >= cut)
                    mask = picked if picked.sum() >= _MIN_PIXELS else None
            self._pairs[key] = mask
        return self._pairs[key]

    def _aligned(self, cell_bgr: np.ndarray, anchor: int) -> np.ndarray | None:
        """Sinal da célula no deslocamento (±3 px a 64 px) que melhor alinha com o ícone âncora."""
        template = self._templates[anchor]
        if template is None:
            return None
        big = _signal(cv2.resize(cell_bgr, (SIZE + 2 * _SHIFT, SIZE + 2 * _SHIFT), interpolation=cv2.INTER_AREA))
        # Alinha em cinza, sem máscara (barato); a comparação de cor vem depois.
        scores = cv2.matchTemplate(cv2.cvtColor(big, cv2.COLOR_BGR2GRAY), self._gray[anchor], cv2.TM_CCOEFF_NORMED)
        _, _, _, (dx, dy) = cv2.minMaxLoc(scores)
        return big[dy:dy + SIZE, dx:dx + SIZE]

    def resolve(self, cell_bgr: np.ndarray, ranked: list[int]) -> int:
        """Vencedor entre candidatos ordenados pela correlação global (o 1º é o atual)."""
        winner = ranked[0]
        patch = self._aligned(cell_bgr, winner)
        if patch is None:
            return winner
        for other in ranked[1:]:
            mask = self._diff_mask(winner, other)
            if mask is None:
                continue
            cell = patch[mask]
            if _ncc(cell, self._templates[other][mask]) - _ncc(cell, self._templates[winner][mask]) >= _MIN_LEAD:
                winner = other
        return winner
