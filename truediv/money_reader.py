"""Extended currency reader (deterministic, no ML), run after the currency catalog reader.

Reads only 1x1 cells the app currency reader did not recognize and that were not
identified as uniques: tablets, waystones by tier, and other 1x1 valuables from RePoE PoE 2.
Measured against the native ground truth: 69/69 valuables, 0 false matches (equipment,
ambiguous items, gems, or uniques), 12–16 ms per cell (tools/unique_experiment/exp_money/).

Each cell is compared by NCC with two groups of art:
  currency = app catalog + 1x1 valuables from RePoE (waystones, tablets, and so on)
  other    = 1x1 equipment (rings, amulets, utility flasks, jewels, Assassin Coins) and 1x1 uniques
A match counts as currency if it passes the NCC minimum and beats the highest non-currency NCC score by the required margin.
Two stages: 24x24 screening against the entire catalog (one matrix multiplication,
NCC masked by the icon's alpha, with blur before downscaling), then aligned
full-resolution NCC (±2 px) for the strongest candidates. Corners with numbers
(stack, tablet uses, or tier) are kept out of the comparison.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .base_catalog import bases_with_assassin_coins
from .cell_cover import KEY_SCORE_MAX, flat_cell, overlay_only, tinted_cell
from .contracts import WAYSTONE_LEVEL_PENDING
from .image_file import read_image
from .level_families import is_uncut_gem, level_of
from .money_art_checks import GEM_ART_MIN, INVITATION, RIVALS, SPLINTER, ArtChecks, requires_identity_review
from .money_mask import FLAT_SPREAD, visible_scores
from .money_variants import SAME_ART, TwinTieBreaker, VariantResolver, base_name, outline_thumb_rgba, thumb_rgba
from . import quote_age
from .quote_age import AgedPrices
from .roman import has_shaded_final_bar, read_level
from .unique_match import TOOLTIP_COVER, _with_border
from .dimmed import DIM_COARSE_MIN, brighten, is_dimmed, numeral
from .segmenter import COLS, ROWS

SCALE = 1.076  # 1x1: pixels of art in the cell / 47 px in the icon (measured on native captures).
COARSE = 24
BLUR = 2.5  # Blur sigma (native px) before screening. Art can be ~2 px off center.
PAD = 2  # Native pixels of padding around the cell (±2 px shift).
TOP = 8  # Screened candidates that advance to fine NCC (plus 6 from each group).
MONEY_MIN = 0.6
# Required lead over equipment: false matches up to 0.074 in development and correct matches
# from 0.23 in the rendered catalog.
MONEY_EQUIPMENT_LEAD = 0.10
WAYSTONE = re.compile(r"^Waystone \(Tier (\d+)\)$")
GEM_VETO, GEM_VETO_MARGIN = 0.80, 0.05  # Actual gem: 0.89–0.93. Actual unique or currency against a gem: <= 0.67.
TWIN_MAIN_TIE = 0.005  # Main NCC tie between twins (see _main_tie).
WAYSTONE_TIE = 0.05
WAYSTONE_MIN = 0.45  # Second chance using the tier's own art and the same lead over equipment.
POE1_CLASSES = {"AtlasUpgradeItem", "Incubator", "DelveSocketableCurrency", "DelveStackableSocketableCurrency",
                "IncursionItem", "UniqueFragment", "GiftBox", "Microtransaction", "UncutSupportGem_OLD"}
POE1_ART = ("/Currency/Delve/", "/Currency/Strongholds/", "/Currency/Vial")  # Fossils/resonators, Atlas, vials.


def _poe1_legacy(base) -> bool:
    """PoE 1 item still listed in PoE 2 RePoE: legacy class or art in a PoE 1 folder."""
    url = str(getattr(base, "icon_url", ""))
    return base.item_class in POE1_CLASSES or any(part in url for part in POE1_ART)


EQUIPMENT_CLASSES = {"Ring", "Amulet", "UtilityFlask", "Jewel", "AssassinCoin"}
# RePoE classes that never appear in a current PoE 2 player's inventory.
SKIP_CLASSES = {"HeistContract", "HeistBlueprint", "HeistEquipmentReward", "PinnacleKey_OLD",
                "UncutSkillGem_OLD", "UncutReservationGem_OLD", "ArchnemesisMod", "DivinationCard",
                "IncursionArm", "IncursionLeg", "InstanceLocalItem", "MemoryLine"}


@dataclass(frozen=True)
class Art:
    name: str
    money: bool  # False: equipment, unique, or gem (used only to avoid confusion).
    kind: str  # Currency, Tablet, Waystone, Ring, Unique...
    path: Path
    item_id: str | None = None  # App catalog ID, if available.


@dataclass(frozen=True)
class MoneyHit:
    art: Art
    score: float  # NCC of the best currency art.
    other: float  # NCC of the best non-currency art.
    gem: float = -1.0  # NCC of the best gem (gem veto in the unique test).
    tier_checked: bool = False  # Numeral corroborated by NCC against local waystone art.
    identity_pending: bool = False  # The artwork is a suggestion for review.

    @property
    def passes_art_floor(self) -> bool:
        return self.score > MONEY_MIN or (self.tier_checked and self.score >= WAYSTONE_MIN)

    @property
    def level_pending(self) -> bool:
        return self.art.name == WAYSTONE_LEVEL_PENDING or (
            is_uncut_gem(self.art.name) and level_of(self.art.name) is None
        )


def money_arts(currency_items, bases=None, uniques=None, extra: list[Art] = (), official: list[Art] | None = None) -> list[Art]:
    """Reader catalog: ONE icon per currency name, using the official trade icon (money_catalog)
    when available. The app's currencies, extra feed art, RePoE 1x1 items, and 1x1 uniques fill gaps.

    `official=None` reads the official cache next to the base cache. Without it, use an empty list
    and the prior catalog. Gems with official currency versions (Lineage, Uncut) are
    excluded from non-currency gems so they never veto themselves."""
    if official is None:
        official = _cached_official(bases)
    if not any(a.kind == "Gem" for a in extra):
        # Skill/support/meta gems as NON-currency competitors. The engine already passes them
        # in `extra`. Other callers (measurements, tools) get the same catalog.
        extra = list(extra) + _cached_gems(bases)
    arts = [Art(i.name, True, i.category, i.icon_path, i.id) for i in currency_items if i.icon_path.exists()]
    arts += list(extra)
    if bases is not None:
        for b in bases_with_assassin_coins(bases.items):
            if (b.width, b.height) != (1, 1) or b.item_class in SKIP_CLASSES:
                continue
            path = bases.icon_path(b)
            if not path.exists():
                continue
            if b.item_class in EQUIPMENT_CLASSES:
                arts.append(Art(b.name, False, b.item_class, path))
            elif not b.is_equipment and not _poe1_legacy(b):
                # PoE 2 RePoE still contains PoE 1 items (watchstones, voidstones, fossils,
                # Vial of the Ritual, and so on). They only produced false matches (blind test: Cobalt
                # Watchstone in an empty cell).
                kind = {"Map": "Waystone", "TowerAugmentation": "Tablet"}.get(b.item_class, b.item_class)
                arts.append(Art(b.name, True, kind, path))
    if uniques is not None:
        for u in list(uniques.items.values()):
            path = uniques.icon_path(u)
            if (u.width, u.height) == (1, 1) and path.exists():
                arts.append(Art(u.name, False, "Unique", path))
    if official:
        ids = {a.name: a.item_id for a in arts if a.money and a.item_id}
        names = {a.name for a in official}
        stems = {a.name.split(":")[0] for a in official if ":" in a.name}  # "Zarokh's Reliquary Key: X"
        # Currency art with the same name as the official one represents the same item. Visual deduplication below
        # removes duplicate art and keeps DIFFERENT art (new waystone). Non-currency gems with
        # an official name are removed, so Lineage never vetoes itself.
        arts = [Art(a.name, True, a.kind, a.path, ids.get(a.name) or a.item_id) for a in official] + [
            a for a in arts if a.name not in stems and not (not a.money and a.name in names)]
    arts = [a for a in arts if not a.name.startswith("[DNT")]
    repeated = {k for k, n in Counter((a.name, a.money) for a in arts).items() if n > 1}
    kept: dict[tuple[str, bool], list[np.ndarray]] = {}
    out = []
    for a in arts:
        key = (a.name, a.money)
        if key not in repeated:
            out.append(a)
            continue
        # When sources share a name, keep the first (official) and DIFFERENT art for the same
        # item (e.g. old and new waystone art). Remove repeated copies of the same art.
        img = _rgba(a.path)
        t = thumb_rgba(img) if img is not None else None
        if t is None or any(float(t @ k) >= SAME_ART for k in kept.get(key, [])):
            continue
        kept.setdefault(key, []).append(t)
        out.append(a)
    return out


def _cached_gems(bases) -> list[Art]:
    directory = getattr(bases, "directory", None)
    if directory is None:
        return []
    from .gem_arts import GemArtLibrary  # Late import because gem_arts imports Art from here.

    return GemArtLibrary(Path(directory).parent.parent).arts()


def _cached_official(bases) -> list[Art]:
    directory = getattr(bases, "directory", None)
    if directory is None:
        return []
    from .money_catalog import OfficialMoneyCatalog  # Late import because money_catalog imports Art from here.

    return OfficialMoneyCatalog(Path(directory).parent.parent).arts()


def exchange_id(name: str) -> str:
    """poe.ninja exchange ID from the name ("Vaal Siphoner" → "exchange:vaal-siphoner")."""
    return "exchange:" + re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


class MoneyPrices:
    """Feed quotes by ID (lowest among variants, such as tablet rarities, excluding corrupted items).
    `value` (for sums) uses only quotes valid at lookup (`quote_age`). `tie` (for reading tie-breaks)
    is frozen on snapshot switch using quotes valid at that moment."""

    def __init__(self, payload: dict, names: dict[str, str] | None = None, now: datetime | None = None,
                 moment: Callable[[], datetime | None] | None = None) -> None:
        """`names`: ID → extra catalog name. Also aggregate by name (rarities of a tablet with
        different IDs use the lowest price for that type)."""
        names = names or {}
        self._ids, self._names = AgedPrices(now, moment), AgedPrices(now, moment)
        for row in payload.get("quotes", {}).values():
            item_id = row.get("item_id")
            if not isinstance(item_id, str) or row.get("corrupted"):
                continue
            self._ids.add(item_id, row.get("value_divine"), row.get("fetched_at"))
            if item_id in names:
                self._names.add(names[item_id], row.get("value_divine"), row.get("fetched_at"))
        cutoff = (now or quote_age.now()) - quote_age.MAX_QUOTE_AGE
        self._tie_ids, self._tie_names = self._ids.since(cutoff), self._names.since(cutoff)

    def value(self, art: Art) -> float:
        """Quote for the art, using the extra catalog name, ID, or poe.ninja name. 0 if none exists."""
        return self.quote(art) or 0.0

    def quote(self, art: Art) -> float | None:
        return self._find(art, self._names.valid, self._ids.valid)

    def tie(self, art: Art) -> float | None:
        """Reading tie-break value frozen on snapshot switch. None if there was no quote."""
        return self._find(art, self._tie_names.get, self._tie_ids.get)

    @staticmethod
    def _find(art: Art, by_name, by_id) -> float | None:
        found = by_name(art.name)
        if found is None and art.item_id:
            found = by_id(art.item_id)
        if found is None:
            found = by_id(exchange_id(art.name))
        return found


def corner_mask(h: int, w: int) -> np.ndarray:
    """True = pixel is used. Excludes upper-left (stack) and lower-right (uses or tier) corners."""
    m = np.ones((h, w), bool)
    m[: round(h * 0.38), : round(w * 0.42)] = False
    m[round(h * 0.62):, round(w * 0.55):] = False
    return m


def _rgba(path: Path) -> np.ndarray | None:
    img = read_image(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
    return img


def _ncc(dot: np.ndarray, total: np.ndarray, squares: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Fine NCC for each window × template, maximized across windows. A window with no variance (plain
    or empty cell) gives 0. Division by ~1e-6 previously blew up (NCC 48) and passed any art."""
    spread = np.sqrt(np.maximum(squares - total * total / n, 0))
    ncc = np.where(spread > FLAT_SPREAD, dot / np.maximum(spread, 1e-6), 0.0)
    return ncc.max(axis=0)


def cell_region(grid: np.ndarray, row: int, col: int, shape: tuple[int, int] = (ROWS, COLS)) -> np.ndarray:
    rows, cols = shape
    cw, ch = grid.shape[1] / cols, grid.shape[0] / rows
    if shape == (ROWS, COLS):
        big = cv2.copyMakeBorder(grid, PAD, PAD, PAD, PAD, cv2.BORDER_REPLICATE)
    else:
        # A stash read only uses immutable frames. Reuse the large padded grid across cells.
        big = _with_border(grid, PAD)
    y0, x0 = round(row * ch), round(col * cw)
    return big[y0:y0 + round(ch) + 2 * PAD, x0:x0 + round(cw) + 2 * PAD]


def _covered_tier(mask: np.ndarray) -> bool:
    h, w = mask.shape[:2]
    return bool(mask[round(h * 0.69):, round(w * 0.30):].any())


class MoneyReader:
    def __init__(self, arts: list[Art], cell: float = 52.5, refine: bool = True) -> None:
        self.size = round(47 * SCALE * cell / 52.5)
        self.arts, fine_t, fine_m, weights, centred, norms = [], [], [], [], [], []
        self.rune_outlines: dict[Path, np.ndarray] = {}
        thumbs: dict[str, np.ndarray] = {}
        checked_images: dict[str, np.ndarray] = {}
        gem_images: dict[Path, np.ndarray] = {}
        retry_images: dict[int, np.ndarray] = {}
        cm = corner_mask(COARSE, COARSE)
        fine_mask = corner_mask(self.size, self.size)
        for a in arts:
            rgba = _rgba(a.path)
            if rgba is None:
                continue
            if a.money:
                thumbs.setdefault(a.name, thumb_rgba(rgba))
                if refine and a.kind == "Runes" and a.path not in self.rune_outlines:
                    self.rune_outlines[a.path] = outline_thumb_rgba(rgba)
            resized = cv2.resize(rgba, (self.size, self.size), interpolation=cv2.INTER_AREA)
            if refine and a.money and a.name in RIVALS:
                checked_images.setdefault(a.name, resized)
            if refine and a.money and is_uncut_gem(a.name):
                gem_images.setdefault(a.path, resized)
            if refine and a.money and (a.kind == "Waystone" or a.name in (INVITATION, SPLINTER)
                                       or a.name.endswith(("Reliquary Key", " Shard"))):
                retry_images[len(self.arts)] = resized
            t = resized.astype(np.float32)
            # Fine NCC: full template flattened, centered, and normalized within the mask.
            m3 = np.repeat(((t[:, :, 3] > 160) & fine_mask)[:, :, None], 3, axis=2).ravel()
            tv = t[:, :, :3].ravel()
            tc = np.where(m3, tv - tv[m3].mean() if m3.any() else 0.0, 0.0).astype(np.float32)
            fine_t.append(tc / (np.linalg.norm(tc) + 1e-6))
            fine_m.append(m3)
            # Screening: 24x24 NCC masked by the icon's own alpha (background is excluded).
            soft = cv2.GaussianBlur(resized, (0, 0), BLUR)
            small = cv2.resize(soft, (COARSE, COARSE), interpolation=cv2.INTER_AREA).astype(np.float32)
            w = ((small[:, :, 3] > 128) & cm)[:, :, None].repeat(3, axis=2).ravel().astype(np.float32)
            x = small[:, :, :3].ravel()
            tc = w * (x - (w * x).sum() / max(w.sum(), 1.0))
            weights.append(w)
            centred.append(tc)
            norms.append(np.linalg.norm(tc) + 1e-6)
            self.arts.append(a)
        width, fine = COARSE * COARSE * 3, self.size * self.size * 3
        self.w = np.stack(weights) if weights else np.zeros((0, width), np.float32)
        self.tc = np.stack(centred) if centred else np.zeros((0, width), np.float32)
        self.tnorm = np.array(norms)
        self.n = np.maximum(self.w.sum(axis=1), 1.0)
        self.fine_t = np.stack(fine_t) if fine_t else np.zeros((0, fine), np.float32)
        self.fine_m = np.stack(fine_m) if fine_m else np.zeros((0, fine), bool)
        self.fine_n = self.fine_m.sum(axis=1)
        self.is_money = np.array([a.money for a in self.arts], bool)
        self.is_gem = np.array([a.kind == "Gem" for a in self.arts], bool)
        self._gem_rows = np.flatnonzero(self.is_gem)
        self._money_by_name: dict[str, list[int]] = {}
        for k, a in enumerate(self.arts):
            if a.money:
                self._money_by_name.setdefault(a.name, []).append(k)
        money = [a for a in self.arts if a.money]
        self.by_name = {a.name: a for a in reversed(money)}  # The first one (official) wins.
        self.art_checks = ArtChecks(self, checked_images, fine_mask, gem_images, retry_images) if refine else None
        self.variants = VariantResolver([(a.name, a.path) for a in money], thumbs) if refine else None
        self.twins = TwinTieBreaker(money, thumbs) if refine else None
        self.waystone_idx: dict[int, list[int]] = {}
        for k, a in enumerate(self.arts):
            m = WAYSTONE.match(a.name) if a.money else None
            if m:
                self.waystone_idx.setdefault(int(m.group(1)), []).append(k)

    def _coarse(self, inners: list[np.ndarray]) -> np.ndarray:
        """24x24 masked NCC of each cell against the entire catalog (matrix multiplications)."""
        x = np.stack([cv2.resize(cv2.GaussianBlur(i, (0, 0), BLUR), (COARSE, COARSE), interpolation=cv2.INTER_AREA)
                      .astype(np.float32).ravel() for i in inners])
        sx, sxx = x @ self.w.T, (x * x) @ self.w.T
        var = np.maximum(sxx - sx * sx / self.n, 1e-6)
        return (x @ self.tc.T) / (self.tnorm * np.sqrt(var))

    def read_many(self, regions: list[np.ndarray]) -> list[MoneyHit | None]:
        """Multiple cells in one batch (cell_region of each). For a cell dimmed by the search filter
        (dimmed.py), also read with brightness restored. The second reading wins if it finds currency the
        first missed, the same item with a visible Roman numeral, or a higher score. Skip comparing plain cells (no art), and
        reject a weak currency reading in an empty cell with a tooltip key drawn over it
        (cell_cover.py). Both return None."""
        cells = [r[PAD:r.shape[0] - PAD, PAD:r.shape[1] - PAD] for r in regions]
        art = [i for i, cell in enumerate(cells) if not flat_cell(cell)]
        out: list[MoneyHit | None] = [None] * len(regions)
        for i, hit in zip(art, self._read_regions([regions[i] for i in art])):
            out[i] = hit
        family = self.variants.family if self.variants else {}
        dim = [i for i in art
               if (out[i] is None or not (out[i].identity_pending or out[i].art.name == WAYSTONE_LEVEL_PENDING))
               and (not self.is_money_hit(out[i]) or out[i].level_pending or out[i].art.name in family)
               and is_dimmed(cells[i])]
        if dim:
            bright = [brighten(regions[i], cells[i]) for i in dim]
            s = self.size
            coarse = self._coarse([b[(b.shape[0] - s) // 2:(b.shape[0] - s) // 2 + s,
                                     (b.shape[1] - s) // 2:(b.shape[1] - s) // 2 + s] for b in bright])
            # A non-dimmed dark cell (part of equipment or a dark item) almost never looks like currency
            # during screening. Run fine NCC (~3 ms per cell) only when it does (dimmed.py).
            keep = [k for k, row in enumerate(coarse) if row[self.is_money].max() >= DIM_COARSE_MIN]
            hits = self._read_regions([bright[k] for k in keep], coarse[keep]) if keep else []
            for k, hit in zip(keep, hits):
                out[dim[k]] = self._prefer_bright(out[dim[k]], hit)
            for i in dim:  # Accept the Roman numeral even without fine NCC of the brightened cell (low screening score).
                out[i] = self._numeral_dimmed(out[i], cells[i])
        for i in art:
            hit = out[i]
            if hit is not None and hit.identity_pending:
                continue
            if (hit is not None and hit.passes_art_floor and hit.other < hit.score < KEY_SCORE_MAX
                    and overlay_only(cells[i])):
                out[i] = None
            elif self.variants and hit is not None and is_uncut_gem(hit.art.name):
                # The artwork can benefit from brightening. Read the level from the original strokes.
                name = self.variants.uncut_level(hit.art.name, cells[i])
                if not self.is_money_hit(hit):
                    if name is None:
                        continue
                    score = self.art_checks.gem_top(regions[i], hit.art)
                    if score < max(GEM_ART_MIN, hit.other + MONEY_EQUIPMENT_LEAD):
                        continue
                    hit = replace(hit, score=score)
                resolved = self.by_name[name] if name else replace(hit.art, name=base_name(hit.art.name), item_id=None)
                out[i] = replace(hit, art=resolved)
        return out

    def _numeral_dimmed(self, hit: MoneyHit | None, cell: np.ndarray) -> MoneyHit | None:
        """Family member from the Roman numeral in the brightened, dimmed cell (neutral white)."""
        if (not self.is_money_hit(hit) or is_uncut_gem(hit.art.name)
                or not self.variants or hit.art.name not in self.variants.family):
            return hit
        members = self.variants.family[hit.art.name]
        name = members.get(numeral(cell, read_level, lambda c: read_level(c, dimmed=True))) or self.variants.resolve(hit.art.name, brighten(cell))
        art = self.by_name.get(name, hit.art)
        return MoneyHit(art, hit.score, hit.other, hit.gem) if art is not hit.art else hit

    def _prefer_bright(self, first: MoneyHit | None, bright: MoneyHit | None) -> MoneyHit | None:
        if first is not None and (first.identity_pending or first.art.name == WAYSTONE_LEVEL_PENDING):
            return first
        if bright is not None and bright.identity_pending:
            return bright
        if not self.is_money_hit(bright):
            return first
        if self.is_money_hit(first) and first.art.kind == bright.art.kind == "Waystone" and bright.level_pending:
            return first
        if not self.is_money_hit(first) or bright.score > first.score:
            return bright
        family = self.variants.family.get(first.art.name, {}) if self.variants else {}
        return bright if bright.art.name in family.values() else first

    def _read_regions(self, regions: list[np.ndarray], coarse: np.ndarray | None = None) -> list[MoneyHit | None]:
        """Fine NCC for screened candidates: product = X·t, sum = X·m, squares = (X∘X)·m,
        ncc = product / deviation. `coarse`: precomputed screening results (one row per region)."""
        if not regions or not self.is_money.any():
            return [None] * len(regions)
        s = self.size
        inners = [r[(r.shape[0] - s) // 2:(r.shape[0] - s) // 2 + s, (r.shape[1] - s) // 2:(r.shape[1] - s) // 2 + s]
                  for r in regions]
        out = []
        for region, c in zip(regions, self._coarse(inners) if coarse is None else coarse):
            cand = list(np.argsort(-c)[:TOP])
            cand += list(np.argsort(-np.where(self.is_money, c, -9))[:6])  # Both groups always reach fine NCC.
            cand += list(np.argsort(-np.where(~self.is_money, c, -9))[:6])
            if self.is_gem.any():  # The closest gem matches always reach fine NCC (gem veto).
                cand += list(np.argsort(-np.where(self.is_gem, c, -9))[:4])
            ks = np.array(list(dict.fromkeys(int(k) for k in cand)))
            windows = sliding_window_view(region.astype(np.float32), (s, s, 3))[:, :, 0].reshape(-1, s * s * 3)
            m = self.fine_m[ks].T.astype(np.float32)
            dot, total, squares = windows @ self.fine_t[ks].T, windows @ m, (windows * windows) @ m
            ncc = _ncc(dot, total, squares, self.fine_n[ks])
            scores = dict(zip(ks.tolist(), ncc.tolist()))
            money = max((v, k) for k, v in scores.items() if self.is_money[k])
            other = max((v for k, v in scores.items() if not self.is_money[k]), default=-1.0)
            gem = max((v for k, v in scores.items() if self.is_gem[k]), default=-1.0)
            hit = MoneyHit(self.arts[money[1]], money[0], other, gem)
            if self.art_checks and not self.is_money_hit(hit):
                recovered = self.art_checks.retry_unread(region, c, hit)
                if recovered:
                    out.append(replace(hit, art=recovered[0], score=recovered[1]))
                    continue
            out.append(self._refine(hit, region))
        return out

    def _refine(self, hit: MoneyHit, region: np.ndarray) -> MoneyHit:
        """After NCC: twins (corner emblem), variant by Roman numeral, and waystone tier
        (money_variants). Without currency, give the waystone a second chance."""
        if hit.identity_pending:
            return hit
        cell = region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD]
        if self.art_checks and hit.art.name == SPLINTER:
            invitation = self.art_checks.invitation(region, hit.score, hit.other)
            if invitation:
                confirmed = self.art_checks.invitation_confirmed(region, invitation[1])
                return replace(hit, art=invitation[0], score=invitation[1], identity_pending=not confirmed)
            if self.is_money_hit(hit) and not self.art_checks.splinter_confirmed(region):
                return replace(hit, identity_pending=True)
        if not self.is_money_hit(hit):
            return self._waystone_second_chance(hit, region, cell)
        correction = self.art_checks.rival(region, hit.art.name) if hit.art.name in RIVALS and self.art_checks else None
        if correction and correction[1] >= hit.other + MONEY_EQUIPMENT_LEAD:
            return replace(hit, art=correction[0], score=correction[1], identity_pending=True)
        art = hit.art
        if self.twins and art.name not in RIVALS:
            art = self.twins.resolve(art, region, self.size)
        if art is not hit.art and not self._main_tie(region, hit.art.name, art.name):
            art = hit.art  # The main comparison separates the two, so the emblem does not decide.
        if art is not hit.art and requires_identity_review(hit.art.name, art.name):
            return replace(hit, art=art, identity_pending=True)
        if self.variants and not is_uncut_gem(art.name):
            art = self.by_name.get(self.variants.resolve(art.name, cell), art)
        if self.waystone_idx and WAYSTONE.match(art.name):
            art = self._waystone_tier(art, hit.score, region, cell)
        return MoneyHit(art, hit.score, hit.other, hit.gem) if art is not hit.art else hit

    def _waystone_tier(self, art: Art, score: float, region: np.ndarray, cell: np.ndarray) -> Art:
        """Let the numeral break artwork ties. A reliable numeral in conflict with the artwork leaves the tier pending."""
        level = read_level(cell, dimmed=True, intact=True)
        current = int(WAYSTONE.match(art.name).group(1))
        if level is None:
            rivals = [i for tier, indices in self.waystone_idx.items() if tier != current for i in indices]
            if read_level(cell, dimmed=True) is not None or (rivals and self._fine(region, rivals) > score - WAYSTONE_TIE):
                return replace(art, name=WAYSTONE_LEVEL_PENDING, item_id=None)
        elif level != current and level in self.waystone_idx:
            if self._fine(region, self.waystone_idx[level]) >= score - WAYSTONE_TIE:
                return self.by_name.get(f"Waystone (Tier {level})", art)
            if read_level(cell, dimmed=True, strict=True, intact=True) == level:
                if has_shaded_final_bar(cell, level, current):
                    rivals = [i for tier, indices in self.waystone_idx.items() if tier != current for i in indices]
                    if self._fine(region, rivals) <= score - MONEY_EQUIPMENT_LEAD:
                        return art
                return replace(art, name=WAYSTONE_LEVEL_PENDING, item_id=None)
        return art

    def _main_tie(self, region: np.ndarray, winner: str, rival: str) -> bool:
        """The emblem breaks a tie only when main NCC (masked corners) cannot distinguish the
        twins. Reliquary keys: difference <= 0.0014 (emblem in the masked
        corner). Omen of Bartering vs. Recombination (art from different sources):
        0.018, and the main comparison is correct."""
        own = [k for k, a in enumerate(self.arts) if a.money and a.name == winner]
        other = [k for k, a in enumerate(self.arts) if a.money and a.name == rival]
        return bool(own and other) and self._fine(region, other) >= self._fine(region, own) - TWIN_MAIN_TIE

    def _waystone_second_chance(self, hit: MoneyHit, region: np.ndarray, cell: np.ndarray) -> MoneyHit:
        """Cell without currency but with a tier numeral in the corner. Compare directly against that tier's art
        (old and new). Tentacle art scores 0.49–0.60 in a small screenshot or JPEG and sometimes
        fails screening before fine NCC. Requires WAYSTONE_MIN and the usual lead over
        non-currency art (gems with numerals score 0.8–0.9)."""
        if not self.waystone_idx:
            return hit
        level = read_level(cell, dimmed=True, intact=True)
        checked = self._match_waystone(hit, region, cell, level)
        if self.is_money_hit(checked) or not self.art_checks:
            return checked
        if hit.art.kind != "Waystone" or hit.score < 0.40:
            return hit
        lower = read_level(cell, dimmed=True, strict=True, lower_band=True, intact=True)
        match = WAYSTONE.fullmatch(hit.art.name)
        if lower == level or not match or lower != int(match.group(1)):
            return hit
        return self._match_waystone(hit, region, cell, lower, lower_band=True)

    def _match_waystone(self, hit: MoneyHit, region: np.ndarray, cell: np.ndarray, level: int | None,
                        *, lower_band: bool = False) -> MoneyHit:
        if level not in self.waystone_idx:
            return hit
        score, k = self._fine_best(region, self.waystone_idx[level])
        tier_hit = MoneyHit(self.arts[k], score, hit.other, hit.gem, tier_checked=True)
        if self.art_checks and 0.40 <= score < WAYSTONE_MIN and score >= max(hit.score, hit.other + 0.08):
            top = self.art_checks.waystone_top(region, k)
            if top >= max(0.62, hit.other + MONEY_EQUIPMENT_LEAD) and (
                lower_band or read_level(cell, dimmed=True, strict=True, intact=True) == level
            ):
                tier_hit = replace(tier_hit, score=top)
        return tier_hit if self.is_money_hit(tier_hit) else hit

    def read_covered_waystone(self, hit: MoneyHit, region: np.ndarray,
                              occlusion: Callable[[], np.ndarray]) -> MoneyHit:
        """Rereads a partially covered waystone, retaining the minimum score and lead over other art."""
        if hit.identity_pending or hit.level_pending:
            return hit
        cell = region[PAD:-PAD, PAD:-PAD]
        if hit.art.kind == "Waystone" and self.is_money_hit(hit):
            covered = occlusion()[PAD:-PAD, PAD:-PAD]
            if _covered_tier(covered):
                return replace(hit, art=replace(hit.art, name=WAYSTONE_LEVEL_PENDING, item_id=None))
            return hit
        level = read_level(cell, intact=True)
        rows = self.waystone_idx.get(level)
        if not rows or not tinted_cell(cell):
            return hit
        raw, _ = self._fine_best(region, rows)
        if raw < WAYSTONE_MIN or raw < hit.score or raw <= hit.other:
            return hit
        blocked = occlusion().astype(bool)
        covered = blocked[PAD:-PAD, PAD:-PAD]
        if not TOOLTIP_COVER[0] <= covered.mean() <= TOOLTIP_COVER[1]:
            return hit
        if _covered_tier(covered) or read_level(np.where(covered[:, :, None], 0, cell), intact=True) != level:
            return hit
        scores = visible_scores(region, blocked, self.size, self.fine_t, self.fine_m)
        winner = rows[int(np.argmax(scores[rows]))]
        competitors = np.where(self.is_money, scores, -1.0)
        for family in self.waystone_idx.values():  # The numeral decides the tier within the family.
            competitors[family] = -1.0
        score = float(scores[winner])
        if score < float(competitors.max()) + MONEY_EQUIPMENT_LEAD:
            return hit
        other = float(scores[~self.is_money].max(initial=-1.0))
        visible = MoneyHit(self.arts[winner], score, other, hit.gem)
        return visible if self.is_money_hit(visible) else hit

    def _fine(self, region: np.ndarray, ks: list[int]) -> float:
        """Best fine NCC of the region against artworks `ks` (same calculation as read_many)."""
        return self._fine_best(region, ks)[0]

    def _fine_best(self, region: np.ndarray, ks: list[int]) -> tuple[float, int]:
        ncc = self.fine_scores(region, ks)
        i = int(np.argmax(ncc))
        return float(ncc[i]), int(ks[i])

    def fine_scores(self, region: np.ndarray, ks: list[int]) -> np.ndarray:
        """Fine NCC of the region against each artwork in `ks` (same calculation as read_many), in `ks` order."""
        s = self.size
        ks = np.array(ks)
        windows = sliding_window_view(region.astype(np.float32), (s, s, 3))[:, :, 0].reshape(-1, s * s * 3)
        m = self.fine_m[ks].T.astype(np.float32)
        dot, total, squares = windows @ self.fine_t[ks].T, windows @ m, (windows * windows) @ m
        return _ncc(dot, total, squares, self.fine_n[ks])

    def gem_beats(self, region: np.ndarray, name: str) -> bool:
        """Veto for the currency catalog reading (which runs first and does not know about gems):
        True if a non-currency skill/support gem matches the cell clearly better than
        all art with that name. Example: a support gem read as a rune."""
        return self.gem_beats_many([region], [name])[0]

    def gem_beats_many(self, regions: list[np.ndarray], names: list[str]) -> list[bool]:
        """gem_beats for multiple cells at once (cell_region of each plus the name read by
        the catalog). Coarse screening runs only against gem art, with one multiplication for
        all cells. Fine NCC is unchanged. Results match those from checking one cell at a time."""
        out = [False] * len(regions)
        if not regions or not self.is_gem.any():
            return out
        todo = [i for i, n in enumerate(names) if self._money_by_name.get(n)]
        if not todo:
            return out
        s = self.size
        inners = [regions[i][(regions[i].shape[0] - s) // 2:(regions[i].shape[0] - s) // 2 + s,
                             (regions[i].shape[1] - s) // 2:(regions[i].shape[1] - s) // 2 + s] for i in todo]
        coarse = self._coarse_rows(inners, self._gem_rows)
        for row, i in zip(coarse, todo):
            gems = [int(self._gem_rows[j]) for j in np.argsort(-row, kind="stable")[:6]]
            gem = self._fine(regions[i], gems)
            out[i] = gem >= GEM_VETO and gem > self._fine(regions[i], self._money_by_name[names[i]]) + GEM_VETO_MARGIN
        return out

    def _coarse_rows(self, inners: list[np.ndarray], rows: np.ndarray) -> np.ndarray:
        """_coarse restricted to artworks `rows` (same calculation, fewer columns)."""
        x = np.stack([cv2.resize(cv2.GaussianBlur(i, (0, 0), BLUR), (COARSE, COARSE), interpolation=cv2.INTER_AREA)
                      .astype(np.float32).ravel() for i in inners])
        w, tc = self.w[rows], self.tc[rows]
        sx, sxx = x @ w.T, (x * x) @ w.T
        var = np.maximum(sxx - sx * sx / self.n[rows], 1e-6)
        return (x @ tc.T) / (self.tnorm[rows] * np.sqrt(var))

    def read(self, region: np.ndarray) -> MoneyHit | None:
        """region: 1x1 cell with PAD px of padding (cell_region). None if the catalog has no currency art."""
        return self.read_many([region])[0]

    def is_money_hit(self, hit: MoneyHit | None) -> bool:
        return (hit is not None and not hit.identity_pending and hit.passes_art_floor
                and hit.score >= hit.other + MONEY_EQUIPMENT_LEAD)
