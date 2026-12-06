"""Suggest out-of-catalog twins and confirm them with corroborating artwork.

The currency reader (vision.py) knows only the poe.ninja catalog. An item outside it with the same
silhouette and a different color (red Omen of Corruption vs. purple Omen of Dextral Annulment, Omen of Secret
Compartments vs. Omen of the Hunt, or runes and essences with different glyphs or colors absent from the catalog)
is confidently read as its catalog twin.

MoneyReader selects candidates outside the currency catalog by grayscale similarity. For
runes, screening also admits similar alpha outlines when artworks belong to the same family
or meet a lower grayscale threshold. Fine color NCC compares the reading and candidates with the
number corners masked. A twin needs the currency threshold and a lead in correlation (LEAD)
to become a suggestion. Color, coarse artwork, or details of the rune glyph or rim must corroborate
it before it replaces the catalog match.

Color-only twin (essences of the same tier, with the same art in a different shade): the correct match wins fine NCC by little
(0.018–0.048), below LEAD. With a smaller margin (COLOR_LEAD), the twin still replaces the reading if cell color
(a*, b* of saturated pixels, as in liquid_color) is close to its icon and far from the read icon.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .currency_twins import TwinResolver
from .dimmed import brighten, is_dimmed
from .image_file import read_image
from .liquid_color import SIZE, saturated_color
from .money_art_checks import RIVALS, RUNE_PAIR, RUNE_RIM_LEAD, VETO_NAMES, ArtChecks, rune_rim
from .money_reader import MONEY_MIN, PAD, Art, MoneyHit, MoneyReader, _rgba, cell_region
from .money_variants import base_name
from .pixel_cache import pixel_key

_MISSING = object()  # Confirmation may be None (keep the catalog reading). The cache stores both.

# Chosen on the 0.6–0.85 × 0.00–0.12 grid in a measurement sample (frozen labels). At LEAD 0.03, one correct reading
# changed. At 0.05, none changed (12 of 19 catalog errors corrected). Measured in
# The evaluation compares the normal reading with the version that leaves corners unmasked.
TWIN_MIN = 0.80  # Similarity of 32x32 thumbnails (grayscale or, for runes, alpha).
# Across the 10,080 rune pairs between catalogs, 0.65 is the first cutoff in 0.01 steps
# that halves alpha-only inclusions (1,308 to 638) while preserving the 45 in the same family.
RUNE_GRAY_MIN = 0.65
LEAD = 0.05  # Fine NCC lead of the twin over the catalog reading.
# Smaller lead when color confirms. Calibrated on 630 catalog readings with an out-of-catalog twin from
# labeled sets in measurement samples (2026-11-27). Between leads of 0.015 and 0.05 there are 12 cells, all
# essences, with color distance of 1.3–4.3 to the twin and 11.7–16.9 to the reading (9 wrong per the label. In the other 3, the switch
# contradicts the label and needs adjudication). The highest lead for a correct reading outside these is 0.002. LEAD 0.05
# came from one of those 3 (labeled Flames in the measurement sample). This rule only applies among essences on non-dimmed cells
# (_is_essence). In the 439 parity inventories, it switches cells not seen in calibration, including 4 Perfect
# Essence of Electricity cells that become the Mind.
COLOR_LEAD = 0.015
COLOR_NEAR, COLOR_GAP = 6.0, 6.0  # Maximum color distance to the twin and minimum lead over the distance to the original match.


def _is_essence(name: str) -> bool:
    """The color rule only applies among essences (reader review, 2026-11-27). Emotion liquids stay with
    liquid_color (color separates Contempt and Ferocity poorly). Dimmed cells are excluded because the
    brightened cell's color is unreliable (a dimmed Greater Essence of Enhancement
    passed the color check for Battle)."""
    return "Essence of" in name


def _rune_outlines(
    arts: list[Art], indices: list[int], cached: dict[Path, np.ndarray],
) -> tuple[list[int], np.ndarray, np.ndarray]:
    """Positions, outlines, and base names of runes in the artwork comparison list."""
    positions, outlines, families = [], [], []
    for position, index in enumerate(indices):
        art = arts[index]
        if art.kind == "Runes":
            positions.append(position)
            outlines.append(cached[art.path])
            families.append(base_name(art.name.removeprefix("Lesser ")))
    return positions, np.array(outlines, dtype=np.float32), np.array(families)


class OutsideTwins:
    def __init__(self, reader: MoneyReader, catalog_names: set[str] | None = None) -> None:
        """`catalog_names`: names from the app currency catalog. Without it, derive from reader art:
        an ID without ':' comes from the app catalog (money_arts, same criterion as UniqueReader.describe)."""
        self.reader = reader
        if catalog_names is None:
            catalog_names = {a.name for a in reader.arts if a.money and a.item_id and ":" not in a.item_id}
        self.rows: dict[str, list[int]] = {}  # Name -> MoneyReader rows (currency art).
        for k, a in enumerate(reader.arts):
            if a.money:
                self.rows.setdefault(a.name, []).append(k)
        self.outside: dict[str, list[str]] = {}
        self._colors: dict[int, np.ndarray | None] = {}  # MoneyReader row -> icon color, on demand.
        self._rune_icons: dict[Path, np.ndarray] = {}
        self._rims: dict[Path, tuple[np.ndarray, np.ndarray]] = {}
        self._corner = np.ones((SIZE, SIZE), bool)
        self._corner[:18, :20] = False  # Stack count (same corner as liquid_color).
        twins = reader.twins
        if twins is None or not len(twins.arts):
            return
        inside = [i for i, a in enumerate(twins.arts) if a.name in catalog_names and a.name in self.rows]
        out = [j for j, a in enumerate(twins.arts) if a.name not in catalog_names and a.name in self.rows]
        if not inside or not out:
            return
        gray = twins.thumbs[inside] @ twins.thumbs[out].T
        similar = gray >= TWIN_MIN
        rune_in, outlines_in, families_in = _rune_outlines(twins.arts, inside, reader.rune_outlines)
        rune_out, outlines_out, families_out = _rune_outlines(twins.arts, out, reader.rune_outlines)
        if rune_in and rune_out:
            pairs = np.ix_(rune_in, rune_out)
            alpha = outlines_in @ outlines_out.T
            same_family = families_in[:, None] == families_out
            similar[pairs] |= (alpha >= TWIN_MIN) & (same_family | (gray[pairs] >= RUNE_GRAY_MIN))
        for row, i in zip(similar, inside):  # One name can have several artworks. Any pair counts.
            x = twins.arts[i].name
            ys = {twins.arts[out[j]].name for j in np.flatnonzero(row)}
            if ys:
                self.outside[x] = sorted(set(self.outside.get(x, [])) | ys)

    def confirm(self, region: np.ndarray, name: str) -> MoneyHit | None:
        """Return a twin as a pending suggestion or a confirmed replacement, or keep the catalog reading with None.
        `region`: cell_region of the reference grid."""
        if name in RIVALS and self.reader.art_checks:
            correction = self.reader.art_checks.rival(region, name)
            if correction:
                art, score = correction
                return MoneyHit(art, score, -1.0, identity_pending=True)
        ys = self.outside.get(name)
        if not ys:
            return None
        cell = region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD]
        original_region = region
        dimmed = is_dimmed(cell)
        if dimmed:  # Color of cell dimmed by the search filter (dimmed.py). Compare the brightened version.
            region = brighten(region, cell)
        mine = self.rows[name]
        theirs = [r for y in ys for r in self.rows[y]]
        ncc = self.reader.fine_scores(region, mine + theirs)  # One calculation for the original match and the twins.
        own, best = float(ncc[:len(mine)].max()), int(np.argmax(ncc[len(mine):]))
        score = float(ncc[len(mine) + best])
        art: Art = self.reader.arts[theirs[best]]
        if score < MONEY_MIN:
            return None
        small_lead = score < own + LEAD
        if small_lead and (score < own + COLOR_LEAD or not (_is_essence(name) and _is_essence(art.name))):
            return None
        candidates = self.rows[art.name]
        by_color = small_lead and not dimmed and self._color_confirms(region, mine, candidates)
        if small_lead and not by_color:
            return None
        if art.name in RIVALS and self.reader.art_checks:
            correction = self.reader.art_checks.rival(region, art.name)
            if correction:
                art, score = correction
                return MoneyHit(art, score, -1.0, identity_pending=True)
        corroborated = False
        if name not in VETO_NAMES:
            if art.name in RUNE_PAIR and self.reader.art_checks:
                # A close tier rival has to lose on the rim, independently of the initial catalog name.
                evidence = self.reader.art_checks.rival(region, RIVALS[art.name])
                corroborated = evidence is not None and evidence[0].name == art.name
            elif art.name not in VETO_NAMES:
                original, official = (self.reader.arts[rows[0]] for rows in (mine, candidates))
                corroborated = (
                    by_color or self._coarse_confirms(region, mine, candidates)
                    or (not dimmed and self._color_confirms(region, mine, candidates))
                    or self._rune_confirms(original_region, original, official)
                )
        return MoneyHit(art, score, -1.0, identity_pending=not corroborated)

    def _rune_confirms(self, region: np.ndarray, original: Art, candidate: Art) -> bool:
        if original.kind != "Runes" or candidate.kind != "Runes":
            return False
        paths = original.path, candidate.path
        for path in paths:
            if path not in self._rune_icons:
                icon = _rgba(path)
                if icon is None:
                    return False
                self._rune_icons[path] = cv2.cvtColor(icon, cv2.COLOR_BGRA2RGBA)
        cell = region[PAD:-PAD, PAD:-PAD]
        background = np.median(cell[:3, :3], axis=(0, 1))
        resolver = TwinResolver([self._rune_icons[path] for path in paths], background)
        if resolver.supports(cell, 0, 1, MONEY_MIN):
            return True
        # The rim distinguishes a Lesser rune when the central glyph match is obscured.
        if original.name.startswith("Lesser ") == candidate.name.startswith("Lesser "):
            return False
        checks = self.reader.art_checks
        for path in paths:
            if path not in self._rims:
                icon = cv2.cvtColor(self._rune_icons[path], cv2.COLOR_RGBA2BGRA)
                size = self.reader.size
                self._rims[path] = rune_rim(cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA), checks.mask)
        opposing, support = (ArtChecks._score(region, *self._rims[path]) for path in paths)
        return support >= max(MONEY_MIN, opposing + RUNE_RIM_LEAD)

    def _coarse_confirms(self, region: np.ndarray, mine: list[int], twin: list[int]) -> bool:
        """The candidate also needs a lead in the coarse artwork screening."""
        size = self.reader.size
        y, x = (region.shape[0] - size) // 2, (region.shape[1] - size) // 2
        rows = np.asarray(mine + twin)
        (scores,) = self.reader._coarse_rows([region[y:y + size, x:x + size]], rows)
        score = scores[len(mine):].max()
        return score >= max(MONEY_MIN, scores[:len(mine)].max() + LEAD)

    def _icon_color(self, row: int) -> np.ndarray | None:
        if row not in self._colors:
            img = read_image(self.reader.arts[row].path, cv2.IMREAD_UNCHANGED)
            color = None
            if img is not None and img.ndim == 3 and img.shape[2] == 4:
                img = cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
                color = saturated_color(np.ascontiguousarray(img[:, :, :3]), img[:, :, 3] > 160)
            self._colors[row] = color
        return self._colors[row]

    def _color_confirms(self, region: np.ndarray, mine: list[int], twin: list[int]) -> bool:
        """Cell color is close to the twin's icon and far from the read icon (COLOR_NEAR, COLOR_GAP)."""
        cell = cv2.resize(region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD], (SIZE, SIZE),
                          interpolation=cv2.INTER_AREA)
        color = saturated_color(cell, self._corner)
        if color is None:
            return False

        def distance(rows: list[int]) -> float | None:
            found = [float(np.linalg.norm(color - c)) for c in map(self._icon_color, rows) if c is not None]
            return min(found) if found else None

        near, far = distance(twin), distance(mine)
        return near is not None and far is not None and near <= COLOR_NEAR and far - near >= COLOR_GAP

    def confirm_many(self, grid: np.ndarray, items, cache=None) -> dict[tuple[int, int], MoneyHit]:
        """Confirmed twins and pending suggestions by (row, column).
        `grid`: reference grid. `cache`: PixelLRU across captures."""
        out = {}
        for item in items:
            if not item.art_read or (item.name not in self.outside and item.name not in RIVALS):
                continue
            region = cell_region(grid, item.row, item.col)
            key = pixel_key(region, "gêmeo", item.name) if cache is not None else None
            hit = cache.get(key, _MISSING) if cache is not None else _MISSING
            if hit is _MISSING:
                hit = self.confirm(region, item.name)
                if cache is not None:
                    cache.put(key, hit)
            if hit is not None:
                out[(item.row, item.col)] = hit
        return out
