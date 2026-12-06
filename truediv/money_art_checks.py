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
REGAL_SHARD = "Regal Shard"
TWILIGHT_KEY = "Twilight Reliquary Key"
_BAND_BLUR = 1.25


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
                 gem_images: dict, retry_images: dict[int, np.ndarray]) -> None:
        from .liquid_color import saturated_color

        self.reader = reader
        s = reader.size
        self.mask = mask
        self.rims = {}
        self.colors = {}
        self.gem_tops = {}
        self.waystone_tops = {}
        self.key_bottoms = {}
        self.shard_shapes = {}
        self.invitation_centers = {}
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

        for k, icon in retry_images.items():
            art = reader.arts[k]
            rgb = np.ascontiguousarray(icon[:, :, :3])
            opaque = icon[:, :, 3] > 160
            if art.kind == "Waystone":
                self.waystone_tops[k] = self._band(rgb, opaque & mask, slice(0, top), blur=True)
            elif art.name.endswith("Reliquary Key"):
                self.key_bottoms[k] = self._band(rgb, opaque, slice(round(s * 0.28), s), blur=True)
            elif art.name.endswith(" Shard"):
                gray = cv2.cvtColor(rgb, cv2.COLOR_BGR2GRAY)
                self.shard_shapes[k] = gray, (opaque & mask).astype(np.uint8)
            elif art.name in (SPLINTER, INVITATION):
                self.invitation_centers[k] = self._band(rgb, opaque & mask, slice(round(s * 0.12), s), blur=False)

    def invitation(self, region: np.ndarray, score: float, other: float) -> tuple[Art, float] | None:
        """Check the invitation explicitly before accepting a weak legacy splinter match."""
        rows = self.reader._money_by_name.get(INVITATION)
        if not rows:
            return None
        rival = self.reader._fine(region, rows)
        if rival >= max(score + 0.05, other + 0.10, 0.60):
            return self.reader.by_name[INVITATION], rival
        return None

    def invitation_confirmed(self, region: np.ndarray, score: float) -> bool:
        if score < 0.73:
            return False
        support = self._fragment_score(region, INVITATION)
        splinter = self._fragment_score(region, SPLINTER)
        return support >= max(0.88, splinter + 0.15)

    def splinter_confirmed(self, region: np.ndarray) -> bool:
        if INVITATION not in self.reader.by_name or SPLINTER not in self.reader.by_name:
            return True
        invitation = self._fragment_score(region, INVITATION)
        support = self._fragment_score(region, SPLINTER)
        return support >= max(0.78, invitation + 0.08)

    def _fragment_score(self, region: np.ndarray, name: str) -> float:
        return max((self._band_score(region, self.invitation_centers[k])
                    for k in self.reader._money_by_name.get(name, ())), default=-1.0)

    def waystone_top(self, region: np.ndarray, row: int) -> float:
        return self._band_score(region, self.waystone_tops[row]) if row in self.waystone_tops else -1.0

    def retry_unread(self, region, coarse, hit):
        """Check two artworks whose useful evidence can be absent from the shortlist."""
        from .money_reader import MONEY_EQUIPMENT_LEAD, MONEY_MIN

        for name, screening_floor in ((REGAL_SHARD, 0.50), (TWILIGHT_KEY, 0.58)):
            rows = self.reader._money_by_name.get(name)
            if rows is None or coarse[rows].max() < screening_floor:
                continue
            score, k = self.reader._fine_best(region, rows)
            rival = hit.other if hit.art.name == name else max(hit.other, hit.score)
            if score <= max(MONEY_MIN, rival + MONEY_EQUIPMENT_LEAD):
                continue
            if name == REGAL_SHARD and self._shard_confirmed(region, rows):
                return self.reader.arts[k], score
            if name == TWILIGHT_KEY:
                emblem_score = self._key_score(region, rows)
                if emblem_score is not None:
                    return self.reader.arts[k], max(score, emblem_score)
        return None

    def _shard_confirmed(self, region: np.ndarray, rows: list[int]) -> bool:
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        scores = {k: self._score(gray, *template) for k, template in self.shard_shapes.items()}
        support = max(scores[k] for k in rows)
        rival = max((score for k, score in scores.items() if k not in rows), default=-1.0)
        return support >= max(0.74, rival + 0.10)

    def _key_score(self, region: np.ndarray, rows: list[int]) -> float | None:
        scores = {k: self._band_score(region, template) for k, template in self.key_bottoms.items()}
        support = max(scores[k] for k in rows)
        rival = max((score for k, score in scores.items() if k not in rows), default=-1.0)
        return support if support >= max(0.81, rival + 0.025) else None

    @staticmethod
    def _band(rgb: np.ndarray, opaque: np.ndarray, band: slice, *, blur: bool) -> tuple:
        icon = rgb[band]
        if blur:
            icon = cv2.GaussianBlur(icon, (0, 0), _BAND_BLUR)
        return icon, opaque[band].astype(np.uint8), band, blur

    def _band_score(self, region: np.ndarray, template: tuple) -> float:
        icon, mask, band, blur = template
        sample = region[band.start:region.shape[0] - self.reader.size + band.stop]
        if blur:
            sample = cv2.GaussianBlur(sample, (0, 0), _BAND_BLUR)
        return self._score(sample, icon, mask)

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
