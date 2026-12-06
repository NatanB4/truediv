"""Refinements after currency reader NCC: Roman numeral variants and twins.

- VariantResolver: name families with a common base name (without Greater/Perfect/
  "(Level N)") and the SAME art (same hash or 32x32 NCC >= SAME_ART). Examples: Regal Orb /
  Greater Regal Orb / Perfect Regal Orb, and Uncut Skill Gem (Level 1..20). Determine the member from
  the corner numeral (roman.read_level): "(Level N)" = N, Greater = II, Perfect = III.
  Uncut gems without a reliable numeral stay pending. Normal waystones have distinct art per tier, so are excluded here.
- TwinTieBreaker: the reader's NCC hides the corners (stack count, uses, tier), but the corner emblem
  distinguishes reliquary key icons. Between twin icons (32x32 NCC
  >= TWIN), compare again without masking corners. Replace only with a clear lead.
- Waystones (in MoneyReader): each tier has its own art (old trade/RePoE art and
  new poe2db art compete as the same item). A tier numeral changes the tier only
  when art for the read tier ties with the winner (identical or nearly identical art).

The criteria were evaluated on development inventories.
"""

import hashlib
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from .image_file import read_image
from .level_families import LEVEL, cheapest
from .roman import read_level

PREFIX = {"Greater ": 2, "Perfect ": 3}
SAME_ART = 0.95
TWIN = 0.90
TWIN_MARGIN = 0.02
EMBLEM_SPREAD = 40  # Difference (0-255) between twin artworks for the pixel to count as an emblem.
EMBLEM_MIN_PIXELS = 40


def numeral_of(name: str) -> int | None:
    m = LEVEL.search(name)
    if m:
        return int(m.group(1))
    return next((n for p, n in PREFIX.items() if name.startswith(p)), None)


def base_name(name: str) -> str:
    name = LEVEL.sub("", name)
    return next((name[len(p):] for p in PREFIX if name.startswith(p)), name)


def _rgba(path: Path) -> np.ndarray | None:
    img = read_image(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
    return img


def thumb(path: Path) -> np.ndarray | None:
    """Centered, normalized 32x32 grayscale thumbnail (art on black)."""
    img = _rgba(path)
    return None if img is None else thumb_rgba(img)


def thumb_rgba(img: np.ndarray) -> np.ndarray:
    rgb = (img[:, :, :3] * (img[:, :, 3:] / 255.0)).astype(np.uint8)
    return _normalized_thumb(cv2.cvtColor(rgb, cv2.COLOR_BGR2GRAY))


def outline_thumb_rgba(img: np.ndarray) -> np.ndarray:
    """Normalized thumbnail of the icon's original alpha."""
    return _normalized_thumb(img[:, :, 3])


def _normalized_thumb(channel: np.ndarray) -> np.ndarray:
    vector = cv2.resize(channel, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    vector -= vector.mean()
    return vector / (np.linalg.norm(vector) + 1e-6)


class VariantResolver:
    # Quote for a name (div), wired by UniqueReader. In families such as Flux, with no
    # readable Roman numeral or a level absent from the family, use the cheapest member (level_families). Without
    # a quote provider (measurements), use the lowest level as before.
    price: Callable[[str], float | None] | None = None

    def __init__(self, named_icons, thumbs: dict | None = None) -> None:
        """named_icons: (name, icon path) for currency art."""
        icon: dict[str, Path] = {}
        for name, path in named_icons:
            if Path(path).exists() and not name.startswith("[DNT"):
                icon.setdefault(name, Path(path))
        groups: dict[str, list[str]] = {}
        for name in icon:
            groups.setdefault(base_name(name), []).append(name)
        thumbs = thumbs if thumbs is not None else {}
        self.family: dict[str, dict[int | None, str]] = {}
        for names in groups.values():
            if len(names) < 2:
                continue
            digest = {n: hashlib.sha256(icon[n].read_bytes()).hexdigest() for n in names}
            for n in names:
                if n not in thumbs:
                    thumbs[n] = thumb(icon[n])
            parent = {n: n for n in names}

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    ta, tb = thumbs[a], thumbs[b]
                    if digest[a] == digest[b] or (ta is not None and tb is not None and float(ta @ tb) >= SAME_ART):
                        parent[find(a)] = find(b)
            comps: dict[str, list[str]] = {}
            for n in names:
                comps.setdefault(find(n), []).append(n)
            for comp in comps.values():
                members: dict[int | None, str] = {}
                for n in sorted(comp, key=len):
                    members.setdefault(numeral_of(n), n)
                if len(members) >= 2:
                    for n in comp:
                        self.family[n] = members

    def resolve(self, name: str, cell: np.ndarray) -> str:
        """Member from the corner numeral. With identical art, NCC chose an arbitrary member, sometimes the highest
        (measurement sample: Exalted Orb → Perfect, Uncut L14 → L20).
        - Greater/Perfect (base has no numeral): with no readable numeral, use the base.
        - Only "(Level N)": without a readable numeral, or with a level absent from the family, take the cheapest by
          quote (`price`). Without a quote, take the lowest level. Level 1 Uncut Skill Gem was quoted at 0.78 div and the cheapest
          at 0.0016, so the lowest level is not the cheapest."""
        members = self.family.get(name)
        if not members:
            return name
        level = read_level(cell)
        if None in members:
            return members[None] if level is None else members.get(level, name)
        if level in members:
            return members[level]
        if self.price is None:
            return members[min(members)] if level is None else name
        return cheapest(members, self.price)

    def uncut_level(self, name: str, cell: np.ndarray) -> str | None:
        """A gem level must come from the visible numeral because its art is shared."""
        level = read_level(cell, dimmed=True, strict=True)
        members = self.family.get(name)
        if members:
            return members.get(level)
        return name if level is not None and level == numeral_of(name) else None


class TwinTieBreaker:
    def __init__(self, arts, thumbs: dict | None = None) -> None:
        """arts: currency Art (name, path)."""
        thumbs = thumbs if thumbs is not None else {}
        self.arts, vectors = [], []
        for a in arts:
            t = thumbs.get(a.name)
            if t is None:
                t = thumbs[a.name] = thumb(a.path)
            if t is not None:
                self.arts.append(a)
                vectors.append(t)
        self.thumbs = np.stack(vectors) if vectors else np.zeros((0, 1024), np.float32)
        self.by_name: dict[str, list[int]] = {}
        for i, a in enumerate(self.arts):
            self.by_name.setdefault(a.name, []).append(i)  # One name can have several artworks (old and new).
        self._templates: dict = {}
        self._plans: dict = {}  # (name, size) -> what does not depend on the crop (_plan).

    def _template(self, i: int, size: int):
        key = (i, size)
        if key not in self._templates:
            t = cv2.resize(_rgba(self.arts[i].path), (size, size), interpolation=cv2.INTER_AREA)
            self._templates[key] = (np.ascontiguousarray(t[:, :, :3]), cv2.merge([(t[:, :, 3] > 160).astype(np.uint8)] * 3))
        return self._templates[key]

    def resolve(self, art, region: np.ndarray, size: int):
        """Returns the winning Art among twins (the original if none wins by a clear lead).

        Compare ONLY pixels where candidate artworks differ (the corner emblem on reliquary keys:
        Twilight's white star vs. Arbiter's red orb), by name and using each name's best
        art. The lead on the emblem is ~0.10, versus 0.007–0.045 on the
        whole art. Identical artworks have no differing pixels, so keep the
        original (Djinn / Test of Strength Barya)."""
        plan = self._plan(art.name, size)
        if plan is None:
            return art
        names, temps, mask3 = plan
        best: dict[str, tuple[float, int]] = {}
        for n in names:
            for j in self.by_name[n]:
                res = cv2.matchTemplate(region, temps[j][0], cv2.TM_CCOEFF_NORMED, mask=mask3)
                res[~np.isfinite(res)] = -1
                best[n] = max(best.get(n, (-2.0, j)), (float(res.max()), j))
        mine = best.pop(art.name)[0]
        value, j = max(best.values())
        return self.arts[j] if value > mine + TWIN_MARGIN else art

    def _plan(self, name: str, size: int):
        """Rivals, templates, and emblem mask for a name. They depend only on name and size, so compute them
        once (formerly on every reading). None if there is no rival or no distinguishing emblem."""
        key = (name, size)
        if key not in self._plans:
            self._plans[key] = self._build_plan(name, size)
        return self._plans[key]

    def _build_plan(self, name: str, size: int):
        own = self.by_name.get(name)
        if not own:
            return None
        sims = (self.thumbs @ self.thumbs[own].T).max(axis=1)
        rivals = sorted({self.arts[j].name for j in np.flatnonzero(sims >= TWIN)} - {name})
        if not rivals:
            return None
        names = [name] + rivals
        ids = [j for n in names for j in self.by_name[n]]
        temps = {j: self._template(j, size) for j in ids}
        stack = np.stack([temps[j][0].astype(np.int16) for j in ids])
        solid = np.all(np.stack([temps[j][1][:, :, 0] > 0 for j in ids]), axis=0)
        spread = (stack.max(axis=0) - stack.min(axis=0)).max(axis=2)
        mask = ((spread > EMBLEM_SPREAD) & solid).astype(np.uint8)
        if int(mask.sum()) < EMBLEM_MIN_PIXELS:
            return None  # Identical or nearly identical art. Nothing distinguishes them, so keep the original reading.
        return names, temps, cv2.merge([mask] * 3)
