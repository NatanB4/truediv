"""Confirmed uniques and extra currency items in a grid, as engine inventory entries.

Experimental (branch experiment/unique-ml). After the app currency reader:
1. Each confirmed unique becomes "unique:<name>" with its feed quote (ambiguous and non-unique
   items are excluded, so uncertainty never becomes profit).
2. Currency veto: a 1x1 unique candidate does not become unique if some
   currency artwork ties or beats the unique's NCC (runes, tablets, and fragments resemble
   unique rings and amulets).
3. 1x1 cells not recognized and not identified as unique go through the extended currency
   reader (tablets, waystones, other RePoE valuables). The veto and the reader
   share the same reading. A vetoed cell already comes out as currency.
Everything enters the same loot calculation as currency (return − Hideout baseline).
1x1 cells already recognized by the currency reader skip both paths.
"""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from threading import Event, Lock, Thread
from pathlib import Path
from typing import Callable, NamedTuple

import numpy as np

from .cell_cover import tinted_cell
from .cell_tint import TintDivider, weak_reads_at_cuts
from .base_catalog import BaseCatalog
from .contracts import SnapshotResult
from .footprint import UNIQUE_MIN, Piece, UniqueArt, UniquePrices, Verdict, identify, segment
from .hypotheses import OCCLUDED_MIN, neighbor_hypotheses
from .inventory_space import covered
from .money_reader import PAD, Art, MoneyHit, MoneyPrices, MoneyReader, cell_region
from .liquid_color import LiquidColor
from .money_twins import OutsideTwins
from .pixel_cache import PixelLRU
from .runs import Inventory
from . import reread_prefetch, split_pieces
from .segmenter import ART_BONUS, COLS, ROWS, Footprint, merge_candidates, reference_grid, solve
from .unique_catalog import UniqueCatalog
from .unique_head import HEAD_FILE, UniqueHead
from .unique_ensemble import FUSED_MIN, Ensemble
from .unique_ensemble import HEADS_FILE as ENSEMBLE_FILE
from .unique_match import ArtMatcher
from .unique_ml import Embedder
from .unique_new_arts import NewArtsWatcher
from .unique_money import MONEY_CACHE_SIZE, MoneyCells, _merged, _without
from .weapon_bases import WeaponBases

# Gem veto: a 1x1 unique candidate does not become unique if a gem (RePoE)
# scores >= GEM_VETO and exceeds the unique's NCC. In native ground truth, the highest gem NCC
# on an actual unique is 0.665, versus 0.89–0.93 for actual gems.
GEM_VETO = 0.80
# The parallel CNN is on the timing critical path (the main thread waited ~75 ms for
# it). Using 2 threads cuts wall time by ~30 ms with the same total CPU time. A third gives no additional gain.
PARALLEL_CNN_THREADS = 2
# Split currency reading across two threads from this many 1x1 cells onward
# (tail latency exceeded 120 ms, but splitting below this does not pay off).
COIN_SPLIT_MIN = 6
CNN_SPLIT_MIN = 6  # Same for the CNN on 1x1 cells left over after currency reading.
MONEY_SPLIT_MIN = 8  # And for the currency reader on those 1x1 cells (two workers).
UNION_SPLIT_MIN = 4  # And for NCC on candidate merges.
# Prefetch reread results (split_pieces) in a worker during NCC (reread_prefetch), with identical results.
REREAD_PREFETCH = True
USE_SECOND_EVIDENCE = True  # Ensemble evidence: a unique is kept only if the fused score exceeds FUSED_MIN.
# Strong-art unique: with NCC >= STRONG_UNIQUE, the second evidence vetoes it only if strongly contrary
# (fused <= FUSED_FLOOR). Among 1,322 pieces with a unique verdict from development sets (labeled samples), the second evidence vetoed 9: 3 non-uniques (NCC 0.69–0.71 and
# fused <= −0.98) and 6 actual uniques (NCC 0.69–0.91 and fused from −0.48 to −0.76). This rule restores 5 of the 6
# (Everlasting Gaze, Dream Fragments, Mahuxotl's Machination, Atziri's Splendour, Morior Invictus. The
# Temporalis, NCC 0.693, stays vetoed) and still excludes the 3 false matches.
STRONG_UNIQUE, FUSED_FLOOR = 0.73, -0.87


class MoneyArtSet(NamedTuple):
    reader: MoneyReader
    twins: OutsideTwins
    liquids: LiquidColor

    @classmethod
    def prepare(cls, money: MoneyReader):
        return cls(money, OutsideTwins(money), LiquidColor(money))


class UniqueReader(MoneyCells, NewArtsWatcher):
    twins: OutsideTwins | None = None  # Twins outside the currency catalog (none without MoneyReader).
    weapon_bases: WeaponBases | None = None

    def __init__(self, models: Path, catalog: UniqueCatalog, cache: Path | None = None,
                 money: MoneyReader | None = None,
                 currency_value: Callable[[str], float | None] | None = None,
                 extra_names: Callable[[], dict[str, str]] | None = None,
                 *, shape: tuple[int, int] = (ROWS, COLS)) -> None:
        self.grid_shape = shape
        features, head_file = models / "mobilenetv2-features.onnx", models / HEAD_FILE
        for path in (features, head_file):
            if not path.exists():  # No network access at runtime. The model is prepared separately.
                raise FileNotFoundError(path)
        cache = cache or models.parent / "cache"
        head = UniqueHead.load(head_file)
        icons = [cache / rel if (cache / rel).exists() else None for rel in head.icons]
        ensemble = Ensemble(models, cache, head.names) if (models / ENSEMBLE_FILE).exists() else None
        # Two CNN sessions: one for serial calls and the other for calls in
        # parallel with currency reading on the fast path.
        self.embedder = Embedder(features, threads=2)
        self._parallel_embedder = Embedder(features, threads=PARALLEL_CNN_THREADS)
        # 4 workers: parallel CNN, half the currency reading or 1x1 CNN, the currency reader and second
        # evidence without queuing, and prefetched rereads (reread_prefetch).
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="unique-cnn")
        self.art = UniqueArt(self.embedder, head, ArtMatcher(icons, head.sizes, shape=shape), ensemble, shape=shape)
        self.weapon_bases = WeaponBases(BaseCatalog(cache), catalog, self.art.matcher.cal, shape)
        self.divider = TintDivider.load()  # Boundaries plus cuts based on background color (cell_tint.py).
        self.catalog = catalog
        self._money_jobs: list[Future] = []
        self.money, self.twins, self.liquids = MoneyArtSet.prepare(money) if money is not None else (None, None, None)
        self.currency_value = currency_value or (lambda key: None)  # None: outside the currency catalog.
        self._money_arts: dict[str, Art] = {}
        # Across captures (pixel_cache): currency reading and gem veto keyed by the padded cell.
        self._money_cache = PixelLRU(MONEY_CACHE_SIZE)
        self.prices = UniquePrices({}, {})
        self.money_prices = MoneyPrices({})
        self.extra_names = extra_names or dict  # ID → extra catalog name (tablets).
        if money is not None and money.variants is not None:  # For a level family without a Roman numeral, choose the cheapest.
            money.variants.price = self._money_value
        for e in (self.embedder, self._parallel_embedder):
            e.embed([np.zeros((52, 52, 3), np.uint8)])  # First inference is slow, so warm up now.
        # NCC templates (resized icon and mask) for all unique artworks, prepared in the
        # background so the first capture does not pay for disk reads (cold p50 137 → ~113 ms).
        self.warmed = Thread(target=self._warm_templates, name="unique-icons", daemon=True)
        self.warmed.start()
        # Catalog uniques with no head class (new since training or arriving with the app
        # open): a prototype from the icon itself, computed in the background.
        self._cache, self._arts_lock, self._prepare_lock, self._queued = cache, Lock(), Lock(), set()
        self.stop = Event()
        self.prototypes = Thread(target=self._watch_catalog, name="unique-prototypes", daemon=True)
        self.prototypes.start()

    price_moment = None  # Quote clock (FeedCatalog.moment, the same as for currencies). Without it, use the PC clock.

    def _warm_templates(self) -> None:
        unique = np.flatnonzero(np.asarray(self.art.head.kinds) == "unique")
        for k in unique:
            self.art.matcher._template(int(k))

    def replace_money(self, art: MoneyArtSet) -> bool:
        """Called on the engine thread, between readings, once any jobs left by a failed scan are done."""
        if any(not job.done() for job in self._money_jobs):
            return False
        if art.reader.variants is not None:
            art.reader.variants.price = self._money_value
        self.money, self.twins, self.liquids = art
        self._money_cache.clear()
        self._label_index = None
        return True

    def _submit_money(self, task, *args):
        job = self._pool.submit(task, *args)
        self._money_jobs.append(job)
        return job

    def update_prices(self, payload: dict) -> None:
        self.prices = UniquePrices(payload, {item.id: item.name for item in list(self.catalog.items.values())},
                                   moment=self.price_moment)
        self.money_prices = MoneyPrices(payload, self.extra_names(), moment=self.price_moment)

    def _decide(self, grid: np.ndarray, pieces: list[Piece], ready: dict | None = None,
                fused_ready: dict | None = None) -> list[tuple[Piece, bool, MoneyHit | None]]:
        """(piece, is unique?, currency reading or None). All tested 1x1 cells
        go through the currency reader together (veto for unique candidates and cascade for
        the rest). No ArcFace gate. The head does not know Lineage gems, and the
        gate used to leave half of them unread (batched reading costs ~2 ms/cell).
        `ready`: completed currency readings (by rectangle), such as those from the parallel thread.
        `fused_ready`: second evidence already launched in parallel (futures by rectangle)."""
        ready = ready or {}
        pending = [footprint for footprint, hit in ready.items() if hit is not None and hit.identity_pending]
        if pending:
            protected = {rc for f in pending for rc in split_pieces.footprint_cells(f)}
            pieces = [p for p in pieces if protected.isdisjoint(split_pieces.footprint_cells(p.footprint))]
            pieces.extend(Piece(f, (), -1.0) for f in pending)
        hits = {i: ready[p.footprint] for i, p in enumerate(pieces) if p.footprint in ready}
        need = [i for i, piece in enumerate(pieces) if self.money is not None and i not in hits
                and piece.footprint.width * piece.footprint.height == 1]
        if need:
            hits.update(zip(need, self._money_many(grid, [pieces[i].footprint for i in need])))
        out = []
        tooltip_boxes = None
        for i, piece in enumerate(pieces):
            hit = hits.get(i)
            if hit is not None and hit.identity_pending:
                out.append((piece, False, hit))
                continue
            if self.weapon_bases is not None and self.weapon_bases.explains(grid, piece):
                out.append((Piece(piece.footprint, (), -1.0), False, hit))
                continue
            vetoed = hit is not None and (hit.score >= piece.score  # Currency art explains the crop.
                                          or (hit.gem >= GEM_VETO and hit.gem > piece.score))  # Gem.
            unique = piece.verdict is Verdict.UNIQUE and not vetoed
            if unique and USE_SECOND_EVIDENCE:
                job = (fused_ready or {}).get(piece.footprint)
                fused = job.result() if job is not None else self.art.fused(grid, piece.footprint)
                unique = fused is None or fused > FUSED_MIN or (piece.score >= STRONG_UNIQUE and fused > FUSED_FLOOR)
            if not unique and hit is not None and self.money.waystone_idx:
                f = piece.footprint
                if not self.money.is_money_hit(hit):
                    hit = self.money.read_covered_waystone(
                        hit, cell_region(grid, f.row, f.col, self.grid_shape),
                        lambda f=f: cell_region(self.art.occlusion_mask(grid), f.row, f.col, self.grid_shape),
                    )
                elif hit.art.kind == "Waystone" and not hit.level_pending:
                    if tooltip_boxes is None:
                        mask = self.art.tooltip_boxes(grid)
                        tooltip_boxes = mask.astype(np.uint8) if mask.any() else False
                    if tooltip_boxes is not False:
                        hit = self.money.read_covered_waystone(
                            hit, cell_region(grid, f.row, f.col, self.grid_shape),
                            lambda f=f: cell_region(tooltip_boxes, f.row, f.col, self.grid_shape),
                        )
            out.append((piece, unique, hit))
        return out

    def classify(self, grid: np.ndarray, skip: frozenset = frozenset()) -> list[tuple[Piece, bool, MoneyHit | None]]:
        """Full path with the currency reader already run (`skip` = recognized cells)."""
        self._apply_new_arts()
        grid = reference_grid(grid)
        pieces = segment(grid, self.art, self.divider, skip)
        found = [p.footprint for p in pieces] + [Footprint(c, r, 1, 1) for r, c in skip]
        busy, logits = self.divider.predict(grid)
        refined = self._neighbor_hypotheses(grid, busy, logits, found, {}, pieces, skip)
        if refined is not None:  # Same second step as the fast path (scan).
            pieces = identify(grid, [f for f in refined if not (f.width * f.height == 1 and (f.row, f.col) in skip)],
                              self.art)
        return self._decide(grid, pieces)

    def _covered_cells(self, grid: np.ndarray, f: Footprint) -> list[tuple[int, int]]:
        """Cells of a piece covered by text or tooltip (the NCC mask) that show an occupied-cell
        background in a corner. split_pieces rereads these with MoneyReader's normal score."""
        if self.art.occluded(grid, f) < OCCLUDED_MIN:
            return []
        regions = {rc: cell_region(grid, *rc) for rc in split_pieces.footprint_cells(f)}
        return [rc for rc, r in regions.items() if tinted_cell(r[PAD:r.shape[0] - PAD, PAD:r.shape[1] - PAD])]

    def _overlay_leftover(self, grid: np.ndarray, rc: tuple[int, int]) -> bool:
        """1x1 cell released from a piece by the second segmentation step, with text or tooltip over it and no
        occupied-cell background in any corner. It belongs to the tooltip panel (measurement sample: a gold price icon was
        read as Idol of Maxarius after artwork split Grip of Winter from the top strip)."""
        if self.art.occluded(grid, Footprint(rc[1], rc[0], 1, 1)) < OCCLUDED_MIN:
            return False
        region = cell_region(grid, *rc)
        return not tinted_cell(region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD])

    def scan(self, grid: np.ndarray, read_coins: Callable[[list[tuple[int, int]]], SnapshotResult],
             read_quantity: Callable[[int, int], int | None] | None = None) -> tuple[SnapshotResult, Inventory]:
        """Engine fast path: segment first. Run the currency reader only on
        1x1 pieces while the CNN for large items and candidate merges runs in
        parallel. Then run the CNN only for 1x1 pieces not read as currency. Same result.

        Everything here runs on the reference grid (630x262, where it was calibrated). The currency
        reader gets only (row, column) and reads at original resolution (downscaling before
        reading digits hurts quantity recognition). `read_quantity(linha, coluna)` reads
        a cell stack at original resolution for items recognized only by the extended currency
        reader (without it, each cell counts as 1)."""
        self._apply_new_arts()
        self._money_jobs = [job for job in self._money_jobs if not job.done()]
        grid = reference_grid(grid)
        busy, logits = self.divider.predict(grid)
        found = solve(busy, logits)
        cands = merge_candidates(logits, found)
        singles = [f for f in found if f.width * f.height == 1]
        # Split CNN: the parallel thread handles large items and candidate merges
        # while the main thread reads currency. The main thread then handles 1x1 pieces that did not
        # become currency in the other CNN session instead of waiting idle. The lists are disjoint.
        job = self._pool.submit(self.art.shortlists, grid, [f for f in found if f.width * f.height > 1] + cands,
                                self._parallel_embedder)
        try:
            result = self._read_coins_split(read_coins, [(f.row, f.col) for f in singles])
            weak = weak_reads_at_cuts(result.items, logits, split_pieces.COIN_MIN)
            rejected = {(i.row, i.col): i.name for i in result.items if (i.row, i.col) in weak}
            if rejected:  # Weak match next to a color cut (cell_tint.py). Run the 1x1 tests.
                result = _without(result, weak)
            # Gem veto on currency catalog readings, in parallel.
            # In the same task, confirm out-of-catalog twins with MoneyReader (money_twins).
            vetoes = self._submit_money(self._coin_checks, grid, result) if self.money is not None else None
            coins = frozenset((i.row, i.col) for i in result.items if i.art_read)
            rest = [f for f in singles if (f.row, f.col) not in coins]
            # Currency reader on remaining 1x1 cells, in parallel with the rest.
            # Run the currency reader in one or two tasks (alternating cells), depending on the count.
            parts = [rest[0::2], rest[1::2]] if len(rest) >= MONEY_SPLIT_MIN else [rest]
            money = ([self._submit_money(self._read_money, grid, part, read_quantity) for part in parts if part]
                     if self.money is not None and rest else [])
            # Remaining 1x1 cells split across both CNN sessions, running simultaneously.
            if len(rest) >= CNN_SPLIT_MIN:
                half = self._pool.submit(self.art.shortlists, grid, rest[1::2], self._parallel_embedder)
                self.art.shortlists(grid, rest[0::2])
                half.result()
            else:
                self.art.shortlists(grid, rest)
        finally:
            job.result()
        gem_vetoed, confirmed = vetoes.result() if vetoes is not None else (set(), {})
        # Catalog refinements supersede the currency result. Vetoes remain pending or unknown.
        twin_hits = {f: confirmed[(f.row, f.col)] for f in singles
                     if (f.row, f.col) in confirmed and (f.row, f.col) not in gem_vetoed}
        superseded = gem_vetoed | {(f.row, f.col) for f in twin_hits}
        if superseded:
            result = _without(result, superseded)
            coins = coins - superseded
            rest = rest + [f for f in singles if (f.row, f.col) in superseded]
        bonus = {}
        if cands:
            scores = self._union_scores(grid, cands, rest)
            bonus = {f: ART_BONUS for f, v in zip(cands, scores) if v >= UNIQUE_MIN}
            if bonus:
                found = solve(busy, logits, bonus)
        tested = [f for f in found if not (f.width * f.height == 1 and (f.row, f.col) in coins)]
        twins = (lambda items: self._replaced_reads(grid, items)) if self.twins or self.liquids else None
        fused_jobs, prefetch = {}, []

        prefetching = self.money is not None and REREAD_PREFETCH

        def warm(cells: list[tuple[int, int]]) -> None:  # Run reread results now, ahead of the end of the path.
            if cells and prefetching:
                prefetch.append(self._submit_money(reread_prefetch.warm, cells, read_coins,
                                                  lambda fs: self._money_many(grid, fs), twins))

        if prefetching:  # Read linear pieces the CNN rejects as common right away (shortlist already cached).
            warm(reread_prefetch.common_cells(tested, lambda fs: self.art.shortlists(grid, fs),
                                              lambda f: self.art.margin(f)))

        def on_piece(piece: Piece) -> None:  # Second evidence in parallel with NCC for subsequent pieces.
            warm(reread_prefetch.candidate_cells(piece))
            if (USE_SECOND_EVIDENCE and piece.verdict is Verdict.UNIQUE and self.art.ensemble is not None
                    and piece.footprint not in fused_jobs):
                fused_jobs[piece.footprint] = self._pool.submit(self.art.fused, grid, piece.footprint)

        pieces = identify(grid, tested, self.art, on_piece)
        refined = self._neighbor_hypotheses(grid, busy, logits, found, bonus, pieces, coins)
        if refined is not None:  # Art changed segmentation. Read currency on new 1x1 cells and identify the pieces.
            found = refined
            read = {(f.row, f.col) for f in singles}
            fresh = [(f.row, f.col) for f in found if f.width * f.height == 1 and (f.row, f.col) not in read]
            leftover = {rc for rc in fresh if self._overlay_leftover(grid, rc)}  # Tooltip leftover, without an item.
            fresh = [rc for rc in fresh if rc not in leftover]
            if fresh:
                more = read_coins(fresh)
                fresh_vetoes = {rc: hit for rc, hit in self._replaced_reads(grid, more.items).items()
                                if hit.identity_pending}
                if fresh_vetoes:
                    more = _without(more, set(fresh_vetoes))
                    twin_hits.update({Footprint(c, r, 1, 1): hit for (r, c), hit in fresh_vetoes.items()})
                result = _merged(result, more)
                coins = coins | {(i.row, i.col) for i in more.items if i.art_read}
            tested = [f for f in found
                      if not (f.width * f.height == 1 and ((f.row, f.col) in coins or (f.row, f.col) in leftover))]
            pieces = identify(grid, tested, self.art, on_piece)
        ready, quantities, unread = dict(twin_hits), {}, ()
        identity_vetoes = {f: hit for f, hit in twin_hits.items() if hit.identity_pending}
        if self.money is not None:  # A column of 1x1 currency items joined by segmentation. Reread cell by cell.
            reread_prefetch.settle(prefetch)
            pieces, kept, split_hits = split_pieces.reread(
                pieces, read_coins, lambda fs: self._money_many(grid, fs), self.money.is_money_hit, twins,
                covered=lambda f: self._covered_cells(grid, f), overlay_leftover=lambda rc: self._overlay_leftover(grid, rc))
            result = _merged(result, kept) if kept.items else result
            unread = tuple((Footprint(i.col, i.row, 1, 1), False) for i in kept.items if not i.art_read)
            ready.update(split_hits)
            identity_vetoes.update({f: hit for f, hit in split_hits.items() if hit.identity_pending})
        for job_money in money:
            hits, counts = job_money.result()
            ready.update(hits)
            quantities.update(counts)
        ready.update(identity_vetoes)
        if rejected:
            self._protect_rejected_reads(grid, ready, rejected)
        if gem_vetoed:
            # Rereading a split or merged footprint cannot restore a vetoed currency cell.
            result = _without(result, gem_vetoed)
            pieces = [p for p in pieces if gem_vetoed.isdisjoint(split_pieces.footprint_cells(p.footprint))]
            ready = {f: hit for f, hit in ready.items() if (f.row, f.col) not in gem_vetoed}
            unread += tuple((Footprint(c, r, 1, 1), False) for r, c in sorted(gem_vetoed))

        def quantity(row: int, col: int) -> int | None:  # Stack already read in the parallel thread.
            return quantities[(row, col)] if (row, col) in quantities else read_quantity(row, col)

        inventory = self._inventory(self._decide(grid, pieces, ready, fused_jobs), quantity if read_quantity else None,
                                    rejected=rejected)
        self.last_other_pieces += unread
        if self.last_pending_items:
            pending = {(i.row, i.col): i for i in self.last_pending_items}
            vetoed_cells = {rc for rc, item in pending.items() if item.suggested_name is not None}
            if vetoed_cells:
                result = _without(result, vetoed_cells)
            items = {(i.row, i.col): i for i in result.items}
            new = len(pending.keys() - items.keys())
            result = replace(result, items=list((items | pending).values()),
                             unrecognized_cells=result.unrecognized_cells + new)
        # Output only: cells covered by the outline (nearly-full inventory). Changes no decisions.
        return replace(result, occupied_cells=covered(found)), inventory

    def _neighbor_hypotheses(self, grid, busy, logits, found, bonus, pieces, coins) -> list[Footprint] | None:
        def cnn(cands: list[Footprint]) -> None:  # Both CNN sessions together.
            if len(cands) >= CNN_SPLIT_MIN:
                half = self._pool.submit(self.art.shortlists, grid, cands[1::2], self._parallel_embedder)
                self.art.shortlists(grid, cands[0::2])
                half.result()
            else:
                self.art.shortlists(grid, cands)
        return neighbor_hypotheses(grid, self.art, busy, logits, found, bonus, pieces, coins, cnn)

    def _union_scores(self, grid: np.ndarray, cands: list[Footprint], rest: list[Footprint]) -> list[float]:
        """NCC for candidate merges. If there are many, do half in a worker (scores are independent)."""
        if len(cands) < UNION_SPLIT_MIN:
            return self.art.scores(grid, cands, also=rest)
        self.art.shortlists(grid, cands + rest)  # Already cached, except for cells just vetoed.
        other = self._pool.submit(self.art.scores, grid, cands[1::2])
        mine = self.art.scores(grid, cands[0::2])
        theirs = other.result()
        scores = [0.0] * len(cands)
        scores[0::2], scores[1::2] = mine, theirs
        return scores

    def _read_coins_split(self, read_coins, cells: list[tuple[int, int]]) -> SnapshotResult:
        """Currency reader in two halves: one in the pool's second worker (the first is
        running CNN), and one in the main thread. Cell results are identical because occupancy and multi-cell tests
        only inspect that cell and its neighbors. Restore the list to grid order."""
        if len(cells) < COIN_SPLIT_MIN:
            return read_coins(cells)
        other = self._pool.submit(read_coins, cells[1::2])
        mine = read_coins(cells[0::2])
        theirs = other.result()
        return SnapshotResult(
            items=sorted(mine.items + theirs.items, key=lambda i: (i.row, i.col)),
            empty_cells=mine.empty_cells + theirs.empty_cells,
            unrecognized_cells=mine.unrecognized_cells + theirs.unrecognized_cells,
            total_divine=mine.total_divine + theirs.total_divine,
            total_exalted=mine.total_exalted + theirs.total_exalted,
            elapsed_ms=max(mine.elapsed_ms, theirs.elapsed_ms))

    def read(self, grid: np.ndarray, skip: frozenset = frozenset(),
             read_quantity: Callable[[int, int], int | None] | None = None) -> Inventory:
        """`skip`: (row, column) of 1x1 cells already recognized by the currency reader."""
        return self._inventory(self.classify(grid, skip), read_quantity)



