from datetime import UTC, datetime
import json

import pytest
from test_price_client import Local, Response, URL, catalog_response, payload

from truediv import feed_http, quote_age
from truediv.feed_catalog import FeedCatalog, NO_QUOTE, REJECTED_QUOTE_IDS, UNIT_QUOTE
from truediv.price_client import FAILED, UPDATED, PriceFeedClient
from truediv.quote_book import QuoteBook

GOOD = {"exchange:chaos": 0.07, "exchange:divine": 1, "unique:1": 5}
REJECTED = "exchange:rare-thing"


@pytest.fixture
def download(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    monkeypatch.setattr(quote_age, "now", lambda: now)
    snapshot = payload(quotes={key: {"item_id": key, "fetched_at": now.isoformat(), "value_divine": value}
                               for key, value in GOOD.items()})

    def respond(body, etag='"v1"'):
        def answer(request, timeout):
            if request.full_url == URL + "/catalog.json":
                return catalog_response(*GOOD, REJECTED, "unique:2")
            return Response(body if isinstance(body, bytes) else json.dumps(body).encode(), etag)

        monkeypatch.setattr(feed_http, "urlopen", answer)

    return PriceFeedClient(URL, snapshot["league"], tmp_path), snapshot, respond


@pytest.mark.parametrize("bad", ["invalid", "2", float("nan"), float("inf"), float("-inf"),
                                 -1, 0, True, False, 100_001, 10 ** 400, None])
def test_download_applies_three_good_quotes_and_leaves_the_rejected_item_unpriced(download, bad, caplog):
    client, snapshot, respond = download
    snapshot["quotes"][REJECTED] = {"item_id": REJECTED, "fetched_at": snapshot["fetched_at"], "value_divine": bad}
    respond(snapshot)
    catalog = FeedCatalog(Local())
    assert catalog.quote("rare-thing").value == 2.0

    assert client.fetch() == UPDATED
    downloaded = client.take()
    assert list(downloaded["quotes"]) == list(GOOD)
    assert REJECTED in caplog.text and "value_divine" not in caplog.text
    reopened = PriceFeedClient(client.base, client.league, client.path.parent.parent)
    for clean in (downloaded, reopened.cached()):
        catalog.apply(clean)
        assert catalog.quote("chaos").value == 0.07
        assert catalog.quote("rare-thing") == NO_QUOTE
        assert catalog.get("rare-thing").value_divine == 0.0
        assert catalog.validity()["missing"] == 1


@pytest.mark.parametrize("value", ["1e9999", "9" * 4500], ids=["expoente", "literal"])
def test_oversized_json_number_is_a_bad_row(download, value):
    client, snapshot, respond = download
    snapshot["quotes"][REJECTED] = {"item_id": REJECTED, "fetched_at": snapshot["fetched_at"], "value_divine": "bad"}
    respond(json.dumps(snapshot).replace('"bad"', value).encode())
    assert client.fetch() == UPDATED and set(client.take()["quotes"]) == set(GOOD)


def test_multiple_bad_rows_include_missing_identity_and_unknown_catalog_id(download, caplog):
    client, snapshot, respond = download
    raw_key = json.dumps([REJECTED, None, False])
    snapshot["quotes"].update({
        raw_key: {"value_divine": 2, "fetched_at": snapshot["fetched_at"]},
        "exchange:unknown": {**snapshot["quotes"]["exchange:chaos"], "item_id": "exchange:unknown"},
        "malformed": ["not a row"],
        "unique:forged": snapshot["quotes"]["unique:1"],
    })
    respond(snapshot)

    assert client.fetch() == UPDATED
    downloaded = client.take()
    assert set(downloaded["quotes"]) == set(GOOD)
    assert all(item_id in caplog.text for item_id in (REJECTED, "exchange:unknown", "malformed", "unique:1"))
    catalog = FeedCatalog(Local())
    catalog.apply(downloaded)
    assert catalog.quote("rare-thing") == NO_QUOTE


def test_mismatched_quote_key_does_not_mark_its_correctly_quoted_item_as_rejected(download):
    client, snapshot, respond = download
    key = json.dumps(["exchange:chaos", None, False])
    snapshot["quotes"][key] = {**snapshot["quotes"]["exchange:chaos"], "item_id": REJECTED}
    respond(snapshot)

    assert client.fetch() == UPDATED
    downloaded = client.take()
    assert downloaded["quotes"] == {item_id: snapshot["quotes"][item_id] for item_id in GOOD}
    assert downloaded[REJECTED_QUOTE_IDS] == [REJECTED]


def test_bad_divine_row_does_not_affect_unit_or_conversion(download):
    client, snapshot, respond = download
    snapshot["quotes"]["exchange:divine"]["value_divine"] = True
    respond(snapshot)
    assert client.fetch() == UPDATED
    downloaded = client.take()
    assert set(downloaded["quotes"]) == {"exchange:chaos", "unique:1"}
    catalog = FeedCatalog(Local())
    catalog.apply(downloaded)
    book = QuoteBook(catalog)
    assert book.origin("divine", 99) == UNIT_QUOTE
    assert catalog.snapshot().exalted_per_divine == 400


@pytest.mark.parametrize("valid_variant", [False, True])
def test_rejected_unique_does_not_reuse_value_from_a_previous_reading(download, valid_variant):
    client, snapshot, respond = download
    if valid_variant:
        snapshot["quotes"]["unique:2"] = {**snapshot["quotes"]["unique:1"], "item_id": "unique:2", "value_divine": 8}
    snapshot["quotes"]["unique:1"].pop("fetched_at")
    respond(snapshot)
    assert client.fetch() == UPDATED
    book = QuoteBook(FeedCatalog(Local()), names=lambda: {"unique:1": "Example", "unique:2": "Example"})
    book.set_feed(client.take())
    assert book.origin("unique:Example", 5.0) == NO_QUOTE
    assert book.current("unique:Example") == (8 if valid_variant else None)


@pytest.mark.parametrize("invalid", ["json", "null", "list", "shape", "version", "league", "all_rows", "all_unknown",
                                    "only_divine"])
def test_invalid_download_preserves_last_cache_and_etag(download, invalid):
    client, snapshot, respond = download
    respond(snapshot)
    assert client.fetch() == UPDATED
    accepted = client.take()

    bad_body = {
        "json": b'{"quotes":', "null": b"null", "list": b"[]", "shape": {**snapshot, "quotes": []},
        "version": {**snapshot, "schema_version": 2}, "league": {**snapshot, "league": "Other"},
        "all_rows": {**snapshot, "quotes": {REJECTED: {}, "exchange:chaos": None}},
        "all_unknown": {**snapshot, "quotes": {"exchange:unknown": {**snapshot["quotes"]["exchange:chaos"],
                                                                   "item_id": "exchange:unknown"}}},
        "only_divine": {**snapshot, "quotes": {"exchange:divine": snapshot["quotes"]["exchange:divine"],
                                              "exchange:chaos": None}},
    }[invalid]
    saved = client.path.read_bytes()
    respond(bad_body, '"rejected"')
    assert client.fetch() == FAILED and client.take() is None and client.etag == '"v1"'
    assert client.path.read_bytes() == saved
    assert client.cached() == accepted
