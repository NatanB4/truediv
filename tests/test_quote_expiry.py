"""Cotação vencida (frente 2 de 30/11): fora da soma, nunca 0 somado; a Divine vale 1 sempre; a taxa Ex/Div
também vence; o estado diz quantas e desde quando. Relógio falso, catálogo sintético e um oráculo que refaz a
conta a partir dos JSONs, com aritmética própria (segundos), sem usar nada do `quote_age`."""

from datetime import UTC, datetime, timedelta
import json
import math
import random

import pytest

from truediv import quote_age
from truediv.catalog import LocalCatalog
from truediv.community import Pricing
from truediv.costs import price_profile
from truediv.feed_catalog import FeedCatalog, ItemQuote
from truediv.payloads import Payloads
from truediv.quote_book import QuoteBook
from truediv.quotes import Lot, Stack, dump_pairs, dump_quotes
from truediv.runs import value_of as value_total

LEAGUE, OTHER = "Runes of Aldur", "Forbidden Rites"
T0 = datetime(2026, 11, 24, 12, tzinfo=UTC)
DAY = 86_400.0
ITEMS = ("divine", "exalted", "chaos", "vaal", "annul", "regal")


def fake_clock(monkeypatch):
    class Clock:
        at = T0

        def forward(self, **delta):
            self.at += timedelta(**delta)

    found = Clock()
    monkeypatch.setattr(quote_age, "now", lambda: found.at)
    return found


@pytest.fixture
def clock(monkeypatch):
    return fake_clock(monkeypatch)


def iso(at):
    return at.isoformat()


def row(item_id, value, at=T0, **extra):
    return {"id": item_id, "name": item_id.title(), "category": "Currency", "icon_path": f"icons/{item_id}.png",
            "value_divine": value, "price_updated_at": iso(at) if isinstance(at, datetime) else at, **extra}


def write(directory, rows, league=LEAGUE, at=T0, rate=500.0):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "catalog.json").write_text(json.dumps({"snapshot": {
        "league": league, "fetched_at": iso(at) if isinstance(at, datetime) else at, "exalted_per_divine": rate,
        "source": "poe.ninja"}, "items": rows}), encoding="utf-8")
    return LocalCatalog(directory)


def feed(quotes, league=LEAGUE, at=T0, rate=400.0):
    return {"schema_version": 1, "league": league, "source": "poe.ninja", "fetched_at": iso(at),
            "exalted_per_divine": rate, "quotes": {str(n): {"item_id": key, "value_divine": value, "fetched_at": (
                iso(when) if isinstance(when, datetime) else when)} for n, (key, value, when) in enumerate(quotes)}}


def books(catalog, payload=None, names=dict):
    book = QuoteBook(catalog, names)
    if payload is not None:
        catalog.apply(payload)
        book.set_feed(payload)
    pricing = Pricing("ninja", names)
    book.attach(pricing)
    return book, pricing


# ---- +8 dias sem rede
def test_eight_days_later_without_network_everything_but_the_divine_is_out_of_the_sum(tmp_path, clock):
    local = write(tmp_path, [row("divine", 1.0), row("exalted", 0.002), row("chaos", 0.13)])
    catalog = FeedCatalog(local)
    payload = feed([("exchange:exalted", 0.0025, T0), ("exchange:chaos", 0.07, T0), ("exchange:divine", 1.0, T0)])
    book, pricing = books(catalog, payload)
    bag = {"divine": Stack(3, 0.0), "chaos": Stack(100, 0.0), "exalted": Stack(40, 0.0)}

    def read():  # como o leitor faz: o valor por unidade sai do catálogo
        return pricing.reprice({key: Stack(stack.quantity, catalog.get(key).value_divine) for key, stack in bag.items()})

    before = read()
    assert value_total(before) == pytest.approx(3 + 7.0 + 0.1) and catalog.snapshot().exalted_per_divine == 400.0
    clock.forward(days=7)  # o último instante em que ainda vale
    assert value_total(read()) == pytest.approx(10.1)
    clock.forward(seconds=1)  # o mesmo motor, sem reabrir nem trocar de snapshot
    after = read()
    assert value_total(after) == 3.0
    assert after["divine"].unpriced == 0 and after["divine"].lots[0].unit == 1.0
    for key in ("chaos", "exalted"):  # sem cotação: lote sem unidade, e não um lote de 0
        assert after[key].lots == (Lot(bag[key].quantity, None, "none", None, None),)
        assert after[key].unpriced == bag[key].quantity and catalog.quote(key) == ItemQuote(None, "none")
    for expired in (catalog.snapshot(), local.snapshot()):
        assert expired.exalted_per_divine == 0.0 and expired.fetched_at == iso(T0)

    clock.forward(days=1)
    state = catalog.validity()
    assert (state["state"], state["total"], state["valid"], state["expired"], state["missing"]) == ("expired", 2, 0, 2, 0)
    assert state["expired_since"] == iso(T0 + timedelta(days=7)) and state["newest_at"] == iso(T0)
    assert (state["rate"], state["rate_at"], state["max_age_days"]) == ("expired", iso(T0), 7)

    # A rede volta: as cotações novas valem na hora, sem reabrir.
    book.set_feed(fresh := feed([("exchange:chaos", 0.09, clock.at)], at=clock.at))
    catalog.apply(fresh)
    again = read()
    assert value_total(again) == pytest.approx(3 + 9.0) and again["exalted"].unpriced == 40
    assert catalog.validity()["state"] == "partial"


def test_recorded_loot_keeps_the_frozen_value_when_everything_expires(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.13)]))
    _, pricing = books(catalog, feed([("exchange:chaos", 0.07, T0)]))
    loot = pricing.reprice({"chaos": Stack(10, 0.07), "divine": Stack(2, 1.0)})
    payloads = Payloads(catalog)
    payloads.quote = pricing.describe
    stored, line = (dump_pairs(loot), dump_quotes(loot)), {r["id"]: r for r in payloads.items(loot)}
    clock.forward(days=30)
    assert (dump_pairs(loot), dump_quotes(loot)) == stored and value_total(loot) == pytest.approx(2.7)
    late = {r["id"]: r for r in payloads.items(loot)}
    for key in ("chaos", "divine"):
        assert {**late[key], "ninja_divine": None} == {**line[key], "ninja_divine": None}  # só o "agora" muda
    assert (line["chaos"]["ninja_divine"], late["chaos"]["ninja_divine"]) == (0.07, None)  # o gravado não é "agora"
    assert late["divine"]["ninja_divine"] == 1.0


def test_divine_is_one_whatever_the_source_says(tmp_path, clock):
    for value in (1.0, 0.97, 0.0, 55.0, None, "caro"):
        catalog = FeedCatalog(write(tmp_path, [row("divine", value)]))
        assert catalog.get("divine").value_divine == 1.0
        assert LocalCatalog(tmp_path).get("divine").value_divine == 1.0
        catalog.apply(feed([("exchange:divine", 0.5, T0)]))
        assert catalog.get("divine").value_divine == 1.0 and catalog.quote("divine") == ItemQuote(1.0, "ninja", iso(T0))
    other = FeedCatalog(LocalCatalog(tmp_path), OTHER)  # outra liga, sem cotação nenhuma
    assert other.quote("divine") == ItemQuote(1.0, "manual") and other.get("divine").value_divine == 1.0
    nothing = FeedCatalog(LocalCatalog(tmp_path), None)  # nenhuma liga em uso
    assert nothing.get("divine").value_divine == 1.0 and nothing.validity()["state"] == "no_league"
    clock.forward(days=400)
    assert catalog.quote("divine") == ItemQuote(1.0, "manual")


def test_costs_in_exalted_or_of_an_expired_item_stay_out_instead_of_costing_zero(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.13)]))
    profile = {"id": 1, "name": "Farm", "components": [
        {"kind": "catalog", "item_id": "chaos", "quantity": 4}, {"kind": "catalog", "item_id": "divine", "quantity": 2},
        {"kind": "manual", "label": "Waystone", "price": 60, "unit": "ex", "quantity": 1},
        {"kind": "manual", "label": "Taxa", "price": 0.5, "unit": "div", "quantity": 1}]}
    assert price_profile(profile, catalog).total == pytest.approx(4 * 0.13 + 2 + 60 / 500 + 0.5)
    frozen = price_profile(profile, catalog)
    clock.forward(days=8)
    late = price_profile(profile, catalog)
    assert late.total == pytest.approx(2.5) and late.unpriced == 2
    assert [(line.unpriced, line.total) for line in late.lines] == [(True, 0.0), (False, 2.0), (True, 0.0), (False, 0.5)]
    assert frozen.total == pytest.approx(3.14)  # o custo congelado na entrada não muda
    rows = {r["id"]: r["value_divine"] for r in Payloads(catalog).catalog_items()}
    assert rows == {"chaos": None, "divine": 1.0}  # o seletor mostra "sem cotação", não 0


def test_strategy_item_that_left_the_catalog_is_unknown_cost_not_free(tmp_path, clock):
    """Item renomeado na fonte: a linha sumia do custo calada e o lucro subia."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    profile = {"id": 1, "name": "Farm", "components": [
        {"kind": "catalog", "item_id": "old-name", "quantity": 4}, {"kind": "catalog", "item_id": "divine", "quantity": 1}]}
    cost = price_profile(profile, catalog)
    assert (cost.total, cost.unpriced, [line.label for line in cost.lines]) == (1.0, 1, ["old-name", "Divine"])


# ---- O relógio do PC
def test_clock_behind_the_quotes_leaves_them_unverified_until_it_is_fixed(tmp_path, clock):
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0), row("chaos", 0.13, T0 - timedelta(days=6))]))
    payload = feed([("exchange:chaos", 0.07, T0 - timedelta(days=5)), ("unique:a", 3.0, T0)])
    book, pricing = books(catalog, payload, lambda: {"unique:a": "Ring"})
    clock.at = T0 - timedelta(hours=20)  # fuso errado, relógio algumas horas atrás: dá para conferir
    assert catalog.quote("chaos").value == 0.07 and book.official("unique:Ring", 3.0) == 3.0
    clock.at = T0 - timedelta(days=4)  # dias atrás: a de 5 dias antes do snapshot pareceria de 1 dia
    assert catalog.quote("chaos").value is None and catalog.snapshot().exalted_per_divine == 0.0
    assert book.official("unique:Ring", 3.0) == 0.0 and book.official("unique:Unknown", 9.0) == 0.0
    assert pricing.reprice({"chaos": Stack(5, 0.07)})["chaos"].unpriced == 5
    assert pricing.reprice({"divine": Stack(5, 1.0)})["divine"].value == 5.0
    state = catalog.validity()
    assert (state["state"], state["unverified"], state["valid"], state["expired"]) == ("clock", 2, 0, 0)
    clock.at = T0
    assert catalog.quote("chaos").value == 0.07 and catalog.validity()["state"] == "ok"


def test_quote_from_the_future_never_counts_and_does_not_hide_the_others(tmp_path, clock):
    """Sem isto, uma cotação datada de 2099 nunca vencia."""
    future = T0 + timedelta(days=26_000)
    local = write(tmp_path, [row("chaos", 0.13, future), row("vaal", 0.2, T0)])
    assert local.price_at("chaos") is None and local.price_at("vaal") == iso(T0)
    catalog = FeedCatalog(local)
    catalog.apply(feed([("exchange:chaos", 9.0, future), ("exchange:vaal", 0.3, T0)]))
    assert catalog.quote("chaos").value is None and catalog.quote("vaal").value == 0.3
    state = catalog.validity()
    assert (state["state"], state["valid"], state["unverified"]) == ("partial", 1, 1)
    # Só o catálogo do disco no futuro: as datas dele não dizem nada, mas o feed continua valendo.
    broken = FeedCatalog(write(tmp_path / "b", [row("chaos", 0.13), row("vaal", 0.2)], at=future))
    assert broken.quote("vaal").value is None and broken.validity()["state"] == "clock"
    assert LocalCatalog(tmp_path / "b").price_at("vaal") is None
    broken.apply(feed([("exchange:vaal", 0.3, T0)]))
    assert broken.quote("vaal").value == 0.3 and broken.quote("chaos").value is None
    assert broken.snapshot().exalted_per_divine == 400.0


@pytest.mark.parametrize("date", ["", "ontem", "2026-11-24", "2026-11-24T12:00:00", None, 7, True, [], "9999-12-31T23:59:59-14:00"])
def test_unreadable_date_is_no_quote_and_never_stops_the_engine(tmp_path, clock, date):
    local = write(tmp_path, [row("divine", 1.0), row("chaos", 0.13, date), row("vaal", 0.2)], at=T0)
    assert local.get("chaos").value_divine == 0.0 and local.price_at("chaos") is None
    catalog = FeedCatalog(local)
    assert catalog.quote("chaos").value is None and catalog.get("chaos").value_divine == 0.0
    assert catalog.quote("vaal").value == 0.2
    undated = FeedCatalog(write(tmp_path / "s", [row("vaal", 0.2, date)], at=date))
    assert undated.snapshot().exalted_per_divine == 0.0 and undated.quote("vaal").value is None
    assert undated.validity()["state"] == "missing"


# ---- Catálogo e taxa estragados
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, -0.5, True, "0.13", None, [1], 10**400, 100_001])
def test_unusable_price_is_no_quote_and_never_reaches_a_sum(tmp_path, clock, value):
    local = write(tmp_path, [row("chaos", value), row("vaal", 0.2, value_exalted=value)])
    assert local.get("chaos").value_divine == 0.0 and local.price_at("chaos") is None
    assert math.isfinite(local.get("vaal").value_exalted)
    catalog = FeedCatalog(local)
    catalog.apply(feed([("exchange:chaos", value, T0), ("exchange:vaal", 0.3, T0), ("unique:a", value, T0)]))
    book, pricing = books(catalog, None, lambda: {"unique:a": "Ring"})
    book.set_feed(feed([("unique:a", value, T0)]))
    assert catalog.quote("chaos").value is None and catalog.quote("vaal").value == 0.3
    bag = pricing.reprice({"chaos": Stack(3, 0.0), "unique:Ring": Stack(1, 0.0)})
    assert all(stack.unpriced == stack.quantity for stack in bag.values())


@pytest.mark.parametrize("rate", [0, 0.0, -5, math.nan, math.inf, True, "563", None, 1e-300, 1e300])
def test_unusable_rate_converts_nothing(tmp_path, clock, rate):
    """Divisão por taxa 0 ou não finita: o preço em exalted vira sem cotação, nunca inf, nan nem 0 calado."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)], rate=rate))
    profile = {"id": 1, "name": "Farm", "components": [
        {"kind": "manual", "label": "Waystone", "price": 60, "unit": "ex", "quantity": 1}]}
    for _ in range(2):
        cost = price_profile(profile, catalog)
        assert (cost.total, cost.unpriced) == (0.0, 1) and catalog.snapshot().exalted_per_divine == 0.0
        assert catalog.get("divine").value_exalted == 0.0
        catalog.apply(feed([("exchange:divine", 1.0, T0)], rate=rate))
    assert catalog.validity()["rate"] == "missing"


def test_partial_catalog_keeps_what_it_can_read(tmp_path, clock, caplog):
    rows = [row("chaos", 0.13), "lixo", None, {"id": "x"}, {**row("vaal", 0.2), "name": ""}, {**row("annul", 1), "icon_path": 3}]
    missing = row("regal", 0.4)
    del missing["value_divine"], missing["price_updated_at"]
    local = write(tmp_path, [*rows, missing])
    assert [item.id for item in local.items()] == ["chaos", "regal"] and "5 registros" in caplog.text
    assert local.get("regal").value_divine == 0.0 and local.price_at("regal") is None
    (tmp_path / "catalog.json").write_text(json.dumps({"snapshot": None, "items": [row("chaos", 0.13)]}), encoding="utf-8")
    bare = LocalCatalog(tmp_path)
    assert bare.snapshot().league == "" and bare.snapshot().exalted_per_divine == 0.0
    assert FeedCatalog(bare).quote("chaos").value is None  # sem liga, o preço não é de economia nenhuma
    for broken in ("[]", '{"snapshot": {}}', '{"items": {}}'):
        (tmp_path / "catalog.json").write_text(broken, encoding="utf-8")
        with pytest.raises(ValueError):  # o motor mostra a mensagem de partida em vez de cair com KeyError
            LocalCatalog(tmp_path)


# ---- Oráculo: catálogos, snapshots e relógios aleatórios
def _seconds(value):
    """Epoch de uma data ISO com fuso, ou None. Só o formato que o teste gera."""
    if not isinstance(value, str) or not value.endswith("+00:00"):
        return None
    day, hour = value[:-6].split("T")
    days = (datetime.strptime(day, "%Y-%m-%d") - datetime(1970, 1, 1)).days
    hours, minutes, seconds = hour.split(":")
    return days * DAY + int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _usable(value):
    return type(value) in (int, float) and value == value and 0 <= value <= 100_000


def frozen(catalog_json, payload, league, opened):
    """O valor que a leitura usa para desempatar, como sempre foi: decidido ao abrir e ao trocar de snapshot."""
    same, in_time = league == catalog_json["snapshot"]["league"], lambda at: at is not None and at >= opened - 7 * DAY
    out = {}
    for entry in catalog_json["items"]:
        rows = [r for r in (payload or {"quotes": {}})["quotes"].values() if r["item_id"] == "exchange:" + entry["id"]
                and _usable(r["value_divine"]) and in_time(_seconds(r["fetched_at"]))]
        kept = same and _usable(entry["value_divine"]) and in_time(_seconds(entry["price_updated_at"]))
        out[entry["id"]] = float(rows[0]["value_divine"] if rows else entry["value_divine"] if kept else 0.0)
    return {**out, "divine": 1.0}


def expected(catalog_json, payload, league, now):
    """{item: valor para somar ou None} e a taxa, calculados direto dos JSONs."""
    snapshot, same = catalog_json["snapshot"], league == catalog_json["snapshot"]["league"]
    feed_at = _seconds(payload["fetched_at"]) if payload else None
    blind = feed_at is not None and feed_at > now + DAY
    reference = max(now, feed_at) if feed_at is not None else now
    cache_at = _seconds(snapshot["fetched_at"])
    cache_blind = blind or (cache_at is not None and cache_at > reference + DAY)
    in_time = lambda at: at is not None and reference - 7 * DAY <= at <= reference + DAY  # noqa: E731
    out = {}
    for entry in catalog_json["items"]:
        found = None
        rows = [r for r in (payload or {"quotes": {}})["quotes"].values() if r["item_id"] == "exchange:" + entry["id"]
                and _usable(r["value_divine"])]
        if rows and not blind and in_time(_seconds(rows[0]["fetched_at"])):
            found = float(rows[0]["value_divine"])
        at = _seconds(entry["price_updated_at"])
        if found is None and same and not cache_blind and _usable(entry["value_divine"]) and in_time(at):
            found = float(entry["value_divine"])
        out[entry["id"]] = 1.0 if entry["id"] == "divine" else found
    rate = 0.0
    rate_at = _seconds(payload["rate_fetched_at"]) if payload else None
    if payload and not blind and in_time(rate_at):
        rate = payload["exalted_per_divine"]
    elif same and not cache_blind and in_time(cache_at):
        rate = snapshot["exalted_per_divine"]
    return out, rate


def test_random_catalogs_feeds_and_clocks_match_an_independent_oracle(tmp_path, clock):
    rnd = random.Random(20261130)
    checked = {"priced": 0, "unpriced": 0}
    for case in range(400):
        def when(spread=12, bad=0.06):
            if rnd.random() < bad:
                return rnd.choice(["", "ontem", "2026-11-24T12:00:00", None])
            return iso(T0 + timedelta(seconds=rnd.randint(int(-spread * DAY), int(spread * DAY))))

        def value():
            return rnd.choice([0.0, -1, math.nan, True, "1", None, 2e5]) if rnd.random() < 0.08 else rnd.uniform(0.0001, 400)

        league = rnd.choice([LEAGUE, LEAGUE, OTHER])
        clock.at = opened = T0 + timedelta(seconds=rnd.randint(int(-4 * DAY), int(12 * DAY)))
        directory = tmp_path / str(case)
        write(directory, [row(i, value(), when()) for i in ITEMS], at=when(3, 0.03), rate=round(rnd.uniform(50, 900), 2))
        catalog_json = json.loads((directory / "catalog.json").read_text(encoding="utf-8"))
        catalog = FeedCatalog(LocalCatalog(directory), league)
        payload = None
        if rnd.random() < 0.75:
            stamp = T0 + timedelta(seconds=rnd.randint(int(-9 * DAY), int(2 * DAY)))
            payload = feed([("exchange:" + i, value(), when(12, 0)) for i in ITEMS if rnd.random() < 0.8], league, stamp,
                           round(rnd.uniform(50, 900), 2))
            payload["rate_fetched_at"] = iso(stamp - timedelta(seconds=rnd.randrange(int(10 * DAY))))
        _, pricing = books(catalog, payload)
        ties = frozen(catalog_json, payload, league, opened.timestamp())
        for _ in range(4):  # o relógio anda para a frente e para trás com o mesmo motor aberto
            clock.at = T0 + timedelta(seconds=rnd.randint(int(-12 * DAY), int(20 * DAY)))
            want, rate = expected(catalog_json, payload, league, clock.at.timestamp())
            assert {item: catalog.quote(item).value for item in ITEMS} == want, (case, clock.at)
            assert catalog.snapshot().exalted_per_divine == rate, (case, clock.at)
            amounts = {item: rnd.randint(1, 50) for item in ITEMS}
            bag = pricing.reprice({i: Stack(n, catalog.get(i).value_divine) for i, n in amounts.items()})
            assert value_total(bag) == pytest.approx(sum(n * want[i] for i, n in amounts.items() if want[i] is not None))
            for item, stack in bag.items():
                missing = want[item] is None
                assert stack.unpriced == (amounts[item] if missing else 0), (case, item)
                assert (stack.lots[0].unit is None) == missing
                checked["unpriced" if missing else "priced"] += 1
            state = catalog.validity()
            assert state["total"] == len(ITEMS) - 1 == sum(state[k] for k in ("valid", "expired", "missing", "unverified"))
            assert state["valid"] == sum(v is not None for i, v in want.items() if i != "divine")
            assert {item: catalog.get(item).value_divine for item in ITEMS} == ties, (case, clock.at)  # não anda com o relógio
    assert checked["priced"] > 3000 and checked["unpriced"] > 3000  # os dois lados foram exercitados


def test_the_limits_of_the_clock_are_exact():
    moment = T0
    tick = timedelta(microseconds=1)
    week, day = quote_age.MAX_QUOTE_AGE, quote_age.FUTURE_SLACK
    assert [quote_age.counts(at, moment) for at in (moment - week, moment - week - tick, moment + day, moment + day + tick)] == [
        True, False, True, False]
    assert (quote_age.ahead(moment + day, moment), quote_age.ahead(moment + day + tick, moment)) == (False, True)
    assert not quote_age.counts(None, moment) and not quote_age.counts(moment, None) and quote_age.ahead(moment, None)


@pytest.mark.parametrize(("price", "unit", "unknown"), [(0, "div", True), (0, "ex", True), (0.3, "div", False), (150, "ex", False)])
@pytest.mark.parametrize("kind", ["tablet", "manual"])
def test_component_of_the_cache_without_quote_and_without_price_is_unknown_cost(tmp_path, clock, kind, price, unit, unknown):
    """Tábua ligada à cotação do cache, com preço digitado 0: sem a cotação, o mapa custava 0 e o lucro saía firme."""
    catalog = FeedCatalog(write(tmp_path, [row("divine", 1.0)]))
    component = {"kind": kind, "label": "Abyss", "price": price, "unit": unit, "quantity": 1, "uses": 10,
                 "item_id": "tablet:Abyss Tablet Abyss Tablet Magic"}
    profile = {"id": 1, "name": "Farm", "components": [component]}
    uses = 10 if kind == "tablet" else 1
    [line] = price_profile(profile, catalog, lambda key: ("Abyss", 0.4)).lines
    assert (line.unit_divine, line.source, line.unpriced) == (pytest.approx(0.4 / uses), "cache", False)
    for nothing in (lambda key: ("Abyss", 0.0), lambda key: None, None):  # vencida, fora do catálogo, sem leitor
        [line] = price_profile(profile, catalog, nothing).lines
        worth = 0.0 if unknown else price / (500.0 if unit == "ex" else 1) / uses
        assert (line.unpriced, line.unit_divine, line.source) == (unknown, pytest.approx(worth), "manual")
    del component["item_id"]  # sem cotação para ligar, 0 digitado é grátis, por escolha do jogador
    [line] = price_profile(profile, catalog).lines
    assert not line.unpriced
