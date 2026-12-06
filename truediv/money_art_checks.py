"""Confirm easily confused currencies with evidence outside their shared artwork."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cv2
import numpy as np

from .dimmed import brighten

if TYPE_CHECKING:
    from .money_reader import Art, MoneyReader

SPLINTER = "Splinter of Esh"
INVITATION = "Kulemak's Invitation"
RIB_PAIR = ("Preserved Rib", "Gnawed Rib")
RUNE_PAIR = ("Lesser Inspiration Rune", "Inspiration Rune")
OMEN_PAIR = ("Omen of Sinistral Annulment", "Omen of Dextral Coronation")
RIVALS = {name: other for a, b in (RIB_PAIR, RUNE_PAIR, OMEN_PAIR) for name, other in ((a, b), (b, a))}
VETO_NAMES = frozenset(RIVALS) | {SPLINTER, INVITATION}
GEM_ART_MIN = 0.80
RUNE_RIM_LEAD = 0.08


def requires_identity_review(original: str | None, candidate: str) -> bool:
    """A replacement for a guarded top read is an unconfirmed suggestion."""
    return original != candidate and original in VETO_NAMES


def rune_rim(icon: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Keep the outer ring, where the rune artwork shows its tier."""
    size = icon.shape[0]
    axis = np.arange(size) - (size - 1) / 2
    radius = np.hypot(axis[:, None], axis)
    rim = (radius >= size * 0.36) & (radius < size * 0.52)
    return np.ascontiguousarray(icon[:, :, :3]), (rim & mask & (icon[:, :, 3] > 160)).astype(np.uint8)


class ArtChecks:
    def __init__(self, reader: MoneyReader, images: dict[str, np.ndarray], mask: np.ndarray,
                 gem_images: dict) -> None:
        from .liquid_color import saturated_color

        self.reader = reader
        s = reader.size
        self.mask = mask
        self.rims = {}
        self.colors = {}
        self.gem_tops = {}
        top = round(s * 0.65)
        for path, icon in gem_images.items():
            opaque = (icon[:top, :, 3] > 160) & mask[:top]
            self.gem_tops[path] = np.ascontiguousarray(icon[:top, :, :3]), opaque.astype(np.uint8)
        for name, icon in images.items():
            rgb = np.ascontiguousarray(icon[:, :, :3])
            opaque = icon[:, :, 3] > 160
            if name in RUNE_PAIR:
                self.rims[name] = rune_rim(icon, mask)
            if name in OMEN_PAIR:
                color = saturated_color(rgb, mask & opaque)
                if color is not None:
                    self.colors[name] = color

    def invitation(self, region: np.ndarray, score: float, other: float) -> tuple[Art, float] | None:
        """Check the invitation explicitly before accepting a weak legacy splinter match."""
        rows = self.reader._money_by_name.get(INVITATION)
        if not rows:
            return None
        rival = self.reader._fine(region, rows)
        if rival >= max(score + 0.05, other + 0.10, 0.60):
            return self.reader.by_name[INVITATION], rival
        return None

    def rival(self, region: np.ndarray, name: str) -> tuple[Art, float] | None:
        other = RIVALS.get(name)
        if other not in self.reader.by_name or name not in self.reader.by_name:
            return None
        mine = self.reader._money_by_name[name]
        theirs = self.reader._money_by_name[other]
        scores = self.reader.fine_scores(region, mine + theirs)
        own, rival = float(scores[:len(mine)].max()), float(scores[len(mine):].max())
        if rival < max(0.60, own - 0.05):
            return None
        if name in RIB_PAIR:
            supported = rival >= own + 0.05
        elif name in self.rims and other in self.rims:
            support, opposing = (self._rim_score(region, item) for item in (other, name))
            supported = support >= max(0.60, opposing + RUNE_RIM_LEAD)
        else:
            supported = self._color_confirms(region, name, other)
        return (self.reader.by_name[other], rival) if supported else None

    def _rim_score(self, region: np.ndarray, name: str) -> float:
        icon, mask = self.rims[name]
        return self._score(region, icon, mask)

    def gem_top(self, region: np.ndarray, art: Art) -> float:
        """Confirm the gem above a long numeral that crossed the normal corner mask."""
        icon, mask = self.gem_tops[art.path]
        return self._score(region[:region.shape[0] - self.reader.size + icon.shape[0]], icon, mask)

    @staticmethod
    def _score(region: np.ndarray, icon: np.ndarray, mask: np.ndarray) -> float:
        scores = cv2.matchTemplate(region, icon, cv2.TM_CCOEFF_NORMED, mask=mask)
        return float(scores[np.isfinite(scores)].max(initial=-1))

    def _color_confirms(self, region: np.ndarray, name: str, other: str) -> bool:
        from .liquid_color import saturated_color
        from .money_reader import PAD

        if name not in self.colors or other not in self.colors:
            return False
        cell = region[PAD:-PAD, PAD:-PAD]
        cell = cv2.resize(cell, (self.reader.size, self.reader.size), interpolation=cv2.INTER_AREA)
        observed = saturated_color(cell, self.mask)
        if observed is None:
            observed = saturated_color(brighten(cell), self.mask)
        if observed is None:
            return False
        near = float(np.linalg.norm(observed - self.colors[other]))
        far = float(np.linalg.norm(observed - self.colors[name]))
        return near <= 15 and far - near >= 15
