"""Compare the healthy same-league price flow with the recorded output of main."""

from datetime import UTC, datetime, timedelta
import io
import json
import os
from pathlib import Path
from urllib.error import HTTPError

from test_league import ALDUR, LeagueEngine, Response
from truediv import feed_http, quote_age
from truediv.community import CommunityQuote, MODE_COMMUNITY, MODE_NINJA
from truediv.confidence import map_confidence
from truediv.quotes import Stack, describe

FIXTURE = Path(__file__).with_name("fixtures") / "price_normal_main.json"
RESTART_FIXTURE = Path(__file__).with_name("fixtures") / "price_restart_main.json"
BASELINE = "f8b01d7"


def test_healthy_same_league_refresh_matches_main(tmp_path, monkeypatch):
    now = datetime(2026, 11, 27, 12, tzinfo=UTC)
    monkeypatch.setattr(quote_age, "now", lambda: now)
    monkeypatch.setattr("test_league.NOW", now)
    downloaded_at = now - timedelta(minutes=10)

    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "leagues": [{"id": ALDUR, "fetched_at": downloaded_at.isoformat()}]})
        at = downloaded_at.isoformat()
        values = {"exchange:chaos": 0.07, "exchange:junk": 0.5}
        if downloaded_at == now:
            values = {"exchange:chaos": 0.08, "exchange:junk": 0.45}
        if req.full_url.endswith("/catalog.json"):
            return Response({"schema_version": 1, "items": {key: {"id": key} for key in values}})
        assert req.full_url.endswith("prices.json?league=Runes+of+Aldur")
        return Response({"schema_version": 1, "status": "ok", "league": ALDUR, "fetched_at": at, "source": "poe.ninja",
                         "exalted_per_divine": 400, "quotes": {key: {
                             "item_id": key, "value_divine": value, "fetched_at": at, "low_divine": value * 0.9,
                             "high_divine": value * 1.1, "range_source": "ninja_confidence",
                         } for key, value in values.items()}})

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(False)
    pricing = engine.community.pricing
    names = {"unique:ring": "Fixture Ring"}
    engine.book.names = pricing.names = lambda: names
    pricing.set_quotes({"unique:ring": CommunityQuote(8.0, 25, None, None, None, False, True, 25),
                        "exchange:chaos": CommunityQuote(0.09, 12, 0.07, 0.10, 0.07, False, False)}, now)

    def read():
        out = {}
        fields = ("unit", "total", "source", "unpriced", "low", "high", "range_source", "reason")
        for mode in (MODE_NINJA, MODE_COMMUNITY):
            pricing.mode = mode
            bag = pricing.reprice({"chaos": Stack(3, 0.0), "junk": Stack(2, 0.0),
                                   "unique:Fixture Ring": Stack(1, 0.0), "exchange:divine": Stack(1, 0.0)})
            items = {}
            for key, stack in bag.items():
                row = describe(stack)
                items[key] = {field: row[field] for field in fields}
            out[mode] = {"items": items, "confidence": map_confidence(bag)}
        return out

    before = read()
    downloaded_at = now
    request = engine.prices.request()
    reply = engine.prices.tick(False)
    prices = engine.prices.status()
    result = {"base": BASELINE, "before": before, "after": read(), "request": request, "reply": reply, "prices": prices}
    serialized = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if target := os.environ.get("TRUEDIV_WRITE_MAIN_PRICE_FIXTURE"):
        Path(target).write_bytes(serialized.encode())
    else:
        expected = json.loads(FIXTURE.read_bytes())
        # The community quote for Chaos is 0.09 Div, above the saved highs of
        # 0.077 and 0.088 Div. Its three units still contribute 0.27 Div to loot.
        for phase, firm in (("before", 2.0), ("after", 1.9)):
            community = expected[phase][MODE_COMMUNITY]
            community["items"]["chaos"]["reason"] = "outside_range"
            community["items"]["unique:Fixture Ring"]["reason"] = "range_unknown"
            summary = community["confidence"]
            summary.update(level="approx", firm_divine=firm, firm_share=firm / summary["loot_divine"],
                           reasons=[{"code": "range_unknown", "count": 1}, {"code": "outside_range", "count": 1}])
        assert json.loads(serialized) == expected
    engine.store.close()


def test_restart_with_matching_304_preserves_price_and_marks_missing_bands(tmp_path, monkeypatch):
    now = datetime(2026, 11, 27, 12, tzinfo=UTC)
    at = now.isoformat()
    monkeypatch.setattr(quote_age, "now", lambda: now)
    monkeypatch.setattr("test_league.NOW", now)
    restarted = False
    requests = []
    prices = {
        "schema_version": 1, "league": ALDUR, "fetched_at": at, "source": "poe.ninja", "exalted_per_divine": 400,
        "quotes": {key: {"item_id": key, "value_divine": unit, "fetched_at": at}
                   for key, unit in {"exchange:chaos": 0.07, "exchange:junk": 0.5}.items()},
    }

    def transport(req, timeout):
        if req.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "leagues": [{"id": ALDUR, "fetched_at": at}]})
        if req.full_url.endswith("/catalog.json"):
            return Response({"schema_version": 1, "items": {key: {"id": key} for key in prices["quotes"]}})
        assert req.full_url.endswith("prices.json?league=Runes+of+Aldur")
        if restarted:
            requests.append(req.get_header("If-none-match"))
            raise HTTPError(req.full_url, 304, "Not Modified", {}, io.BytesIO())
        return Response(prices)

    monkeypatch.setattr(feed_http, "urlopen", transport)
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.prices.tick(False)
    engine.store.close()
    restarted = True
    engine = LeagueEngine(tmp_path, listed=False)
    request = engine.prices.request()
    reply = engine.prices.tick(False)
    assert requests == ['"v1"']
    bag = engine.community.pricing.reprice({"chaos": Stack(3, 0.0), "junk": Stack(2, 0.0)})
    result = {"base": BASELINE, "request": request, "reply": reply,
              "items": {key: describe(stack) for key, stack in bag.items()}, "confidence": map_confidence(bag),
              "prices": engine.prices.status()}
    engine.store.close()
    serialized = json.dumps(result, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    if target := os.environ.get("TRUEDIV_WRITE_MAIN_RESTART_FIXTURE"):
        Path(target).write_bytes(serialized.encode())
    else:
        expected = json.loads(RESTART_FIXTURE.read_bytes())
        for item in expected["items"].values():
            item.update(reason="range_unknown", price_reasons=["range_unknown"], firm_divine=0.0)
            for quote in item["quotes"]:
                quote["firm"] = False
        expected["confidence"].update(level="approx", firm_divine=0.0, firm_share=0.0,
                                      reasons=[{"code": "range_unknown", "count": 2}])
        assert json.loads(serialized) == expected
