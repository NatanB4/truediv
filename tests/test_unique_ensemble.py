import numpy as np

from truediv import footprint as fp
from truediv.footprint import Footprint, UniqueArt
from truediv.unique_ensemble import Ensemble

F = Footprint(0, 0, 2, 2)


def _ensemble(margin_sims):
    e = object.__new__(Ensemble)
    e.sizes = np.array([(2, 2)] * 4)
    e.unique = np.array([True, True, False, False])
    e.to_app = [5, None, 6, 7]
    e.trained = 4
    e._icons = {}
    e.sims = np.array(margin_sims, np.float32)
    return e


def test_fused_uses_the_margin_alone_when_it_is_clear():
    e = _ensemble([0.9, 0.1, 0.4, 0.2])  # margin +0.5
    assert abs(e.fused(e.sims, np.zeros((105, 105, 3), np.uint8), (2, 2)) - 1.5) < 1e-6
    e = _ensemble([0.1, 0.0, 0.6, 0.2])  # margin −0.5
    assert abs(e.fused(e.sims, np.zeros((105, 105, 3), np.uint8), (2, 2)) + 1.5) < 1e-6


def test_recall_candidates_map_to_the_app_head_and_skip_unknown_names():
    e = _ensemble([0.9, 0.8, 0.95, 0.1])
    assert e.recall_candidates(e.sims, (2, 2)) == [5]  # artwork 1 is absent from the app's head


class _Embedder:
    def embed(self, crops):
        return np.zeros((len(crops), 4), np.float32)


class _Head:
    kinds = np.array(["unique"] * 8)
    sizes = np.array([(2, 2)] * 8)
    icons = [""] * 8
    names = [[f"U{k}"] for k in range(8)]

    def similarities(self, feats):
        return np.tile(np.linspace(0.9, 0.2, 8).astype(np.float32), (len(feats), 1))


class _Region:
    def __init__(self, blocked):
        self.blocked = np.full((10, 10), blocked)


class _Matcher:
    cal = type("Cal", (), {"pad": 2})()

    def __init__(self, blocked):
        self.blocked, self.asked = blocked, []

    def region(self, grid, f):
        return _Region(self.blocked)

    def ncc(self, region, k):
        self.asked.append(k)
        return 0.9 if k == 5 else 0.3


class _Ens:
    meta = [None] * 4

    def similarities(self, feats):
        return np.zeros((len(feats), 4), np.float32)

    def recall_candidates(self, sims, size):
        return [5, 0]


def test_sockets_open_the_ensemble_shortlist_and_can_find_the_right_art():
    grid = np.zeros((262, 630, 3), np.uint8)
    art = UniqueArt(_Embedder(), _Head(), _Matcher(True), _Ens())
    assert art.best(grid, F)[0] == (0.9, 5)  # artwork 5 came in only through the ensemble list
    art = UniqueArt(_Embedder(), _Head(), _Matcher(False), _Ens())
    art.best(grid, F)
    assert 5 not in art.matcher.asked[:fp.TOP]  # no sockets: only the app list (and the cascade)


def test_tooltip_mask_finds_the_two_stacked_key_badges_and_the_text():
    import cv2

    from truediv.unique_match import tooltip_mask

    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    beige = (110, 160, 200)  # BGR: r 200, g 160, b 110
    cv2.rectangle(grid, (300, 100), (325, 106), beige, -1)  # upper key (26x7)
    cv2.rectangle(grid, (300, 120), (325, 126), beige, -1)  # lower key, 20 px below
    cv2.putText(grid, "Inspect", (330, 107), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (230, 230, 230), 1)
    mask = tooltip_mask(grid)
    assert mask[103, 310] and mask[123, 340] and not mask[20, 20]
    assert not tooltip_mask(np.full((262, 630, 3), (45, 16, 10), np.uint8)).any()


class _LowMatcher(_Matcher):
    def ncc(self, region, k):
        self.asked.append(k)
        return {6: 0.76, 7: 0.80}.get(k, 0.3)


class _CascadeEns(_Ens):
    def recall_candidates(self, sims, size, top=15):
        return [6, 7][:top]


def test_ensemble_cascade_without_sockets_needs_a_high_ncc():
    class _FewHead(_Head):
        kinds = np.array(["unique"] * 3 + ["base"] * 5)  # short app list (3) with no correct match

    art = UniqueArt(_Embedder(), _FewHead(), _LowMatcher(False), _CascadeEns())
    scored = art.best(np.zeros((262, 630, 3), np.uint8), F)
    assert scored[0] == (0.80, 7)  # 0.80 >= 0.78 qualifies
    assert all(k != 6 for _, k in scored)  # 0.76 < 0.78 is excluded


class _ViewEns(_Ens):
    """Fake second evidence: high only in the crop without bright lettering."""

    def fused(self, sims, crop, size):
        return 1.0 if crop.max() < 100 else -1.0


def test_second_evidence_takes_the_better_view_when_text_covers_the_item(monkeypatch):
    grid = np.full((262, 630, 3), 40, np.uint8)
    grid[10:20, 5:40] = 255  # letters over the item in F
    mask = np.zeros(grid.shape[:2], bool)
    mask[8:22, 3:42] = True
    monkeypatch.setattr(UniqueArt, "_occlusion", staticmethod(lambda g: mask))
    art = UniqueArt(_Embedder(), _Head(), _Matcher(False), _ViewEns())
    assert art.fused(grid, F) == 1.0  # the filled view confirms; the raw view alone rejected it
    monkeypatch.setattr(UniqueArt, "_occlusion", staticmethod(lambda g: np.zeros(g.shape[:2], bool)))
    art = UniqueArt(_Embedder(), _Head(), _Matcher(False), _ViewEns())
    assert art.fused(grid, F) == -1.0  # no text detected: raw view only, as before


class _BrightEmbedder:
    def embed(self, crops):
        return np.array([[float(c.max()), 0, 0, 0] for c in crops], np.float32)


class _CoverHead:
    """2x2 artwork: 0 and 1 are unique, and 2 is common. With bright letters in the crop, the head says
    common (margin −0.2); with text filled in, unique (+0.1)."""
    kinds = np.array(["unique", "unique", "base"])
    sizes = np.array([(2, 2)] * 3)
    icons = [""] * 3
    names = [["U0"], ["U1"], ["B2"]]

    def similarities(self, feats):
        return np.array([[0.8 if f[0] < 100 else 0.5, 0.3, 0.7] for f in feats], np.float32)


class _MaskedMatcher(_Matcher):
    def __init__(self, masked_ncc):
        super().__init__(False)
        self.masked_ncc = masked_ncc

    def region(self, grid, f, extra=None):
        r = _Region(False)
        r.masked = extra is not None
        return r

    def ncc(self, region, k):
        return self.masked_ncc if region.masked and k == 1 else (0.35 if k == 0 else 0.3)


class _OneEns(_Ens):
    def recall_candidates(self, sims, size, top=None):
        return [1]


def test_tooltip_rule_opened_only_by_the_filled_view_needs_high_art(monkeypatch):
    """The tooltip rule triggered only by the filled view (raw margin below TOOLTIP_MARGIN) requires NCC >=
    ENSEMBLE_CASCADE_MIN. The tip of a 3x1 item whose strip read as text became Prized Pain at 0.70 in the
    measurement sample. Dusk Vigil scores 0.90."""
    grid = np.full((262, 630, 3), 40, np.uint8)
    grid[10:20, 5:40] = 255
    mask = np.zeros(grid.shape[:2], bool)
    mask[8:22, 3:42] = True  # ~5% of rectangle F (2x2)
    monkeypatch.setattr(UniqueArt, "_occlusion", staticmethod(lambda g: mask))
    for ncc, best in ((fp.ENSEMBLE_CASCADE_MIN - 0.08, 0), (fp.ENSEMBLE_CASCADE_MIN + 0.07, 1)):
        art = UniqueArt(_BrightEmbedder(), _CoverHead(), _MaskedMatcher(ncc), _OneEns())
        assert art.best(grid, F)[0][1] == best


class _MarginHead(_Head):
    """Head with common artwork: the margin (best unique − best common) comes from `common`."""

    def __init__(self, common):
        self.kinds = np.array(["unique"] * 4 + ["base"] * 4)
        self.common = common

    def similarities(self, feats):
        row = np.array([0.6, 0.5, 0.4, 0.3] + [0.6 - self.common] * 4, np.float32)
        return np.tile(row, (len(feats), 1))


class _SureMatcher(_Matcher):
    def ncc(self, region, k):
        self.asked.append(k)
        return 0.9 if k == 5 else 0.85  # app list already confirms (>= OPEN_BELOW)


def test_socket_recall_opens_only_like_the_app_cascade():
    import truediv.unique_art as ua

    grid = np.zeros((262, 630, 3), np.uint8)
    art = UniqueArt(_Embedder(), _Head(), _SureMatcher(True), _Ens())
    art.best(grid, F)
    assert 5 not in art.matcher.asked  # app list NCC already >= OPEN_BELOW: the ensemble does not open
    art = UniqueArt(_Embedder(), _MarginHead(ua.CASCADE_MARGIN - 0.05), _Matcher(True), _Ens())
    art.best(grid, F)
    assert 5 not in art.matcher.asked  # ArcFace rejects the unique (margin < CASCADE_MARGIN)
    art = UniqueArt(_Embedder(), _MarginHead(ua.CASCADE_MARGIN + 0.05), _Matcher(True), _Ens())
    assert art.best(grid, F)[0] == (0.9, 5)  # within the rule: opens as before


def test_ensemble_cascade_stays_closed_when_the_cnn_clearly_says_common():
    import truediv.unique_art as ua

    grid = np.zeros((262, 630, 3), np.uint8)
    for common, opens in ((ua.ENSEMBLE_CASCADE_MARGIN - 0.05, False), (ua.ENSEMBLE_CASCADE_MARGIN + 0.05, True)):
        art = UniqueArt(_Embedder(), _MarginHead(common), _LowMatcher(False), _CascadeEns())
        art.best(grid, F)
        assert (7 in art.matcher.asked) is opens
