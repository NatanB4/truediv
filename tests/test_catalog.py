import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from struct import pack
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from zlib import compress, crc32

import pytest

from truediv import catalog, quote_age
from truediv.contracts import Catalog


FIXTURES = Path(__file__).parent / "fixtures"
LEAGUE = "Runes of Aldur"


def _png(width=64, height=64):
    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", compress(bytes((width + 1) * height)))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def upstream(monkeypatch, package_version):
    overviews = {
        item_type: json.loads((FIXTURES / f"ninja_{item_type.lower()}.json").read_bytes())
        for item_type in ("Currency", "Breach", "Tablets")
    }
    icons = {}
    requests = []

    def urlopen(request, *, timeout):
        assert timeout > 0
        assert request.get_header("User-agent").split()[0] == f"TrueDiv/{package_version}"
        url = urlsplit(request.full_url)
        if url.netloc == "poe.ninja":
            assert url.path == "/poe2/api/economy/exchange/current/overview"
            assert url.scheme == "https"
            query = parse_qs(url.query)
            assert query["league"] == [LEAGUE]
            item_type, = query["type"]
            requests.append(item_type)
            result = overviews[item_type]
            if isinstance(result, Exception):
                raise result
            return BytesIO(json.dumps(result).encode("utf-8"))
        assert url.netloc == "web.poecdn.com"
        assert url.scheme == "https"
        requests.append(url.path)
        return BytesIO(icons.get(url.path, _png()))

    monkeypatch.setattr(catalog, "urlopen", urlopen)
    monkeypatch.setattr(catalog, "_REQUEST_PAUSE_SECONDS", 0)
    return overviews, icons, requests


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 11, 23, tzinfo=UTC)

        @classmethod
        def now(cls, tz):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(catalog, "datetime", Clock)
    monkeypatch.setattr(quote_age, "now", lambda: Clock.current)
    return Clock


def _cached_items(directory):
    cache = json.loads((directory / "catalog.json").read_bytes())
    return {row["id"]: row for row in cache["items"]}


def _refresh_currency(upstream):
    overviews, _, _ = upstream
    overviews["Currency"] = json.loads((FIXTURES / "ninja_currency_refresh.json").read_bytes())
    return overviews["Currency"]


def test_update_and_read_cache_offline(tmp_path, upstream, monkeypatch):
    snapshot, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Currency", "Breach"])

    assert counts == {"Currency": 3, "Breach": 1}
    assert snapshot.league == LEAGUE
    assert snapshot.exalted_per_divine == 565.3
    assert snapshot.source == "poe.ninja"
    assert datetime.fromisoformat(snapshot.fetched_at).utcoffset() == timedelta(0)

    def no_network(*args, **kwargs):
        pytest.fail("LocalCatalog accessed the network")

    monkeypatch.setattr(catalog, "urlopen", no_network)
    local: Catalog = catalog.LocalCatalog(tmp_path)
    assert local.snapshot() == snapshot
    assert {item.id for item in local.items()} == {"alch", "exalted", "divine", "breach-splinter"}
    alchemy = local.get("alch")
    assert alchemy.name == "Orb of Alchemy"
    assert alchemy.category == "Currency"
    assert alchemy.value_divine == 0.007296
    assert alchemy.value_exalted == pytest.approx(0.007296 * 565.3)
    assert alchemy.icon_path.parent == tmp_path / "icons"
    assert alchemy.icon_path.read_bytes() == _png()
    assert local.get("breachstone") is None


def test_caches_crisis_fragments_and_retains_them_during_currency_refresh(tmp_path, upstream):
    overviews, _, _ = upstream
    fragments = {
        "ancient-crisis-fragment": "Ancient Crisis Fragment",
        "faded-crisis-fragment": "Faded Crisis Fragment",
        "weathered-crisis-fragment": "Weathered Crisis Fragment",
    }
    overviews["Fragments"] = {
        "core": overviews["Currency"]["core"],
        "items": [
            {"id": item_id, "name": name, "category": "Fragments", "image": f"/{item_id}.png"}
            for item_id, name in fragments.items()
        ],
        "lines": [{"id": item_id, "primaryValue": 1} for item_id in fragments],
    }

    _, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Fragments"])
    assert counts == {"Fragments": 3}
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])

    local = catalog.LocalCatalog(tmp_path)
    for item_id, name in fragments.items():
        item = local.get(item_id)
        assert item is not None
        assert item.name == name
        assert item.icon_path.read_bytes() == _png()


def test_merges_currency_refresh_and_reuses_cached_icons(tmp_path, upstream, clock):
    _, _, requests = upstream
    first, _ = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    before = _cached_items(tmp_path)
    assert before["divine"]["price_updated_at"] == first.fetched_at

    _refresh_currency(upstream)
    clock.current += timedelta(days=1)
    requests.clear()
    second, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])

    after = _cached_items(tmp_path)
    assert list(after) == ["alch", "chaos", "divine", "exalted"]
    assert after["divine"] == before["divine"]
    assert after["exalted"] == before["exalted"]
    assert after["chaos"]["price_updated_at"] == second.fetched_at
    assert after["alch"]["price_updated_at"] == second.fetched_at
    assert after["alch"]["icon_path"] != before["alch"]["icon_path"]
    assert counts == {"Currency": 2}
    assert requests == ["Currency", "/icons/chaos.png", "/icons/alchemy.png"]

    local = catalog.LocalCatalog(tmp_path)
    assert local.get("divine").value_exalted == 565.3
    assert local.get("alch").name == "Alchemy Orb"
    assert local.get("alch").category == "Currency (new)"
    assert local.get("alch").value_divine == 0.01
    assert local.get("alch").value_exalted == 5


def test_cli_reports_merge_counts_and_failed_type_and_item(
    tmp_path, upstream, clock, monkeypatch, capsys, caplog
):
    overviews, _, _ = upstream
    types = ["Currency", "Breach"]
    catalog.update_catalog(LEAGUE, tmp_path, types)
    before = _cached_items(tmp_path)

    currency = _refresh_currency(upstream)
    del currency["items"][1]["name"]
    overviews["Breach"] = HTTPError("https://poe.ninja", 404, "Not Found", {}, None)
    clock.current += timedelta(days=1)
    monkeypatch.setattr(catalog, "DEFAULT_TYPES", types)
    assert catalog.main(["--league", LEAGUE, "--cache", str(tmp_path)]) == 0

    after = _cached_items(tmp_path)
    assert after["breach-splinter"] == before["breach-splinter"]
    assert after["alch"] == before["alch"]
    output = capsys.readouterr().out
    assert "1 itens novos | 0 preços atualizados | 4 itens mantidos sem preço novo" in output
    assert "Falha ao carregar o tipo Breach" in caplog.text
    assert "Item 'alch' ignorado no tipo Currency" in caplog.text


def test_stale_prices_zero_both_values_but_keep_item_and_icon(tmp_path, upstream, clock):
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    clock.current += timedelta(days=7)
    fresh = catalog.LocalCatalog(tmp_path).get("exalted").value_divine
    assert fresh > 0

    clock.current += timedelta(seconds=1)
    _refresh_currency(upstream)
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])

    local = catalog.LocalCatalog(tmp_path)
    exalted = local.get("exalted")
    assert exalted.value_divine == exalted.value_exalted == 0
    assert exalted.icon_path.is_file()
    assert exalted in local.items()
    assert local.price_at("exalted") is None and local.last_quote("exalted")[0] == fresh
    assert local.get("divine").value_divine == 1  # the unit is worth 1 with or without a quote
    assert local.get("alch").value_divine == 0.01
    assert catalog.LocalCatalog(tmp_path, stale_after_days=8).get("exalted").value_divine == fresh


def test_cache_of_another_league_never_becomes_a_quote_of_the_new_one(tmp_path, upstream, clock):
    """Changing leagues in the same cache kept the prior league's price and date as if they belonged to the new league."""
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    path = tmp_path / "catalog.json"
    old = json.loads(path.read_bytes())
    old["snapshot"]["league"] = "Forbidden Rites"
    path.write_text(json.dumps(old), encoding="utf-8")
    _refresh_currency(upstream)  # fetch alch and chaos; keep divine and exalted from cache
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    local = catalog.LocalCatalog(tmp_path)
    assert local.snapshot().league == LEAGUE and local.get("alch").value_divine == 0.01
    exalted = local.get("exalted")
    assert exalted.value_divine == exalted.value_exalted == 0 and local.price_at("exalted") is None
    assert exalted.icon_path.is_file() and local.last_quote("exalted") == (pytest.approx(1 / 565.3, rel=1e-2), None)
    # Use a real non-null date. Engines predating this rule can still open the file (the quote is already expired there).
    dates = {item_id: entry["price_updated_at"] for item_id, entry in _cached_items(tmp_path).items()}
    assert dates["exalted"] == dates["divine"] == "1970-01-01T00:00:00+00:00"
    assert all(datetime.fromisoformat(date).utcoffset() is not None for date in dates.values())
    assert local.get("divine").value_divine == 1
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])  # same league: nothing is revived without a new quote
    assert catalog.LocalCatalog(tmp_path).price_at("exalted") is None


def test_reads_and_migrates_legacy_catalog_and_drops_non_stackable_item(tmp_path, upstream, clock):
    first, _ = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    path = tmp_path / "catalog.json"
    legacy = json.loads(path.read_bytes())
    for row in legacy["items"]:
        del row["price_updated_at"], row["value_exalted"], row["icon_source"]
    legacy["items"].append({**legacy["items"][0], "id": "breachstone"})
    path.write_text(json.dumps(legacy), encoding="utf-8")

    assert catalog.LocalCatalog(tmp_path).get("divine").value_exalted == 565.3
    clock.current += timedelta(days=8)
    assert catalog.LocalCatalog(tmp_path).get("exalted").value_divine == 0

    _refresh_currency(upstream)
    second, _ = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    merged = _cached_items(tmp_path)
    assert "breachstone" not in merged
    assert merged["divine"]["price_updated_at"] == first.fetched_at
    assert merged["divine"]["value_exalted"] == 565.3
    assert merged["alch"]["price_updated_at"] == second.fetched_at
    assert catalog.LocalCatalog(tmp_path).get("exalted").value_divine == 0


@pytest.mark.parametrize(
    ("primary", "rates", "primary_value", "expected_rate", "expected_divine"),
    [
        ("chaos", {"divine": 0.125, "exalted": 70}, 2, 560, 0.25),
        ("exalted", {"divine": 0.002}, 40, 500, 0.08),
    ],
)
def test_converts_non_divine_primary(
    tmp_path, upstream, primary, rates, primary_value, expected_rate, expected_divine
):
    overviews, _, _ = upstream
    currency = overviews["Currency"]
    currency["core"].update(primary=primary, rates=rates)
    currency["lines"] = [{"id": "alch", "primaryValue": primary_value}]

    snapshot, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    assert snapshot.exalted_per_divine == expected_rate
    assert counts == {"Currency": 1}
    local = catalog.LocalCatalog(tmp_path)
    assert local.get("divine") is None
    alchemy = local.get("alch")
    assert alchemy.value_divine == pytest.approx(expected_divine)
    assert alchemy.value_exalted == pytest.approx(expected_divine * expected_rate)


def test_empty_type_uses_currency_reference_without_downloading_icons(tmp_path, upstream):
    _, _, requests = upstream
    snapshot, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Tablets"])

    assert counts == {"Tablets": 0}
    assert requests == ["Tablets", "Currency"]
    assert snapshot.exalted_per_divine == 565.3
    assert catalog.LocalCatalog(tmp_path).items() == []


def test_reuses_png_with_safe_filename_and_refreshes_price(tmp_path, upstream):
    overviews, _, requests = upstream
    currency = overviews["Currency"]
    currency["items"][0]["id"] = "../CON"
    currency["lines"][0]["id"] = "../CON"

    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    before = catalog.LocalCatalog(tmp_path).get("../CON")
    assert before.icon_path.parent == tmp_path / "icons"
    assert before.icon_path.is_file()
    requests.clear()
    currency["lines"][0]["primaryValue"] = 0.5
    del currency["items"][0]["image"]

    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    after = catalog.LocalCatalog(tmp_path).get("../CON")
    assert requests == ["Currency"]
    assert after.icon_path == before.icon_path
    assert after.value_divine == 0.5


def test_excludes_png_larger_than_one_inventory_cell(tmp_path, upstream):
    overviews, icons, _ = upstream
    alchemy = overviews["Currency"]["items"][0]
    icons[alchemy["image"]] = _png(width=128)

    _, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    assert counts == {"Currency": 2}
    assert catalog.LocalCatalog(tmp_path).get("alch") is None
    assert len(list((tmp_path / "icons").glob("*.png"))) == 2


def test_excludes_item_without_image_or_cached_png(tmp_path, upstream, caplog):
    overviews, _, _ = upstream
    del overviews["Currency"]["items"][0]["image"]

    _, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    assert counts == {"Currency": 2}
    assert catalog.LocalCatalog(tmp_path).get("alch") is None
    assert "Item 'alch' ignorado" in caplog.text


def test_failed_type_does_not_stop_other_types(tmp_path, upstream, caplog):
    overviews, _, requests = upstream
    overviews["Breach"] = HTTPError("https://poe.ninja", 404, "Not Found", {}, None)

    _, counts = catalog.update_catalog(LEAGUE, tmp_path, ["Breach", "Currency", "Tablets"])

    assert requests.count("Breach") == 1
    assert counts == {"Breach": 0, "Currency": 3, "Tablets": 0}
    assert "Falha ao carregar o tipo Breach" in caplog.text


def test_total_network_failure_leaves_existing_cache_intact(tmp_path, upstream, monkeypatch):
    overviews, _, _ = upstream
    catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    path = tmp_path / "catalog.json"
    before = path.read_bytes()

    overviews["Currency"] = URLError("connection reset")
    monkeypatch.setattr(catalog, "_RETRY_BACKOFF_SECONDS", ())
    with pytest.raises(ValueError, match="Nenhum tipo retornou"):
        catalog.update_catalog(LEAGUE, tmp_path, ["Currency"])
    assert path.read_bytes() == before


def test_retries_network_failure_and_5xx_with_backoff(monkeypatch):
    url = "https://poe.ninja/example"
    outcomes = iter([URLError("connection reset"), HTTPError(url, 503, "Unavailable", {}, None), b"ok"])
    pauses = []

    def urlopen(request, *, timeout):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return BytesIO(outcome)

    monkeypatch.setattr(catalog, "urlopen", urlopen)
    monkeypatch.setattr(catalog.time, "sleep", pauses.append)

    assert catalog._download(url) == b"ok"
    assert pauses == [0.15, 0.5, 0.15, 1.0, 0.15]
