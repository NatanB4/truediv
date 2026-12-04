from datetime import UTC, datetime, timedelta

import numpy as np

from truediv import footprint as fp
from truediv.footprint import Footprint, Piece, UniqueArt, UniquePrices, Verdict, identify, segment

NOW = datetime(2026, 11, 24, 20, 0, tzinfo=UTC)
F2 = Footprint(0, 0, 2, 1)


def _piece(score, names=("Headhunter",)):
    return Piece(F2, names, score)


def test_verdict_follows_the_absolute_ncc_of_the_best_unique():
    assert _piece(fp.UNIQUE_MIN + 0.01).verdict is Verdict.UNIQUE
    assert _piece(fp.UNIQUE_MIN - 0.05).verdict is Verdict.AMBIGUOUS
    assert _piece(fp.UNIQUE_MIN - fp.AMBIGUOUS_BAND - 0.01).verdict is Verdict.NOT_UNIQUE
    assert Piece(F2, (), 0.99).verdict is Verdict.NOT_UNIQUE


class _Embedder:
    def __init__(self, n=1):
        self.calls = 0

    def embed(self, crops):
        self.calls += 1
        return np.zeros((len(crops), 4), np.float32)


class _Head:
    # artwork: 0-3 2x1 uniques (0 and 1 nearly identical: tablets), 4 base 2x1, 5 unique 1x1
    kinds = np.array(["unique", "unique", "unique", "unique", "base", "unique"])
    sizes = np.array([(2, 1)] * 5 + [(1, 1)])
    icons = [""] * 6
    names = [["Clear Skies"], ["Unforeseen Consequences"], ["Headhunter"], ["Far Fifth"], ["Heavy Belt"], ["Ring"]]

    def similarities(self, feats):
        # shortlist order (ArcFace): 2, 0, 1, 3 ...; base 4 is never included
        return np.tile(np.array([0.8, 0.7, 0.9, 0.1, 0.99, 0.5], np.float32), (len(feats), 1))


class _Matcher:
    cal = type("Cal", (), {"pad": 2})()

    def __init__(self, ncc):
        self.values, self.asked = ncc, []

    def region(self, grid, f):
        return f

    def ncc(self, region, k):
        self.asked.append(k)
        return self.values.get(k, -1.0)


def _art(ncc):
    return UniqueArt(_Embedder(), _Head(), _Matcher(ncc))


GRID = np.zeros((262, 630, 3), np.uint8)


def test_identify_keeps_only_unique_arts_of_the_same_size_and_nearly_tied_names():
    art = _art({2: 0.50, 0: 0.90, 1: 0.89})
    piece, = identify(GRID, [F2], art)
    assert piece.names == ("Clear Skies", "Unforeseen Consequences") and piece.score == 0.90
    assert 4 not in art.matcher.asked  # the base is never a candidate


def test_cascade_opens_more_candidates_only_when_the_best_is_low():
    art = _art({2: 0.95, 0: 0.2, 1: 0.2, 3: 0.99})
    identify(GRID, [F2], art)
    assert 3 not in art.matcher.asked  # the best already cleared OPEN_BELOW: do not expand
    art = _art({2: 0.3, 0: 0.2, 1: 0.2, 3: 0.88})
    piece, = identify(GRID, [F2], art)
    assert 3 in art.matcher.asked and piece.name == "Far Fifth"


def test_segment_skips_cells_the_currency_reader_already_recognised(monkeypatch):
    class _Divider:
        def segment(self, grid, art=None, art_min=0.0):
            return [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1), F2.__class__(2, 0, 2, 1)]

    art = _art({5: 0.9, 2: 0.9})
    pieces = segment(GRID, art, _Divider(), skip=frozenset({(0, 0)}))
    assert [p.footprint for p in pieces] == [Footprint(1, 0, 1, 1), Footprint(2, 0, 2, 1)]


def _quote(item_id, value, *, corrupted=False, age=timedelta(hours=1)):
    return {"item_id": item_id, "value_divine": value, "corrupted": corrupted,
            "fetched_at": (NOW - age).isoformat()}


def test_price_is_the_cheapest_candidate_and_ignores_corrupted_or_old_quotes():
    names = {"unique:Clear Skies Delirium Tablet": "Clear Skies",
             "unique:Unforeseen Consequences Delirium Tablet": "Unforeseen Consequences",
             "unique:Headhunter Heavy Belt": "Headhunter"}
    payload = {"quotes": {
        "a": _quote("unique:Clear Skies Delirium Tablet", 0.4),
        "b": _quote("unique:Unforeseen Consequences Delirium Tablet", 0.1),
        "c": _quote("unique:Headhunter Heavy Belt", 9.9),
        "d": _quote("unique:Headhunter Heavy Belt", 1.0, corrupted=True),
        "e": _quote("unique:Headhunter Heavy Belt", 2.0, age=timedelta(days=8)),
    }}
    prices = UniquePrices(payload, names, now=NOW)
    sure = fp.UNIQUE_MIN + 0.1
    assert prices.value(_piece(sure, ("Clear Skies", "Unforeseen Consequences"))) == 0.1
    assert prices.value(_piece(sure)) == 9.9
    assert prices.value(_piece(fp.UNIQUE_MIN - 0.05)) is None  # ambiguity does not become profit
    assert prices.value(_piece(sure, ("Sem Cotação",))) is None


def test_identify_reports_each_piece_as_soon_as_it_is_decided():
    art = _art({2: 0.95, 5: 0.9})
    seen = []
    pieces = identify(GRID, [F2, Footprint(5, 0, 1, 1)], art, seen.append)
    assert seen == pieces and [p.footprint for p in seen] == [F2, Footprint(5, 0, 1, 1)]


class _CropEmbedder(_Embedder):
    """Features = maximum crop brightness (the fake head below prefers a dark crop)."""

    def __init__(self):
        super().__init__()
        self.crops = []

    def embed(self, crops):
        self.crops += [c.copy() for c in crops]
        return np.array([[float(c.max()), 0, 0, 0] for c in crops], np.float32)


class _BrightHead(_Head):
    def similarities(self, feats):
        dark = (feats[:, :1] < 100).astype(np.float32)  # crop without letters: artwork 3 moves up
        return np.hstack([np.tile([0.8, 0.7, 0.9], (len(feats), 1)), 0.1 + dark, np.tile([0.99, 0.5], (len(feats), 1))])


def test_cnn_preselection_sees_the_crop_without_the_text_on_top(monkeypatch):
    """Text box over the item (Dusk Vigil in the measurement sample with "ALT Inspect"). The head margin comes
    from the crop whose mask was filled from neighbors. The shortlist still uses the raw crop."""
    grid = np.full((262, 630, 3), 40, np.uint8)
    grid[10:20, 5:40] = 255  # bright "letters" within the rectangle
    mask = np.zeros(grid.shape[:2], bool)
    mask[8:22, 3:42] = True
    monkeypatch.setattr(UniqueArt, "_occlusion", staticmethod(lambda g: mask))
    art = UniqueArt(_CropEmbedder(), _BrightHead(), _Matcher({}))
    ranked, = art.shortlists(grid, [F2])
    raw, filled = art.embedder.crops
    assert np.array_equal(raw, grid[0:52, 0:105]) and filled.max() < 100  # no lettering remains
    assert ranked[0] == 2  # the shortlist still comes from the raw crop
    assert abs(art.margin(F2) - 0.11) < 1e-6  # margin from the filled view (raw: 0.9 − 0.99)
    monkeypatch.setattr(UniqueArt, "_occlusion", staticmethod(lambda g: np.zeros(g.shape[:2], bool)))
    plain = UniqueArt(_CropEmbedder(), _BrightHead(), _Matcher({}))
    ranked, = plain.shortlists(grid, [F2])
    assert len(plain.embedder.crops) == 1 and ranked[0] == 2  # no text: a single crop, as before
    assert abs(plain.margin(F2) + 0.09) < 1e-6


def test_unique_without_a_trustworthy_name_stays_unique_but_unnamed():
    """Unique tablet with out-of-catalog artwork (measurement samples): NCC 0.75–0.77 against another tablet
    with a different name less than 0.05 away. It remains unique (confirmed by the user in the native set), but unnamed.
    Strong artwork with a close rival (Cruel Hegemony 0.842/0.793; Guiding Palm of the Heart 0.898/0.865) keeps the name."""
    from truediv import hypotheses

    f = Footprint(0, 0, 1, 1)
    assert fp.NAME_MIN == hypotheses.STRONG_MIN
    spiral = Piece(f, ("Wraeclast Besieged",), 0.747, rival=0.747)
    assert spiral.verdict is Verdict.UNIQUE and not spiral.named
    assert not Piece(f, ("The Grand Project",), 0.774, rival=0.745).named
    assert Piece(f, ("Cruel Hegemony",), 0.842, rival=0.793).named  # strong artwork: the name stands, even with a close rival
    assert Piece(f, ("Guiding Palm of the Heart",), 0.898, rival=0.865).named
    assert Piece(f, ("Threaded Light",), 0.702, rival=0.369).named  # weak artwork with no rival: the name stands, as before
    assert Piece(f, ("Headhunter",), 0.9).named
    prices = UniquePrices({"quotes": {"q": _quote("unique:a", 3.0)}}, {"unique:a": "Wraeclast Besieged"})
    assert prices.value(spiral) is None  # without a reliable name there is no value


def test_identify_records_the_rival_of_another_name_and_the_suggestions():
    class _Head:
        names = [["A"], ["A"], ["B"], ["C"]]

    class _Art:
        head = _Head()

        def shortlists(self, grid, found):
            return None

        def best(self, grid, f):
            return [(0.76, 0), (0.75, 1), (0.74, 2), (0.60, 3)]  # artwork 1 is an alternate art of the same name, so it is no rival

    piece = identify(None, [Footprint(0, 0, 1, 1)], _Art())[0]
    assert piece.rival == 0.74 and piece.suggestions == ("A", "B", "C") and not piece.named
