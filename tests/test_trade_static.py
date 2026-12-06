import json
import os
from pathlib import Path

import pytest

from truediv.trade_static import (CDN, REFRESH_SECONDS, Response, TradeStatic, money_arts,
                                  rate_limit_wait)


def _static(n=120, extra=()):
    entries = [{"id": f"orb-{i}", "text": f"Orb {i}", "image": f"/gen/image/x{i}/Orb{i}.png"} for i in range(n)]
    return {"result": [{"id": "Currency", "label": "Currency", "entries": entries + list(extra)}]}


class Fake:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, url, headers):
        self.calls.append(headers)
        return self.responses.pop(0)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _ok(static=None, **headers):
    return Response(200, json.dumps(static or _static()).encode(), headers)


def test_valid_static_becomes_money_arts_without_internal_items():
    rows = money_arts(_static(extra=[{"id": "dnt", "text": "[DNT] Test", "image": "/gen/image/d/D.png"},
                                     {"id": "noimg", "text": "Sem ícone"}]))
    assert len(rows) == 120 and rows[0] == {"id": "orb-0", "name": "Orb 0", "category": "Currency",
                                            "icon_url": CDN + "/gen/image/x0/Orb0.png"}
    assert {"dnt", "noimg"}.isdisjoint(r["id"] for r in rows)


@pytest.mark.parametrize("bad", [{}, {"result": []}, {"result": [{"id": "Currency"}]}, _static(n=10),
                                 {"result": [{"id": "Fragments", "entries": _static()["result"][0]["entries"]}]}])
def test_strange_schema_is_rejected(bad):
    with pytest.raises(ValueError):
        money_arts(bad)


def test_fetches_once_a_day_with_app_user_agent_and_etag(tmp_path, package_version):
    clock, get = Clock(), Fake(_ok(ETag='"v1"'), Response(304, b"", {}))
    trade = TradeStatic(tmp_path, get, clock)
    assert len(trade("League")) == 120
    assert trade("League") and len(get.calls) == 1  # do not query again within 24 h
    user_agent = get.calls[0]["User-Agent"]
    assert user_agent.split()[0] == f"TrueDiv/{package_version}" and "@" not in user_agent
    clock.now += REFRESH_SECONDS
    assert len(trade("League")) == 120 and get.calls[1]["If-None-Match"] == '"v1"'


def test_league_change_refetches_before_a_day(tmp_path):
    get = Fake(_ok(), _ok(_static(n=130)))
    trade = TradeStatic(tmp_path, get, Clock())
    trade("Old")
    assert len(trade("New")) == 130 and len(get.calls) == 2


def test_failure_or_bad_payload_keeps_the_last_valid_catalog(tmp_path):
    clock = Clock()
    get = Fake(_ok(), Response(500, b"", {}), Response(200, b'{"result": []}', {}))
    trade = TradeStatic(tmp_path, get, clock)
    first = trade("L")
    for _ in range(2):
        clock.now += REFRESH_SECONDS
        assert trade("L") == first


def test_rate_limit_headers_postpone_the_next_attempt(tmp_path):
    clock = Clock()
    get = Fake(Response(429, b"", {"Retry-After": "600"}), _ok())
    trade = TradeStatic(tmp_path, get, clock)
    assert trade("L") == [] and len(get.calls) == 1
    clock.now += 300
    assert trade("L") == [] and len(get.calls) == 1  # still inside Retry-After
    clock.now += 301
    assert len(trade("L")) == 120


def test_rate_limit_state_parsing():
    assert rate_limit_wait({"X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "8:10:0"}) == 10
    assert rate_limit_wait({"X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "1:10:45"}) == 45
    assert rate_limit_wait({"X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "1:10:0"}) == 0


def test_last_valid_catalog_survives_a_restart(tmp_path):
    TradeStatic(tmp_path, Fake(_ok()), Clock())("L")
    reborn = TradeStatic(tmp_path, Fake(), Clock())  # offline: no calls allowed
    assert len(reborn("L")) == 120


def test_trade_cache_syncs_before_replacing(tmp_path, monkeypatch):
    sync, replace = os.fsync, os.replace
    synced_sizes = []
    targets = []

    def record_sync(fd):
        synced_sizes.append(os.fstat(fd).st_size)
        sync(fd)

    def publish(source, target):
        assert synced_sizes == [Path(source).stat().st_size]
        replace(source, target)
        targets.append(target)

    monkeypatch.setattr(os, "fsync", record_sync)
    monkeypatch.setattr(os, "replace", publish)
    TradeStatic(tmp_path, Fake(_ok()), Clock())("L")
    assert targets == [tmp_path / "trade_static.json"]


def test_trade_writers_publish_complete_versions_from_distinct_temporaries(tmp_path, monkeypatch):
    old, first, second = (_static(n) for n in (120, 121, 122))
    TradeStatic(tmp_path, Fake(_ok(old)), Clock())("Old")
    writer_a = TradeStatic(tmp_path, Fake(_ok(first)), Clock())
    writer_b = TradeStatic(tmp_path, Fake(_ok(second)), Clock())
    replace = os.replace
    temporaries = []

    def read(league, expected):
        state = json.loads(writer_a.path.read_bytes())
        assert state["league"] == league and state["rows"] == money_arts(expected)
        assert TradeStatic(tmp_path, Fake(), Clock())(league) == state["rows"]

    def publish(source, target):
        source = Path(source)
        assert source.parent == target.parent
        assert source not in temporaries
        temporaries.append(source)
        read("Old", old)
        if len(temporaries) == 1:
            before = source.read_bytes()
            writer_b("Second")
            read("Second", second)
            assert source.read_bytes() == before
        replace(source, target)

    monkeypatch.setattr(os, "replace", publish)
    writer_a("First")
    read("First", first)
    assert len(temporaries) == 2 and list(tmp_path.iterdir()) == [writer_a.path]


@pytest.mark.usefixtures("feed_market_clock")
def test_refresh_publishes_money_arts_and_keeps_them_when_the_source_fails(tmp_path):
    from tests.test_price_feed import Market
    from truediv.price_feed import refresh

    rows = money_arts(_static())
    refresh(Market(), "auto", tmp_path, money_arts=lambda league: rows)
    catalog = json.loads((tmp_path / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["money_arts"] == rows
    refresh(Market(), "auto", tmp_path, money_arts=lambda league: [])
    assert json.loads((tmp_path / "catalog.json").read_text(encoding="utf-8"))["money_arts"] == rows


def test_cloudflare_block_is_visible_in_status_and_backs_off(tmp_path):
    from tests.test_price_feed import request
    from truediv.price_server import application
    from truediv.trade_static import FAILURE_BACKOFF_SECONDS

    clock = Clock()
    get = Fake(Response(403, b"", {"Server": "cloudflare"}), _ok())
    trade = TradeStatic(tmp_path, get, clock)
    assert trade("L") == []
    status = trade.status()
    assert status["last_result"] == "403" and status["entries"] == 0 and status["retry_after"]
    clock.now += 3600
    trade("L")
    assert len(get.calls) == 1  # do not retry on every feed cycle
    clock.now += FAILURE_BACKOFF_SECONDS
    assert len(trade("L")) == 120 and trade.status()["last_result"] == "200"
    code, headers, body = request(application(tmp_path, trade.status), "/status.json")
    assert code.startswith("200") and json.loads(body)["trade_static"]["entries"] == 120
    assert "rows" not in json.loads(body)["trade_static"]


def test_unexpected_payload_is_reported_by_error_type(tmp_path):
    trade = TradeStatic(tmp_path, Fake(Response(200, b"<html>challenge</html>", {})), Clock())
    assert trade("L") == [] and trade.status()["last_result"] == "JSONDecodeError"
