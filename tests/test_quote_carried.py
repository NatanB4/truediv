"""O valor que o leitor traz não decide sozinho (frente 2 de 30/11): vencido, carregado da leitura anterior ou
comunitário velho, quem diz quanto vale agora é o livro de procedência. Fixtures em test_quote_expiry.py."""

import copy
from datetime import timedelta
import json
import sqlite3
from types import SimpleNamespace

import pytest
import test_covered_read as covered_engine
from test_covered_read import eng  # noqa: F401
from test_quote_expiry import T0, books, fake_clock, feed, iso, row, write
from truediv import quote_age
from truediv.community import CommunityDesk, CommunityQuote, Pricing
from truediv.covered_read import inventory_of
from truediv.feed_catalog import FeedCatalog, ItemQuote
from truediv.footprint import UNIQUE_MIN, Piece, UniquePrices
from truediv.quote_ranges import QuoteRanges
from truediv.quotes import Stack, dump_pairs, dump_quotes
from truediv.return_view import Piece as Spot
from truediv.segmenter import Footprint
from truediv.store import RunStore

NAMES = {"unique:a": "Ring", "unique:b": "Ring", "tablet:x": "Breach Tablet"}


@pytest.fixture
def clock(monkeypatch):
    return fake_clock(monkeypatch)


def test_expired_unique_is_out_of_the_sum_even_if_the_reader_still_brings_a_value(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    payload = feed([("unique:a", 2.0, T0), ("unique:b", 9.0, T0), ("tablet:x", 0.5, T0)])
    book, pricing = books(catalog, payload, lambda: NAMES)
    assert pricing.reprice({"unique:Ring": Stack(1, 2.0)})["unique:Ring"].value == 2.0
    clock.forward(days=8)
    gone = pricing.reprice({"unique:Ring": Stack(1, 2.0), "tablet:Breach Tablet": Stack(2, 0.5)})
    assert all(stack.unpriced == stack.quantity for stack in gone.values())
    assert book.current("unique:Ring") is None and book.official("tablet:Breach Tablet", 0.5) == 0.0
    state = catalog.validity()
    assert state["state"] == "expired" and state["expired"] == 3  # único e tábua também contam no estado


def test_community_mode_does_not_compound_on_a_piece_carried_from_the_last_reading(tmp_path, clock):
    """A leitura com o mouse por cima (covered_read) reaproveita o valor JÁ usado da peça escondida. Ele entrava
    como se fosse o da poe.ninja, e o comunitário subia 1,5× a cada leitura: 2 → 3 → 4,5 → 6,75..."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.1)]))
    payload = feed([("exchange:chaos", 0.1, T0), ("unique:a", 2.0, T0)])
    _, pricing = books(catalog, payload, lambda: NAMES)
    pricing.mode = "community"
    pricing.set_quotes({"exchange:chaos": CommunityQuote(50.0, 40, None, None, 0.1, False, False, 40),
                        "unique:a": CommunityQuote(50.0, 40, None, None, 2.0, False, False, 40)}, clock.at)
    bag = {"chaos": Stack(10, 0.1), "unique:Ring": Stack(1, 2.0)}
    for _ in range(6):
        bag = pricing.reprice({key: Stack(stack.quantity, stack.value_divine_unit) for key, stack in bag.items()})
        assert bag["chaos"].value_divine_unit == pytest.approx(0.15) and bag["chaos"].lots[0].ninja == 0.1
        assert bag["unique:Ring"].value_divine_unit == pytest.approx(3.0) and bag["unique:Ring"].lots[0].ninja == 2.0
    clock.forward(days=8)  # e a peça carregada não traz de volta um preço vencido
    bag = pricing.reprice({key: Stack(stack.quantity, stack.value_divine_unit) for key, stack in bag.items()})
    assert all(stack.unpriced == stack.quantity for stack in bag.values())


def test_outdated_community_price_stops_deciding(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.1, T0 + timedelta(days=10))], at=T0 + timedelta(days=10)))
    _, pricing = books(catalog)
    pricing.mode = "community"
    only = CommunityQuote(3.0, 12, None, None, None, False, True, 12)
    pricing.set_quotes({"exchange:chaos": CommunityQuote(0.12, 9, None, None, 0.1, False, False, 9),
                        "unique:a": only}, T0)
    pricing.names = lambda: NAMES
    clock.forward(days=14)  # a validade do voto no servidor
    assert pricing.choose("chaos", 0.1) == (0.12, "community") and pricing.choose("unique:Ring", 0.0)[0] == 3.0
    clock.forward(seconds=1)
    assert pricing.expired and pricing.choose("chaos", 0.1) == (0.1, "ninja")
    bag = pricing.reprice({"chaos": Stack(2, 0.1), "unique:Ring": Stack(1, 0.0)})
    assert bag["chaos"].lots[0].source == "catalog" and bag["unique:Ring"].unpriced == 1
    assert pricing.describe("unique:Ring", 3.0)["community_divine"] is None
    pricing.set_quotes({"unique:a": only}, clock.at + timedelta(days=3))  # data no futuro: também não vale
    assert pricing.choose("unique:Ring", 0.0) == (0.0, "ninja")


def test_divine_read_outside_the_app_catalog_is_still_the_unit(tmp_path, clock):
    """Catálogo parcial sem a Divine: o leitor monetário a lê pelo catálogo oficial, com a chave do feed."""
    catalog = FeedCatalog(write(tmp_path, [row("chaos", 0.1)]))
    book, pricing = books(catalog, feed([("exchange:divine", 1.0, T0)]))
    for days in (0, 8, 400):
        clock.at = T0 + timedelta(days=days)
        stack = pricing.reprice({"exchange:divine": Stack(3, 0.0)})["exchange:divine"]
        assert (stack.value, stack.unpriced, book.current("exchange:divine")) == (3.0, 0, 1.0)


def test_value_above_every_current_quote_of_the_item_is_not_trusted(tmp_path, clock):
    """O valor que o leitor dá nunca passa da menor cotação do item; acima dela, ele é de outra hora."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    book, _ = books(catalog, feed([("unique:a", 2.0, T0 - timedelta(days=6)), ("unique:b", 9.0, T0)]), lambda: NAMES)
    assert book.origin("unique:Ring", 8.0) == ItemQuote(2.0, "ninja", iso(T0 - timedelta(days=6)))
    assert book.origin("unique:Ring", 2.0).value == 2.0 and book.origin("unique:Ring", 1.5).value == 1.5
    clock.forward(days=3)  # a de 2 venceu: a menor que vale é a de 9
    assert book.origin("unique:Ring", 8.0) == ItemQuote(8.0, "ninja", iso(T0)) and book.current("unique:Ring") == 9.0


def test_rows_kept_by_key_follow_the_snapshot_and_the_names(tmp_path, clock):
    """As cotações achadas por chave ficam guardadas, mas nunca as de um snapshot ou de um catálogo anterior."""
    names = {"unique:a": "Ring"}
    book, _ = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), None, lambda: names)
    book.set_feed(feed([("unique:a", 2.0, T0), ("unique:b", 1.0, T0)]))
    assert book.current("unique:Ring") == 2.0 and book.current("unique:Crown") is None
    book.set_feed(feed([("unique:a", 5.0, T0), ("unique:b", 1.0, T0)]))  # snapshot novo
    assert book.current("unique:Ring") == 5.0
    names = {"unique:a": "Crown", "unique:b": "Ring"}  # único renomeado na fonte: o catálogo novo chega depois
    assert book.current("unique:Ring") == 1.0 and book.current("unique:Crown") == 5.0
    book.set_feed({"league": "Forbidden Rites", "quotes": {}})  # troca de liga: nada fica
    assert book.current("unique:Ring") is None and book.current("unique:Crown") is None


def test_stamp_gets_the_official_value_and_not_the_one_the_reader_brought(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.1)]))
    _, pricing = books(catalog)
    seen = []
    pricing.stamp = lambda key, quantity, ninja, value, source: seen.append((key, ninja, value, source)) or Stack(quantity, value)
    pricing.reprice({"chaos": Stack(2, 99.0)})
    assert seen == [("chaos", 0.1, 0.1, "ninja")] and pricing._ninja == {"chaos": 0.1}


def test_community_value_of_the_last_reading_never_comes_back_as_the_official_one(tmp_path, clock):
    """Sob o tooltip, a peça traz o valor usado. Sem cotação própria (o preço é o de um nome empatado, ou só o
    comunitário o tem), ele virava a cotação oficial e sobrevivia ao comunitário que venceu."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    _, pricing = books(catalog, feed([("unique:other", 5.0, T0)]), lambda: {"unique:other": "Other", "unique:tied": "Tied",
                                                                           "unique:only": "Only"})
    pricing.mode = "community"
    pricing.set_quotes({"unique:tied": CommunityQuote(50.0, 40, None, None, None, False, False, 40),
                        "unique:only": CommunityQuote(12.0, 40, None, None, None, False, True, 40)}, T0)
    bag = {"unique:Tied": Stack(1, 5.0), "unique:Only": Stack(1, 0.0)}
    first = pricing.reprice(bag)
    for _ in range(4):
        bag = pricing.reprice({key: Stack(1, stack.value_divine_unit) for key, stack in bag.items()})
        assert bag["unique:Tied"].value_divine_unit == pytest.approx(7.5) and bag["unique:Tied"].lots[0].ninja == 5.0
        assert bag["unique:Only"] == first["unique:Only"] and bag["unique:Only"].lots[0].source == "community_only"
    clock.forward(days=15)  # o comunitário venceu: o que só ele cotava fica sem cotação
    gone = pricing.reprice({key: Stack(1, stack.value_divine_unit) for key, stack in bag.items()})
    assert gone["unique:Only"].unpriced == 1 and gone["unique:Only"].lots[0].source == "none"
    pricing.forget()  # troca de liga: nem o oficial da outra economia fica (o valor usado: teste abaixo)
    assert pricing._ninja == {}



def test_value_used_in_one_league_never_becomes_the_official_one_of_the_next(tmp_path):
    """A peça sob o tooltip traz o comunitário da liga anterior: na troca, o oficial dela (0,10) não pode voltar."""
    desk = CommunityDesk(RunStore(tmp_path / "t.db"), None, lambda: "Runes of Aldur")
    desk.pricing.mode = "community"
    desk.pricing.set_quotes({"exchange:chaos": CommunityQuote(50.0, 40, None, None, 0.1, False, False, 40)})
    used = desk.pricing.reprice({"chaos": Stack(1, 0.1)})["chaos"].value_divine_unit
    assert used == pytest.approx(0.15)
    desk.reload()
    assert desk.pricing.reprice({"chaos": Stack(1, used)})["chaos"].value_divine_unit == used


def test_community_price_uses_the_same_clock_of_the_quotes(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    _, pricing = books(catalog, feed([("exchange:divine", 1.0, T0)], at=T0))
    pricing.set_quotes({}, T0 - timedelta(days=14))
    assert not pricing.expired
    clock.at = T0 - timedelta(hours=20)  # PC 20 h atrás: a idade se mede pela hora do snapshot, e não pela dele
    pricing.set_quotes({}, T0 - timedelta(days=14, hours=10))
    assert pricing.expired
    clock.at = T0 - timedelta(days=3)  # atrás demais: o relógio não mede a idade de nada
    pricing.set_quotes({}, T0 - timedelta(days=3))
    assert pricing.expired


def test_last_known_price_of_a_tied_name_is_the_cheapest_one(clock):
    from truediv.footprint import UNIQUE_MIN, Piece, UniquePrices
    from truediv.segmenter import Footprint

    old = T0 - timedelta(days=8)
    prices = UniquePrices(feed([("unique:a", 3.0, T0), ("unique:b", 5.0, old), ("unique:c", 1.0, old)]),
                          {"unique:a": "Ring", "unique:b": "Amulet", "unique:c": "Amulet"})
    assert prices.value(Piece(Footprint(0, 0, 1, 1), ("Ring", "Amulet"), UNIQUE_MIN + 0.3)) is None


# ---- Peça carregada é a que traz a marca da leitura anterior, não a que tem o mesmo valor
def carried(bag):
    """O que a leitura com o tooltip por cima monta com tudo escondido: as peças e o valor da última leitura."""
    return inventory_of([Spot(frozenset({(0, n)}), key, stack.quantity) for n, (key, stack) in enumerate(bag.items())], {}, bag)


def test_carried_price_without_a_matching_quote_keeps_its_value_without_a_range(tmp_path, clock):
    key = "unique:Ring"
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    book, pricing = books(catalog, feed([("unique:a", 1.0, T0)]), lambda: NAMES)
    previous = pricing.reprice({key: Stack(1, 1.0)})

    clock.forward(hours=1)
    newer = feed([("unique:a", 2.0, clock.at)], at=clock.at)
    newer["quotes"]["0"].update(low_divine=1.0, high_divine=3.0, range_source="ninja_confidence")
    ranges = QuoteRanges()
    ranges.set_feed(newer)
    book.ranges = ranges.describe
    catalog.apply(newer)
    book.set_feed(newer)

    [fresh] = pricing.reprice({key: Stack(1, 2.0)})[key].lots
    assert (fresh.unit, fresh.low, fresh.high, fresh.range_source) == (2.0, 1.0, 3.0, "ninja_confidence")
    [covered] = pricing.reprice(carried(previous))[key].lots
    assert (covered.unit, covered.low, covered.high, covered.range_source) == (1.0, None, None, None)


def community(value, ninja):
    return CommunityQuote(value, 9, None, None, ninja, False, False, 9)


@pytest.mark.parametrize("mode", ["community", "ninja"])
def test_fresh_official_equal_to_the_community_used_before_is_not_a_carried_piece(tmp_path, clock, mode):
    """Oficial 8 e comunitário 20 dão 12; o snapshot novo traz a oficial 12 e o leitor lê 12: era tomado pela peça
    carregada, saía 12 com a oficial 8 e ficava preso até o preço mudar."""
    names = {"unique:a": "Ring", "unique:b": "Belt"}
    book, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])),
                          feed([("unique:a", 8.0, T0), ("unique:b", 4.0, T0)]), lambda: names)
    pricing.mode = "community"
    pricing.set_quotes({"unique:a": community(20.0, 8.0), "unique:b": community(5.0, 4.0)}, T0)
    first = pricing.reprice({"unique:Ring": Stack(1, 8.0), "unique:Belt": Stack(2, 4.0)})
    assert (first["unique:Ring"].value_divine_unit, first["unique:Belt"].value_divine_unit) == (12.0, 5.0)
    newer = feed([("unique:a", 12.0, T0), ("unique:b", 5.0, T0)])
    book.catalog.apply(newer)
    book.set_feed(newer)
    pricing.mode = mode
    used = {"community": (18.0, 5.0), "ninja": (12.0, 5.0)}[mode]
    for _ in range(3):  # leituras frescas: o leitor dá a oficial de agora
        bag = pricing.reprice({"unique:Ring": Stack(1, 12.0), "unique:Belt": Stack(2, 5.0)})
        assert (bag["unique:Ring"].value_divine_unit, bag["unique:Belt"].value_divine_unit) == used
        assert (bag["unique:Ring"].lots[0].mid, bag["unique:Belt"].lots[0].mid) == (12.0, 5.0)
    for _ in range(3):  # e a carregada dela não sobe de novo nem perde a oficial
        bag = pricing.reprice(carried(bag))
        assert (bag["unique:Ring"].value_divine_unit, bag["unique:Belt"].value_divine_unit) == used
        assert (bag["unique:Ring"].lots[0].mid, bag["unique:Belt"].lots[0].mid) == (12.0, 5.0)
    # A carregada da primeira leitura tem o mesmo valor (12) e continua a ser da oficial dela (8).
    pricing.mode = "community"
    old = pricing.reprice(carried(first))
    assert (old["unique:Ring"].value_divine_unit, old["unique:Ring"].lots[0].ninja) == (12.0, 8.0)


def test_value_of_another_candidate_equal_to_an_expired_row_of_the_name_is_kept(tmp_path, clock):
    """A arte é de Ring ou de Crown e o leitor usa a menor, a da Crown (2,0). O Ring tem uma linha vencida de 2,0 e a
    que vale é 9,0: o livro achava que o valor era o da vencida e cobrava 9,0."""
    names = {"unique:a": "Ring", "unique:b": "Ring", "unique:c": "Crown"}
    payload = feed([("unique:a", 2.0, T0 - timedelta(days=8)), ("unique:b", 9.0, T0), ("unique:c", 2.0, T0)])
    book, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    piece = Piece(Footprint(0, 0, 1, 1), ("Ring", "Crown"), UNIQUE_MIN + 0.3)
    read = UniquePrices(payload, names, moment=book.catalog.moment).value(piece)
    assert read == 2.0 and book.origin("unique:Ring", read).value == 2.0
    bag = pricing.reprice({"unique:Ring": Stack(1, read)})
    for _ in range(3):  # a peça dela, carregada, também não é de uma linha que venceu
        assert bag["unique:Ring"].value == 2.0
        bag = pricing.reprice(carried(bag))


def test_carried_value_of_another_candidate_survives_the_expiry_of_the_nearest_row(tmp_path, clock):
    """A data gravada é a da linha mais próxima do nome (9,0); ela vencer não faz do valor (2,0) uma cotação vencida,
    nem quando ele coincide com outra linha do nome, que já estava vencida na leitura."""
    names = {"unique:a": "Ring", "unique:b": "Ring", "unique:c": "Ring"}
    payload = feed([("unique:a", 9.0, T0 - timedelta(days=6)), ("unique:b", 11.0, T0), ("unique:c", 2.0, T0 - timedelta(days=8))])
    _, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    bag = pricing.reprice({"unique:Ring": Stack(1, 2.0)})
    clock.forward(days=2)
    assert pricing.reprice(carried(bag))["unique:Ring"].value == 2.0


def test_carried_piece_follows_its_row_when_the_snapshot_renews_the_date(tmp_path, clock):
    """Lida com a linha de um snapshot, o preço se repete no seguinte com outra data, e é essa que vence: sai do mesmo
    jeito. Com o preço mudado, a peça guarda o antigo (não passa da de agora), até uma linha dele vencer."""
    names = {"unique:a": "Ring", "unique:b": "Ring"}
    book, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])),
                          feed([("unique:a", 2.0, T0), ("unique:b", 4.0, T0)]), lambda: names)
    bag = pricing.reprice({"unique:Ring": Stack(1, 2.0)})

    def swap(*rows):
        payload = feed(list(rows), at=clock.at)
        book.catalog.apply(payload)
        book.set_feed(payload)

    clock.forward(days=1)
    swap(("unique:a", 2.0, clock.at), ("unique:b", 4.0, clock.at + timedelta(hours=12)))
    clock.forward(days=7, hours=6)
    assert pricing.reprice(carried(bag))["unique:Ring"].value == 4.0
    swap(("unique:a", 3.0, clock.at), ("unique:b", 4.0, clock.at))  # preço novo: fica o antigo, como sempre
    kept = pricing.reprice(carried(bag))
    assert kept["unique:Ring"].value == 2.0
    swap(("unique:a", 2.0, clock.at - timedelta(days=8)), ("unique:b", 4.0, clock.at))
    assert pricing.reprice(carried(kept))["unique:Ring"].value == 4.0


@pytest.mark.parametrize("mode", ["ninja", "community"])
def test_carried_piece_never_brings_back_the_price_of_the_row_that_expired(tmp_path, clock, mode):
    """As duas peças vieram da linha que venceu: vale a menor das que sobraram, e o comunitário parte dela."""
    names = {"unique:a": "Ring", "unique:b": "Ring", "tablet:x": "Breach", "tablet:y": "Breach"}
    old = T0 - timedelta(days=6)
    payload = feed([("unique:a", 2.0, old), ("unique:b", 4.0, T0), ("tablet:x", 0.5, old), ("tablet:y", 0.75, T0)])
    _, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    pricing.mode = mode
    pricing.set_quotes({"unique:a": community(50.0, 2.0)}, T0)
    bag = pricing.reprice({"unique:Ring": Stack(1, 2.0), "tablet:x": Stack(3, 0.5)})
    for _ in range(2):
        bag = pricing.reprice(carried(bag))
        assert bag["unique:Ring"].lots[0].mid == 2.0 and bag["tablet:x"].value == 1.5
    clock.forward(days=2)
    for _ in range(2):
        bag = pricing.reprice(carried(bag))
        assert bag["unique:Ring"].value == (6.0 if mode == "community" else 4.0)
        assert bag["unique:Ring"].lots[0].mid == 4.0 and bag["tablet:x"].value == 2.25


def test_marked_value_is_an_ordinary_number_everywhere_else(tmp_path, clock):
    _, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), feed([("unique:a", 0.1, T0)]), lambda: NAMES)
    bag = pricing.reprice({"unique:Ring": Stack(3, 0.1), "unique:Lost": Stack(1, 0.7)})
    unit, lots = bag["unique:Ring"].value_divine_unit, [lot for stack in bag.values() for lot in stack.lots]
    assert unit == 0.1 and repr(unit) == "0.1" and json.dumps([unit]) == "[0.1]" and hash(unit) == hash(0.1)
    assert sqlite3.connect(":memory:").execute("SELECT ?, typeof(?)", (unit, unit)).fetchone() == (0.1, "real")
    assert type(unit * 1) is float and copy.deepcopy(bag) == bag
    assert {type(lot.unit) for lot in lots} == {float}  # a marca não vai para a procedência gravada
    assert json.loads(dump_pairs(bag))["unique:Ring"] == [3, 0.1] and '"u": 0.1' in dump_quotes(bag)


def test_the_mark_survives_the_tracker_and_the_covered_read_of_the_engine(eng, monkeypatch):  # noqa: F811
    """O caminho do motor (`_covered_read`, com o tracker guardando a última leitura): sem a marca, o comunitário de um
    item sem linha no livro subiria 1,5x a cada leitura com o mouse em cima, e o total do mapa junto."""
    pricing = Pricing("community")
    pricing.set_quotes({"exchange:chaos": community(50.0, 1.0)}, T0)
    monkeypatch.setattr(quote_age, "now", lambda: T0)
    eng.community = SimpleNamespace(pricing=pricing)
    covered_engine.back_with_base(eng, monkeypatch)
    assert eng.tracker.last_inventory["chaos"].value_divine_unit == 1.5
    covered_engine.show(eng, covered_engine.BASE, 0.3)
    covered_engine.show(eng, covered_engine.MOVED, 0.1)
    reads = eng.reads
    covered_engine.show(eng, covered_engine.TIP, 1.0)  # o tooltip cobre o chaos: a peça vem da última leitura
    bag = eng.tracker.last_inventory
    assert eng.reads > reads and eng.tracker.last_inventory_fresh and set(bag) == {"chaos", "vaal", "divine"}
    assert (bag["chaos"], bag["vaal"], bag["divine"]) == (Stack(10, 1.5), Stack(3, 1.0), Stack(1, 1.0))
