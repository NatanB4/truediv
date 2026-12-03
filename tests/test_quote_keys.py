"""O livro de procedência e o leitor olham para a mesma cotação, com as chaves REAIS: as dos catálogos da semente.
A chave de uma tábua ou waystone do catálogo extra é o próprio id do feed ("tablet:Abyss Tablet Abyss Tablet
Magic"), que não é o nome dela, e o livro a procurava como se fosse."""

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_quote_expiry import T0, books, fake_clock, feed, iso, row, write
from truediv.extra_arts import ExtraArtCatalog
from truediv.feed_catalog import FeedCatalog, ItemQuote
from truediv.footprint import UNIQUE_MIN, Piece, UniquePrices
from truediv.money_reader import Art, MoneyPrices
from truediv.payloads import Payloads
from truediv.quotes import Stack
from truediv.segmenter import Footprint
from truediv.unique_catalog import UniqueCatalog
from truediv.unique_money import PREFIX, money_key
from truediv.unique_reader import UniqueReader

SEED = Path(__file__).resolve().parents[1] / "seed" / "data" / "cache"
URL = "https://feed.example.com"


@pytest.fixture
def clock(monkeypatch):
    return fake_clock(monkeypatch)


@pytest.fixture(scope="module")
def real():
    """(id do feed → nome, artes monetárias extras, nomes dos únicos) dos catálogos da semente."""
    extras, uniques = ExtraArtCatalog(URL, SEED), UniqueCatalog(URL, SEED)
    names = {item.id: item.name for catalog in (uniques, extras) for item in catalog.items.values()}
    arts = {money_key(art): art for art in extras.arts() if art.money}
    assert len(names) > 400 and len(arts) > 20  # a semente está inteira
    return names, arts, sorted({item.name for item in uniques.items.values()}), {i.id: i.name for i in extras.items.values()}


def priced(names, at=T0, **changed):
    """Uma cotação diferente para cada id real; `changed`: id → data própria."""
    return feed([(item_id, 1 + n / 100, changed.get(item_id, at)) for n, item_id in enumerate(sorted(names))], at=T0)


def test_every_real_key_has_the_same_price_in_the_reader_and_in_the_book(tmp_path, clock, real):
    names, arts, uniques, extras = real
    payload = priced(names)
    book, pricing = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    money, unique = MoneyPrices(payload, extras), UniquePrices(payload, {i: n for i, n in names.items() if i not in extras})
    read = {key: money.value(art) for key, art in arts.items()}
    read |= {PREFIX + name: unique.by_name.get(name, 0.0) for name in uniques}
    assert sum(value > 0 for value in read.values()) > 400
    for key, value in read.items():
        assert (book.current(key) or 0.0) == value, key
        origin = book.origin(key, value)
        assert (origin.value or 0.0) == value and (value == 0 or origin.quoted_at == iso(T0)), key  # sempre com a data
    payloads = Payloads(book.catalog)
    payloads.quote = pricing.describe
    bag = pricing.reprice({key: Stack(2, value) for key, value in read.items()})
    rows = {item["id"]: item for item in payloads.items(bag)}
    assert all(rows[key]["ninja_divine"] == (value or None) for key, value in read.items())

    clock.forward(days=8)  # e nenhuma chave real escapa da validade, nem com o valor que o leitor ainda traz
    gone = pricing.reprice({key: Stack(2, value) for key, value in read.items()})
    assert all(stack.unpriced == 2 and stack.value == 0 for stack in gone.values())
    assert all(book.current(key) is None for key in read)
    assert all(money.value(art) == 0.0 for art in arts.values()) and unique.by_name == {}


def test_tablet_rarities_share_the_cheapest_valid_quote(tmp_path, clock, real):
    """O leitor não vê a raridade: usa a menor cotação do tipo, e a chave é a de uma raridade qualquer."""
    names, arts, _, extras = real
    groups = {}
    for item_id, name in extras.items():
        groups.setdefault(name, []).append(item_id)
    name, ids = next((name, ids) for name, ids in sorted(groups.items()) if len(ids) > 1 and ids[0].startswith("tablet:"))
    key = next(key for key in arts if names[key] == name)
    dates = {item_id: T0 - timedelta(days=6) if item_id == min(ids) else T0 for item_id in ids}
    payload = priced(names, **{})
    for entry in payload["quotes"].values():
        if entry["item_id"] in dates:
            entry["fetched_at"] = iso(dates[entry["item_id"]])
    book, _ = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    money = MoneyPrices(payload, extras)
    values = {entry["item_id"]: entry["value_divine"] for entry in payload["quotes"].values()}
    assert book.current(key) == money.value(arts[key]) == min(values[i] for i in ids)
    carried = book.official(key, values[min(ids)])
    clock.forward(days=2)  # a mais barata venceu: vale a menor das que sobraram, para o leitor e para o livro
    left = min(values[i] for i in ids if dates[i] == T0)
    assert book.current(key) == money.value(arts[key]) == left
    assert book.origin(key, left) == ItemQuote(left, "ninja", iso(T0))
    assert book.official(key, carried) == left  # o valor da vencida, trazido pela peça sob o tooltip, não


def test_price_of_an_expired_quote_never_enters_with_the_date_of_another(tmp_path, clock):
    """Peça carregada com o valor da cotação que venceu: ele ficava, com a data da que vale."""
    names = {"unique:a": "Ring", "unique:b": "Ring"}
    payload = feed([("unique:a", 300.0, T0 - timedelta(days=6)), ("unique:b", 350.0, T0)])
    book, _ = books(FeedCatalog(write(tmp_path, [row("divine", 1.0)])), payload, lambda: names)
    assert book.origin("unique:Ring", 300.0) == ItemQuote(300.0, "ninja", iso(T0 - timedelta(days=6)))
    carried = book.official("unique:Ring", 300.0)
    clock.forward(days=2)
    assert book.origin("unique:Ring", carried) == ItemQuote(350.0, "ninja", iso(T0))
    assert book.origin("unique:Ring", 120.0) == ItemQuote(120.0, "ninja", iso(T0))  # outro nome, mais barato: fica
    # Duas cotações do mesmo valor, uma vencida e outra não: o valor é o da que vale.
    twin = feed([("unique:a", 300.0, clock.at - timedelta(days=8)), ("unique:b", 300.0, clock.at)], at=clock.at)
    book.catalog.apply(twin)
    book.set_feed(twin)
    assert book.origin("unique:Ring", 300.0) == ItemQuote(300.0, "ninja", iso(clock.at))


def test_unique_with_tied_names_takes_the_cheapest_even_when_the_expired_one_costs_the_same(clock):
    payload = feed([("unique:a", 2.0, T0), ("unique:b", 2.0, T0 - timedelta(days=6)), ("unique:c", 3.0, T0)])
    prices = UniquePrices(payload, {"unique:a": "Ring", "unique:b": "Amulet", "unique:c": "Belt"})
    piece = lambda *names: Piece(Footprint(0, 0, 1, 1), names, UNIQUE_MIN + 0.3)  # noqa: E731
    clock.forward(days=2)
    assert prices.value(piece("Ring", "Amulet")) == 2.0  # a vencida não era mais barata: o preço é firme
    assert prices.value(piece("Belt", "Amulet")) is None  # era: o do mais caro não vale por ela
    assert prices.value(piece("Amulet")) is None


def test_corrupted_rows_never_price_an_extra_item(clock):
    payload = feed([("tablet:x", 0.5, T0), ("tablet:y", 0.1, T0)])
    for entry in payload["quotes"].values():
        entry["corrupted"] = entry["item_id"] == "tablet:y"
    money = MoneyPrices(payload, {"tablet:x": "Breach", "tablet:y": "Breach"})
    art = Art("Breach", True, "Tablet", None, "tablet:y")
    assert money.value(art) == money.tie(art) == 0.5
    # Cotado a 0 no feed é preço: não cai para o id da rota de troca.
    free = MoneyPrices(feed([("monetary:vaal-siphoner", 0.0, T0), ("exchange:vaal-siphoner", 7.0, T0)]))
    siphoner = Art("Vaal Siphoner", True, "Currency", None, "monetary:vaal-siphoner")
    assert free.value(siphoner) == free.tie(siphoner) == 0.0


def test_tie_break_among_rarities_uses_the_cheapest_one(clock):
    payload = feed([("tablet:x", 0.5, T0), ("tablet:y", 0.3, T0), ("tablet:z", 0.1, T0 - timedelta(days=8))])
    money = MoneyPrices(payload, dict.fromkeys(("tablet:x", "tablet:y", "tablet:z"), "Breach"))
    art = Art("Breach", True, "Tablet", None, "tablet:x")
    assert money.tie(art) == money.value(art) == 0.3  # a mais barata das que valiam na troca


@pytest.mark.parametrize("ahead", [timedelta(hours=12), timedelta(0)])
def test_the_readers_measure_age_with_the_clock_of_the_catalog(clock, ahead):
    """Feed 12 h à frente do relógio do PC: o momento é a data dele, e o livro e o leitor têm de concordar."""
    feed_at = T0 + ahead
    payload = feed([("unique:a", 2.0, feed_at - timedelta(days=7, hours=1)), ("unique:b", 3.0, feed_at - timedelta(days=6)),
                    ("tablet:x", 0.5, feed_at - timedelta(days=7, hours=1))], at=feed_at)
    moment = lambda: feed_at  # noqa: E731
    unique = UniquePrices(payload, {"unique:a": "Ring", "unique:b": "Belt"}, moment=moment)
    money = MoneyPrices(payload, {"tablet:x": "Breach"}, moment=moment)
    piece = lambda name: Piece(Footprint(0, 0, 1, 1), (name,), UNIQUE_MIN + 0.3)  # noqa: E731
    assert (unique.value(piece("Ring")), unique.value(piece("Belt"))) == (None, 3.0)
    assert money.value(Art("Breach", True, "Tablet", None, "tablet:x")) == 0.0


def test_the_unique_reader_gives_the_shared_clock_to_both_price_tables(clock):
    """Feed 12 h à frente: pelo relógio do PC a cotação ainda valia, pelo da cotação (o do livro) venceu."""
    feed_at = T0 + timedelta(hours=12)
    old = feed_at - timedelta(days=7, hours=1)
    payload = feed([("tablet:x", 0.5, old), ("unique:a", 2.0, old)], at=feed_at)
    reader = UniqueReader.__new__(UniqueReader)  # só a troca de preços, sem o modelo
    reader.extra_names = lambda: {"tablet:x": "Breach"}
    reader.catalog = SimpleNamespace(items={"unique:a": SimpleNamespace(id="unique:a", name="Ring")})
    piece = Piece(Footprint(0, 0, 1, 1), ("Ring",), UNIQUE_MIN + 0.3)
    art = Art("Breach", True, "Tablet", None, "tablet:x")
    reader.update_prices(payload)  # sem o relógio do catálogo: o do PC, e as duas ainda valem
    assert (reader.money_prices.value(art), reader.prices.value(piece)) == (0.5, 2.0)
    reader.price_moment = lambda: feed_at
    reader.update_prices(payload)
    assert (reader.money_prices.value(art), reader.prices.value(piece)) == (0.0, None)

