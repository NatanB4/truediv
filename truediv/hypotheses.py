"""Second segmentation step: nearby outlines for pieces not classified as unique (1x1 joined to
a neighbor, or a broken-up large item), confirmed by a unique's art (split out from footprint.py)."""

from .footprint import UNIQUE_MIN, Piece, UniqueArt, Verdict
from .segmenter import ART_BONUS, SPLIT_GAP, SPLIT_MAX, SPLIT_PIECES, Footprint, neighbor_details, solve

__all__ = ["hypothesis_bonus", "hypothesis_pools", "neighbor_hypotheses"]

# Neighboring outline hypothesis: rebuilding a piece needs more evidence than merging pieces.
# NCC >= 0.75 and a positive margin over common art. Synthetics in half A: correct matches score 0.78–0.97
# with a 0.08–0.27 margin. The false match (hammer background) scores 0.68 with a −0.05 margin.
HYPOTHESIS_MIN, HYPOTHESIS_MARGIN = 0.75, 0.0
# Skip rebuilding a parent piece that the head recognizes as common (margin < −0.1). In development
# data, accepted hypotheses come from pieces with a margin >= −0.02, and this filter halves the CNN work.
PARENT_MARGIN = -0.1
# Strong art (S3c2): a hypothesis with clear confirmation from unique art (NCC >= STRONG_MIN) can relax
# the parent margin (down to STRONG_PARENT) and its own margin (down to STRONG_MARGIN, since the CNN must still
# shortlist the art). The threshold was measured on a labeled sample and a segmentation evaluation with 80 per type
# (exp_contour/strong_calib.py). Of the 2,811 hypotheses that only strong art would approve, no false
# one exceeds 0.704. Correct bench hypotheses score 0.80–0.98. The verification measurement only checks this.
STRONG_MIN, STRONG_MARGIN, STRONG_PARENT = 0.80, -0.1, -0.2
# The boundary margin (SPLIT_GAP) drops only for a piece minus a full strip covered by text
# or a tooltip (STRIP_COVER), where the solver joined the item to the overlaid strip. In missed cases in the sample, the
# strip has 0.03–0.60 coverage, versus 0 in native captures. Running every crop for every large piece
# cost ~16 ms of CNN time per native inventory.
STRIP_COVER = 0.01
# Text or tooltip over the hypothesis itself (S3/uniques): the "ALT Inspect" box makes
# the boundary classifier see the item edge as interior (Dusk Vigil in the measurement sample: 6.9 and 9.9,
# above SPLIT_MAX). A strong-art hypothesis covered over at least OCCLUDED_MIN of the rectangle bypasses the
# cut-boundary limit and margin. The STRONG_MIN NCC still applies (with text excluded from the
# NCC mask). The lower bound comes from STRIP_COVER. Calibration (strong_calib.py) verifies that
# no new incorrect hypothesis exceeds STRONG_MIN in the measurement sample and contour_bench.
OCCLUDED_MIN = STRIP_COVER
# Large item split into 3 pieces (S3/uniques: Geofri's Sanctuary and Trephina in the measurement sample, with one
# piece crossing the bottom edge). A strong-art hypothesis can crop up to STRONG_PIECES pieces,
# using only the boundary margin (SPLIT_GAP and SPLIT_MAX). Rebuilding an item split into 3 is a
# merge case (merge_candidates), so it uses the merge threshold UNIQUE_MIN rather than STRONG_MIN. In the measurement sample and
# contour_bench (exp_contour/strong_calib.py, 80 per type), none of the 162 false 3-piece
# hypotheses exceeds 0.436. One- and two-piece hypotheses reach 0.695 (apart from 3 rectangles with disputed labels,
# 0.92–0.96), so they keep STRONG_MIN.
STRONG_PIECES = 3
# Piece minus a text-covered strip when the CNN rejects the unique (its own margin <= STRONG_MARGIN). With a
# tooltip over the neighboring cell, the head gets shortlisting wrong (measurement sample: Kalandra's Touch, margin −0.356, below even
# SKIP_MARGIN, NCC 0.829 and next-best art 0.254). Narrow exception: run NCC without the
# gate only for this hypothesis, and require the usual strong art (STRONG_MIN) and a COVERED_LEAD margin over the best art of a different
# name (the same as the grayscale NCC margin, unique_art.GREY_LEAD).
COVERED_LEAD = 0.15


def neighbor_hypotheses(grid, art: UniqueArt, busy, logits, found: list[Footprint], bonus: dict,
                        pieces: list[Piece], coins, cnn=None) -> list[Footprint] | None:
    """Neighboring hypotheses (neighbor_candidates) for pieces the head does not classify as common and
    that unique art confirms (HYPOTHESIS_MIN and margin) get a bonus and are rebuilt by the solver. Those with
    strong art (STRONG_*) pass without margins. Never split up a piece already classified as unique or read as currency.
    `cnn(rectangles)`: prepares the shortlist (the reader splits the work between the two sessions).
    None: nothing changed."""
    extra = hypothesis_bonus(grid, art, logits, found, pieces, coins, cnn)
    if not extra:
        return None
    keep = {p.footprint: ART_BONUS for p in pieces  # Keep already identified uniques as they are.
            if p.verdict is Verdict.UNIQUE and p.footprint.width * p.footprint.height > 1}
    refined = solve(busy, logits, {**keep, **bonus, **extra})
    return refined if set(refined) != set(found) else None


def hypothesis_pools(grid, art: UniqueArt, logits, found: list[Footprint], pieces: list[Piece],
                     coins) -> tuple[list[Footprint], list[Footprint]]:
    """(ordinary hypotheses, hypotheses only strong art can approve). Ordinary hypotheses pass the boundary
    margin (SPLIT_GAP, waived for a piece minus a text-covered strip, _covered_strip: in the measurement sample, Ingenuity
    2x1 joined to the tooltip strip, margin 2.26, NCC 0.795, own margin 0.30, with the remaining strip cell not
    read, unique_reader._overlay_leftover), the cut-boundary limit (SPLIT_MAX), SPLIT_PIECES, and
    the parent margin. Strong hypotheses pass the STRONG_PARENT floor and one of: boundary margin, covered strip
    (_covered_strip), or text covering the hypothesis itself (OCCLUDED_MIN, with no boundary limit)."""
    unique = {p.footprint for p in pieces if p.verdict is Verdict.UNIQUE}
    open_pieces = {i for i, f in enumerate(found) if f not in unique
                   and not (f.width * f.height == 1 and (f.row, f.col) in coins)}
    details = neighbor_details(logits, found, open_pieces, STRONG_PIECES)
    if not details:
        return [], []
    owner = {(r, c): f for f in found for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
    common, strong = [], []
    for h, (n, top, worst) in details.items():
        narrow = top < SPLIT_MAX and worst <= SPLIT_GAP
        if not narrow and (n > SPLIT_PIECES or (top >= SPLIT_MAX and art.occluded(grid, h) < OCCLUDED_MIN)):
            continue  # Without a margin, only with overlaid text (cheap test before the margin).
        parent = max(art.margin(owner[(r, c)]) for r in range(h.row, h.row + h.height)
                     for c in range(h.col, h.col + h.width))
        strip = not narrow and parent >= STRONG_PARENT and _covered_strip(grid, art, h, owner)
        if (narrow or (strip and top < SPLIT_MAX)) and parent >= PARENT_MARGIN and n <= SPLIT_PIECES:
            common.append(h)  # The covered strip explains the margin because the overlaid panel makes the piece's boundaries strong.
        elif parent >= STRONG_PARENT and (narrow or strip or art.occluded(grid, h) >= OCCLUDED_MIN):
            strong.append(h)
    return common, strong


def _covered_strip(grid, art: UniqueArt, h: Footprint, owner: dict) -> bool:
    """The hypothesis is one piece minus a whole strip (1 row or 1 column) covered by text or a tooltip
    box."""
    p = owner[(h.row, h.col)]
    if any(owner[(r, c)] != p for r in range(h.row, h.row + h.height) for c in range(h.col, h.col + h.width)):
        return False
    if h.width == p.width and h.height == p.height - 1:
        strip = Footprint(p.col, p.row if h.row > p.row else p.row + p.height - 1, p.width, 1)
    elif h.height == p.height and h.width == p.width - 1:
        strip = Footprint(p.col if h.col > p.col else p.col + p.width - 1, p.row, 1, p.height)
    else:
        return False
    return art.occluded(grid, strip) >= STRIP_COVER


def hypothesis_bonus(grid, art: UniqueArt, logits, found, pieces, coins, cnn=None) -> dict[Footprint, float]:
    """Art bonus for confirmed neighboring hypotheses, ordinary or strong-art."""
    common, strong = hypothesis_pools(grid, art, logits, found, pieces, coins)
    if not common and not strong:
        return {}
    (cnn or (lambda fs: art.shortlists(grid, fs)))(common + strong)  # CNN first. NCC only for candidates that pass the margin.
    pool = common + strong
    common_ok = [f for f in common if art.margin(f) > HYPOTHESIS_MARGIN]
    strong = [f for f in common + strong if f not in common_ok and art.margin(f) > STRONG_MARGIN]
    scores = art.scores(grid, common_ok + strong)
    owner = {(r, c): f for f in found for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}

    def floor(f: Footprint) -> float:
        if f in common_ok:
            return HYPOTHESIS_MIN
        cut = {owner[(r, c)] for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
        return UNIQUE_MIN if len(cut) > SPLIT_PIECES else STRONG_MIN
    out = {f: ART_BONUS for f, v in zip(common_ok + strong, scores) if v >= floor(f)}
    for f in pool:  # The CNN rejects it, but the piece only joined the item to the tooltip strip. Art decides on its own.
        if art.margin(f) <= STRONG_MARGIN and _covered_strip(grid, art, f, owner) and art.confirm_covered(
                grid, f, STRONG_MIN, COVERED_LEAD):
            out[f] = ART_BONUS
    return out
