from datetime import UTC, datetime

import numpy as np
import pytest

from truediv import unique_reader
from truediv.footprint import UNIQUE_MIN, Footprint, Piece
from truediv.payloads import Payloads
from truediv.runs import Stack, gained
from truediv.money_reader import MoneyPrices
from truediv.pixel_cache import PixelLRU
from truediv.unique_reader import UniqueReader


class _Prices:
    def value(self, piece):
        return {"Headhunter": 9.9, "Clear Skies": 0.4}.get(piece.name)


class _Art:
    def __init__(self, money_margin=0.5):
        self.value = money_margin

    def money_margin(self, grid, f):
        return self.value

    def fused(self, grid, f):
        return None  # sem o ensemble

    def occluded(self, grid, f):
        return 0.0  # sem texto por cima


class _FirmDivider:
    """Divisas firmes em toda a grade: nenhuma hipótese vizinha de contorno aparece."""

    def predict(self, grid):
        edges = {("v", r, c): 10.0 for r in range(5) for c in range(11)}
        edges.update({("h", r, c): 10.0 for r in range(4) for c in range(12)})
        return np.ones((5, 12), bool), edges


def _reader(monkeypatch, pieces, calls=None, money=None, money_margin=0.5):
    reader = object.__new__(UniqueReader)  # sem carregar o modelo ONNX
    reader.embedder = None
    reader.divider = _FirmDivider()
    reader.art = _Art(money_margin)
    reader.prices = _Prices()
    reader.money = money
    reader.currency_value = lambda key: {"divine": 1.0}.get(key, 0.0)
    reader._money_arts = {}
    reader.money_prices = MoneyPrices({})
    reader._money_cache = PixelLRU(64)

    def fake_segment(grid, art, divider, skip):
        if calls is not None:
            calls.append(skip)
        return pieces

    monkeypatch.setattr(unique_reader, "segment", fake_segment)
    return reader


def test_only_confirmed_uniques_become_inventory_entries(monkeypatch):
    sure, doubt = UNIQUE_MIN + 0.1, UNIQUE_MIN - 0.05
    pieces = [
        Piece(Footprint(0, 0, 2, 1), ("Headhunter",), sure),  # confirmado
        Piece(Footprint(2, 0, 1, 1), ("Clear Skies",), sure),  # confirmado
        Piece(Footprint(3, 0, 1, 1), ("Clear Skies",), sure),  # outro igual: soma
        Piece(Footprint(4, 0, 2, 2), ("Powertread",), doubt),  # ambíguo: fica de fora
        Piece(Footprint(6, 0, 2, 2), ("Sem Cotação",), sure),  # sem preço: entra valendo 0
    ]
    calls = []
    found = _reader(monkeypatch, pieces, calls).read(np.zeros((262, 630, 3), np.uint8), frozenset({(4, 11)}))
    assert found == {"unique:Headhunter": Stack(1, 9.9), "unique:Clear Skies": Stack(2, 0.4),
                     "unique:Sem Cotação": Stack(1, 0.0)}
    assert calls == [frozenset({(4, 11)})]  # células de moeda seguem para o segmentador como "pular"


def test_a_unique_already_in_the_hideout_is_not_loot():
    base = {"divine": Stack(3, 1.0), "unique:Headhunter": Stack(1, 9.9)}
    back = {"divine": Stack(3, 1.0), "unique:Headhunter": Stack(1, 9.9), "unique:Clear Skies": Stack(1, 0.4)}
    assert gained(base, back) == {"unique:Clear Skies": Stack(1, 0.4)}


def test_missing_model_files_raise_so_the_engine_turns_the_feature_off(tmp_path):
    with pytest.raises(FileNotFoundError):
        UniqueReader(tmp_path, catalog=None)


def test_payload_rows_use_the_unique_name_category_and_icon():
    class _Catalog:
        def get(self, key):
            return None

    payloads = Payloads(_Catalog())
    payloads.describe = lambda key: ("Headhunter", "Únicos", "file:///hh.png") if key == "unique:Headhunter" else None
    row, = payloads.items({"unique:Headhunter": Stack(1, 9.9)})
    assert (row["name"], row["category"], row["icon"], row["total"]) == ("Headhunter", "Únicos", "file:///hh.png", 9.9)


class _Money:
    waystone_idx = {}

    def __init__(self, hits):
        self.hits, self.asked = hits, []

    def read(self, region):
        self.asked.append(region.shape)
        return self.hits.pop(0)

    def read_many(self, regions):
        return [self.read(r) for r in regions]

    def is_money_hit(self, hit):
        return hit is not None and hit.score > 0.6 and hit.score > hit.other


def test_cells_that_are_not_unique_go_to_the_money_reader(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    tablet = Art("Overgrown Tablet", True, "Tablet", tmp_path / "t.png")
    divine = Art("Divine Orb", True, "Currency", tmp_path / "d.png", "divine")
    ring = Art("Gold Ring", False, "Ring", tmp_path / "r.png")
    pieces = [
        Piece(Footprint(0, 0, 1, 1), ("Clear Skies",), UNIQUE_MIN + 0.1),  # único: o veto lê, mas o monetário perde
        Piece(Footprint(1, 0, 1, 1), (), -1.0),  # tábua
        Piece(Footprint(2, 0, 1, 1), (), -1.0),  # moeda do app que o leitor de moedas não pegou
        Piece(Footprint(3, 0, 1, 1), (), -1.0),  # anel: vence a arte não monetária
        Piece(Footprint(4, 0, 2, 2), (), -1.0),  # maior que 1x1: nunca é monetário
    ]
    money = _Money([MoneyHit(tablet, 0.3, 0.2), MoneyHit(tablet, 0.9, 0.3), MoneyHit(divine, 0.85, 0.4),
                    MoneyHit(tablet, 0.7, 0.8)])
    reader = _reader(monkeypatch, pieces, money=money)
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"unique:Clear Skies": Stack(1, 0.4), "tablet:Overgrown Tablet": Stack(1, 0.0),
                     "divine": Stack(1, 1.0)}
    assert len(money.asked) == 4  # o 2x2 nunca é lido
    assert reader.describe("tablet:Overgrown Tablet")[:2] == ("Overgrown Tablet", "Tablets")
    assert reader.describe("divine") is None  # o nome vem do catálogo de moedas
    assert ring  # (arte não monetária só aparece como "outro" no leitor)


def test_equipment_looking_cells_still_reach_the_money_reader(monkeypatch, tmp_path):
    """Gemas Lineage: a cabeça não conhece a arte e a margem fica negativa, mas elas valem muito."""
    from truediv.money_reader import Art, MoneyHit
    lineage = Art("Oisín's Oath", True, "Gems", tmp_path / "l.png", "exchange:oisins-oath")
    money = _Money([MoneyHit(lineage, 0.9, 0.3)])
    reader = _reader(monkeypatch, [Piece(Footprint(1, 0, 1, 1), (), -1.0)], money=money, money_margin=-0.4)
    assert list(reader.read(np.zeros((262, 630, 3), np.uint8))) == ["exchange:oisins-oath"] and len(money.asked) == 1


def test_money_veto_turns_a_1x1_candidate_into_money(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    rune = Art("Greater Robust Rune", True, "Runes", tmp_path / "r.png", "greater-robust-rune")
    pieces = [Piece(Footprint(0, 0, 1, 1), ("Some Ring",), UNIQUE_MIN + 0.08),  # monetário bate o único: vetado
              Piece(Footprint(1, 0, 1, 1), ("Clear Skies",), UNIQUE_MIN + 0.2)]  # único bate o monetário: fica
    money = _Money([MoneyHit(rune, UNIQUE_MIN + 0.2, 0.3), MoneyHit(rune, UNIQUE_MIN + 0.1, 0.3)])
    found = _reader(monkeypatch, pieces, money=money, money_margin=-1.0).read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"greater-robust-rune": Stack(1, 0.0), "unique:Clear Skies": Stack(1, 0.4)}


def test_money_outside_the_currency_catalog_gets_the_feed_price(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit, MoneyPrices
    siphoner = Art("Vaal Siphoner", True, "IncubatorStackable", tmp_path / "v.png")
    tablet = Art("Abyss Tablet", True, "Tablet", tmp_path / "t.png", "tablet:abyss-tablet-rare")
    pieces = [Piece(Footprint(0, 0, 1, 1), (), -1.0), Piece(Footprint(1, 0, 1, 1), (), -1.0)]
    reader = _reader(monkeypatch, pieces, money=_Money([MoneyHit(siphoner, 0.9, 0.2), MoneyHit(tablet, 0.9, 0.2)]))
    reader.currency_value = lambda key: None  # nenhum dos dois está no catálogo de moedas do app
    when = datetime.now(UTC).isoformat()
    reader.money_prices = MoneyPrices({"quotes": {
        "a": {"item_id": "exchange:vaal-siphoner", "value_divine": 0.0011, "fetched_at": when},
        "b": {"item_id": "tablet:abyss-tablet-rare", "value_divine": 0.75, "variant": "Rare", "fetched_at": when},
        "c": {"item_id": "tablet:abyss-tablet-normal", "value_divine": 0.41, "variant": "Normal", "fetched_at": when},
    }}, {"tablet:abyss-tablet-rare": "Abyss Tablet", "tablet:abyss-tablet-normal": "Abyss Tablet"})
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert found == {"money:Vaal Siphoner": Stack(1, 0.0011), "tablet:abyss-tablet-rare": Stack(1, 0.41)}
    assert reader.describe("tablet:abyss-tablet-rare")[:2] == ("Abyss Tablet", "Tablets")


def test_scan_reads_coins_only_on_1x1_pieces_and_skips_them_afterwards(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1), Footprint(2, 0, 2, 2)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    tested = []
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: tested.extend(found) or [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            self.calls = getattr(self, "calls", []) + [(list(found), embedder)]
            return [[] for _ in found]

        def money_margin(self, grid, f):
            return -1.0

        def scores(self, grid, footprints, also=()):  # hipóteses vizinhas: nenhuma arte confirma
            return [-1.0] * len(footprints)

        def margin(self, f):
            return -1.0

    reader = object.__new__(UniqueReader)
    reader.divider, reader.art, reader.money = _Divider(), _ScanArt(), None
    reader._parallel_embedder = "paralela"
    reader._pool = ThreadPoolExecutor(max_workers=1)
    asked = []

    def read_coins(cells):
        asked.append(sorted(cells))
        return SnapshotResult([DetectedItem(0, 0, "divine", "Divine Orb", 3, 1.0, 1.0, 3.0, 0.0)], 0, 0, 3.0, 0.0, 1.0)

    result, extras = reader.scan(np.zeros((262, 630, 3), np.uint8), read_coins)
    assert asked == [[(0, 0), (0, 1)]]  # (linha, coluna) das duas peças 1x1
    # a CNN da thread paralela vê o item grande; a principal, só a 1x1 que não virou moeda
    assert reader.art.calls == [([Footprint(2, 0, 2, 2)], "paralela"), ([Footprint(1, 0, 1, 1)], None)]
    assert tested == [Footprint(1, 0, 1, 1), Footprint(2, 0, 2, 2)]  # a moeda reconhecida não é testada
    assert result.total_divine == 3.0 and extras == {}


def test_gem_veto_needs_a_strong_gem_that_beats_the_unique(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    rune = Art("Some Rune", True, "Runes", tmp_path / "r.png", "rune")
    sure = UNIQUE_MIN + 0.12
    pieces = [Piece(Footprint(c, 0, 1, 1), (f"Ring {c}",), sure) for c in range(3)]
    hits = [MoneyHit(rune, 0.3, 0.3, gem=sure + 0.05),  # gema forte e acima do único: vetado
            MoneyHit(rune, 0.3, 0.3, gem=sure - 0.01),  # gema abaixo do único: fica único
            MoneyHit(rune, 0.3, 0.3, gem=0.79)]  # gema abaixo de 0,80: fica único
    if sure - 0.01 < 0.80:
        hits[1] = MoneyHit(rune, 0.3, 0.3, gem=0.79)
    found = _reader(monkeypatch, pieces, money=_Money(hits), money_margin=-1.0).read(np.zeros((262, 630, 3), np.uint8))
    assert sorted(found) == ["unique:Ring 1", "unique:Ring 2"]


def test_scan_works_on_the_reference_grid_and_coins_get_grid_positions(monkeypatch):
    """1440p: contorno/CNN na grade de 630x262; o leitor de moedas recebe (linha, coluna)
    e lê a captura original (o motor passa a ele a grade na resolução da tela)."""
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import SnapshotResult

    seen = {}
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: [Footprint(3, 1, 1, 1)])
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    monkeypatch.setattr(unique_reader, "identify", lambda grid, found, art, on_piece=None: seen.setdefault("identify", grid.shape) and [])

    class _Divider:
        def predict(self, grid):
            seen["predict"] = grid.shape
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            seen["cnn"] = grid.shape
            return []

        def scores(self, grid, footprints, also=()):
            return [-1.0] * len(footprints)

        def margin(self, f):
            return -1.0

    reader = object.__new__(UniqueReader)
    reader.divider, reader.art, reader.money, reader._parallel_embedder = _Divider(), _ScanArt(), None, None
    reader._pool = ThreadPoolExecutor(max_workers=1)
    grid_1440p = np.random.default_rng(0).integers(0, 255, (349, 840, 3), dtype=np.uint8)
    asked = []
    reader.scan(grid_1440p, lambda cells: asked.append(cells) or SnapshotResult([], 0, 0, 0.0, 0.0, 0.0))
    assert seen == {"predict": (262, 630, 3), "cnn": (262, 630, 3), "identify": (262, 630, 3)}
    assert asked == [[(1, 3)]]  # posição na grade 12x5, igual em qualquer resolução


def test_second_evidence_drops_a_unique_with_low_fused_score(monkeypatch):
    from truediv import unique_reader as ur
    weak = ur.STRONG_UNIQUE - 0.02  # NCC acima do limite de único, mas sem folga
    pieces = [Piece(Footprint(0, 0, 2, 2), ("Keep",), weak), Piece(Footprint(2, 0, 2, 2), ("Drop",), weak)]
    reader = _reader(monkeypatch, pieces)
    reader.art.fused = lambda grid, f: 0.2 if f.col == 0 else ur.FUSED_MIN - 0.1
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert weak >= UNIQUE_MIN and list(found) == ["unique:Keep"]


def test_strong_art_survives_a_mildly_contrary_second_evidence(monkeypatch):
    """NCC alto (Morior Invictus 0,75, Everlasting Gaze 0,91 nos prints reais) com a 2ª evidência pouco abaixo
    do limite: o único fica. Só a 2ª evidência fortemente contrária derruba a arte forte."""
    from truediv import unique_reader as ur
    strong = ur.STRONG_UNIQUE + 0.02
    pieces = [Piece(Footprint(0, 0, 2, 3), ("Morior Invictus",), strong), Piece(Footprint(2, 0, 1, 4), ("The Ordained",), strong)]
    reader = _reader(monkeypatch, pieces)
    reader.art.fused = lambda grid, f: ur.FUSED_MIN - 0.1 if f.col == 0 else ur.FUSED_FLOOR - 0.1
    found = reader.read(np.zeros((262, 630, 3), np.uint8))
    assert list(found) == ["unique:Morior Invictus"]


def test_money_only_items_get_the_stack_read_at_the_original_resolution(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit
    splinter = Art("Some Splinter", True, "Breach", tmp_path / "s.png")
    pieces = [Piece(Footprint(4, 2, 1, 1), (), -1.0), Piece(Footprint(5, 2, 1, 1), (), -1.0)]
    reader = _reader(monkeypatch, pieces, money=_Money([MoneyHit(splinter, 0.9, 0.2), MoneyHit(splinter, 0.9, 0.2)]))
    asked = []
    found = reader.read(np.zeros((262, 630, 3), np.uint8), read_quantity=lambda r, c: asked.append((r, c)) or 2)
    assert asked == [(2, 4), (2, 5)]  # (linha, coluna) de cada célula
    assert found == {"money:Some Splinter": Stack(4, 0.0)}  # 2 + 2


def test_gem_beating_a_coin_read_moves_the_cell_out_of_the_coins(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    tested = []
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: tested.extend(found) or [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            return [[] for _ in found]

    class _GemMoney(_Money):
        def gem_beats_many(self, regions, names):  # em lote, como o MoneyReader
            return [name == "Some Rune" for name in names]  # a "runa" da célula (0,0) é uma gema de suporte

    reader = object.__new__(UniqueReader)
    reader.divider, reader.art, reader._parallel_embedder = _Divider(), _ScanArt(), None
    reader.money = _GemMoney([])
    reader.money.read_many = lambda regions: [None] * len(regions)
    reader._money_cache = PixelLRU(64)
    reader._pool = ThreadPoolExecutor(max_workers=2)
    coins = [DetectedItem(0, 0, "some-rune", "Some Rune", 1, 1.0, 0.5, 0.5, 50.0),
             DetectedItem(0, 1, "divine", "Divine Orb", 2, 1.0, 1.0, 2.0, 200.0)]
    result, _ = reader.scan(np.zeros((262, 630, 3), np.uint8),
                            lambda cells: SnapshotResult(coins, 0, 0, 2.5, 250.0, 1.0))
    assert [(i.row, i.col, i.item_id) for i in result.items] == [(0, 0, None), (0, 1, "divine")]
    assert result.total_divine == 2.0 and result.unrecognized_cells == 1
    assert tested == [Footprint(0, 0, 1, 1)]  # a célula vetada passa pelos testes de 1x1


def test_outside_twin_confirmed_by_the_money_reader_replaces_the_coin_read(monkeypatch, tmp_path):
    """Omen of Corruption (fora do catálogo) lido pelo catálogo como Omen of Dextral Annulment: a célula
    sai das moedas e fica com a leitura do MoneyReader (money_twins), com a pilha lida na célula."""
    from concurrent.futures import ThreadPoolExecutor

    from truediv import segmenter
    from truediv.contracts import DetectedItem, SnapshotResult
    from truediv.money_reader import Art, MoneyHit

    pieces = [Footprint(0, 0, 1, 1), Footprint(1, 0, 1, 1)]
    monkeypatch.setattr(unique_reader, "solve", lambda busy, logits, bonus=None: list(pieces))
    monkeypatch.setattr(unique_reader, "merge_candidates", lambda logits, found: [])
    monkeypatch.setattr(unique_reader, "neighbor_hypotheses", lambda *args, **kwargs: None)
    monkeypatch.setattr(unique_reader, "identify",
                        lambda grid, found, art, on_piece=None: [Piece(f, (), -1.0) for f in found])

    class _Divider:
        def predict(self, grid):
            return None, {e: 0.0 for e in segmenter.EDGES}

    class _ScanArt:
        def shortlists(self, grid, found, embedder=None):
            return [[] for _ in found]

    corruption = Art("Omen of Corruption", True, "Ritual", tmp_path / "c.png", "exchange:omen-of-corruption")

    class _Twins:
        def confirm_many(self, grid, items, cache=None):
            return {(i.row, i.col): MoneyHit(corruption, 0.90, 0.64) for i in items if i.name == "Omen of Dextral Annulment"}

    class _NoGem(_Money):
        def gem_beats_many(self, regions, names):
            return [False] * len(names)

    reader = object.__new__(UniqueReader)
    reader.divider, reader.art, reader._parallel_embedder = _Divider(), _ScanArt(), None
    reader.money, reader.twins = _NoGem([]), _Twins()
    reader.money.read_many = lambda regions: [None] * len(regions)
    reader._money_cache = PixelLRU(64)
    reader._money_arts, reader.money_prices = {}, unique_reader.MoneyPrices({})
    reader.currency_value = lambda key: None
    reader._pool = ThreadPoolExecutor(max_workers=2)
    coins = [DetectedItem(0, 0, "omen-of-dextral-annulment", "Omen of Dextral Annulment", 10, 1.0, 0.5, 5.0, 500.0),
             DetectedItem(0, 1, "divine", "Divine Orb", 2, 1.0, 1.0, 2.0, 200.0)]
    result, extras = reader.scan(np.zeros((262, 630, 3), np.uint8),
                                 lambda cells: SnapshotResult(coins, 0, 0, 7.0, 700.0, 1.0),
                                 read_quantity=lambda r, c: 10)
    assert [(i.row, i.col, i.item_id) for i in result.items] == [(0, 0, None), (0, 1, "divine")]
    assert result.total_divine == 2.0  # o valor do gêmeo do catálogo saiu
    assert list(extras) == ["exchange:omen-of-corruption"] and extras["exchange:omen-of-corruption"].quantity == 10
    assert reader.last_recognized_cells == frozenset({(0, 0)})


def test_read_records_all_cells_covered_by_uniques_and_money_hits(monkeypatch, tmp_path):
    from truediv.money_reader import Art, MoneyHit

    waystone = Art("Waystone (Tier 14)", True, "Waystone", tmp_path / "w.png")
    pieces = [
        Piece(Footprint(0, 0, 2, 2), ("Headhunter",), UNIQUE_MIN + 0.1),  # 4 células
        Piece(Footprint(2, 0, 1, 1), (), -1.0),  # monetário extra (waystone)
        Piece(Footprint(3, 0, 1, 1), (), -1.0),  # desconhecido de verdade
    ]
    money = _Money([MoneyHit(waystone, 0.9, 0.2), MoneyHit(waystone, 0.3, 0.7)])
    reader = _reader(monkeypatch, pieces, money=money)
    reader.read(np.zeros((262, 630, 3), np.uint8))
    assert reader.last_recognized_cells == frozenset({(0, 0), (0, 1), (1, 0), (1, 1), (0, 2)})


def test_warm_up_prepares_the_template_of_every_unique_art():
    class _Matcher:
        def __init__(self):
            self.prepared = []

        def _template(self, k):
            self.prepared.append(k)

    class _WarmArt:
        head = type("H", (), {"kinds": np.array(["unique", "base", "unique", "monetary"])})()
        matcher = _Matcher()

    reader = object.__new__(UniqueReader)
    reader.art = _WarmArt()
    reader._warm_templates()
    assert reader.art.matcher.prepared == [0, 2]  # só as artes de único, cada uma uma vez


def test_tooltip_leftover_cell_is_not_read_as_an_item():
    """Na amostra de medição: a arte separou o Grip of Winter da faixa do tooltip e a célula que sobrou (painel preto com o ícone de
    ouro do preço) era lida como Idol of Maxarius. Coberta por texto e sem fundo de célula ocupada: não é item."""
    from types import SimpleNamespace

    import numpy as np

    from truediv.unique_reader import UniqueReader

    grid = np.zeros((262, 630, 3), np.uint8)  # painel do tooltip: preto
    grid[52:105, 0:52] = (60, 20, 8)  # célula (1,0) com o fundo azul-marinho de célula ocupada
    covered = SimpleNamespace(art=SimpleNamespace(occluded=lambda g, f: 0.2))
    clear = SimpleNamespace(art=SimpleNamespace(occluded=lambda g, f: 0.0))
    assert UniqueReader._overlay_leftover(covered, grid, (0, 3)) is True  # texto por cima e sem fundo: sobra
    assert UniqueReader._overlay_leftover(covered, grid, (1, 0)) is False  # o fundo de célula ocupada aparece
    assert UniqueReader._overlay_leftover(clear, grid, (0, 3)) is False  # sem texto por cima: segue como antes


def test_unique_without_a_trustworthy_name_enters_unnamed_and_without_value(monkeypatch):
    """Decisão do usuário (2026-11-27): o único que o leitor não sabe nomear aparece como "único não
    identificado", sem valor, com o contorno e as sugestões (contracts.UnidentifiedUnique); o jogador define."""
    from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, UNIDENTIFIED_UNIQUE_NAME, UnidentifiedUnique

    sure = UNIQUE_MIN + 0.1
    pieces = [
        Piece(Footprint(0, 0, 2, 1), ("Headhunter",), sure),
        Piece(Footprint(8, 4, 1, 1), ("Clear Skies",), 0.76, rival=0.74, suggestions=("Clear Skies", "Headhunter")),
    ]
    reader = _reader(monkeypatch, pieces, [])
    found = reader.read(np.zeros((262, 630, 3), np.uint8), frozenset())
    assert found == {"unique:Headhunter": Stack(1, 9.9), UNIDENTIFIED_UNIQUE_KEY: Stack(1, 0.0)}
    assert reader.last_unidentified == (UnidentifiedUnique(4, 8, 1, 1, ("Clear Skies", "Headhunter"), 0.76),)
    assert reader.last_unidentified[0].value_divine is None and reader.last_unidentified[0].kind == UNIDENTIFIED_UNIQUE_KEY
    assert (Footprint(8, 4, 1, 1), UNIDENTIFIED_UNIQUE_KEY, 1) in reader.last_value_items  # contorno na tela da volta
    assert reader.describe(UNIDENTIFIED_UNIQUE_KEY) == (UNIDENTIFIED_UNIQUE_NAME, "Uniques", None)
