from datetime import UTC, datetime, timedelta
from http.client import BadStatusLine, HTTPException, LineTooLong
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import logging
from threading import Event, Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from test_price_feed import Market, request
from truediv import price_feed, price_server, quote_age, trade_static
from truediv.extra_catalog import repoe_uniques
from truediv.price_feed import PoeNinja, refresh


class Clock:
    def __init__(self, deadline):
        self.seconds = 0
        self.deadline = deadline

    def monotonic(self):
        return self.seconds

    def now(self):
        return datetime(2026, 11, 27, 12, tzinfo=UTC) + timedelta(seconds=self.seconds)

    def wait(self, seconds):
        self.seconds += seconds
        return self.seconds >= self.deadline


def run_collector(directory, market, clock, *, selection="auto", interval=3600):
    collector = price_server.Collector(interval, clock=clock.monotonic, now=clock.now)
    probe = None
    if selection == "auto":
        probe = lambda: price_server.probe_leagues(market, directory)
    collector.run(
        lambda listed: refresh(market, selection, directory, listed=listed),
        clock.wait,
        probe,
    )
    return collector.status()


@pytest.mark.parametrize("exception", [BadStatusLine, LineTooLong, HTTPException, AttributeError])
def test_source_exception_is_logged_and_the_next_cycle_collects(tmp_path, monkeypatch, caplog, exception):
    clock = Clock(301)
    monkeypatch.setattr(quote_age, "now", clock.now)
    attempts = []

    class FlakyMarket(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                attempts.append(clock.seconds)
                if len(attempts) == 1:
                    raise exception("synthetic response failure")
            return super().fetch(route, **params)

    status = run_collector(tmp_path, FlakyMarket(), clock)
    assert attempts == [0, 300]
    assert request(price_server.application(tmp_path), "/prices.json", query="league=First+League")[0] == "200 OK"
    assert any(record.exc_info and record.exc_info[0] is exception for record in caplog.records)
    assert status == {
        "last_cycle_started": "2026-11-27T12:05:00+00:00",
        "last_cycle_finished": "2026-11-27T12:05:00+00:00",
        "last_cycle_ok": True,
        "consecutive_failures": 0,
        "league_errors": {},
        "max_response_bytes": None,
    }


def test_health_is_503_after_the_collector_thread_exits(tmp_path):
    stop = Event()
    worker = Thread(target=stop.wait)
    app = price_server.application(tmp_path, collector_alive=worker.is_alive)
    worker.start()
    try:
        assert request(app, "/health")[0] == "200 OK"
        assert json.loads(request(app, "/status.json")[2])["collector_alive"] is True
    finally:
        stop.set()
        worker.join()
    assert request(app, "/health")[0] == "503 Service Unavailable"
    assert request(app, "/health", method="HEAD")[2] == b""
    assert json.loads(request(app, "/status.json")[2])["collector_alive"] is False


def test_failed_cycle_is_visible_in_status_while_health_stays_up(tmp_path, monkeypatch):
    clock = Clock(1)
    monkeypatch.setattr(quote_age, "now", clock.now)

    class OfflineMarket(Market):
        def fetch(self, route, **params):
            raise OSError("synthetic outage")

    status = run_collector(tmp_path, OfflineMarket(), clock)
    app = price_server.application(tmp_path, collector_alive=lambda: True, cycle_status=lambda: status)
    assert request(app, "/health")[0] == "200 OK"
    assert json.loads(request(app, "/status.json")[2]) == {
        "collector_alive": True,
        "last_cycle_started": "2026-11-27T12:00:00+00:00",
        "last_cycle_finished": "2026-11-27T12:00:00+00:00",
        "last_cycle_ok": False,
        "consecutive_failures": 1,
        "league_errors": {},
        "max_response_bytes": None,
    }


def test_oversized_ninja_body_keeps_last_good_snapshot_and_marks_cycle_failed(tmp_path, monkeypatch):
    clock = Clock(1)
    monkeypatch.setattr(quote_age, "now", clock.now)
    monkeypatch.setattr(price_feed.time, "sleep", lambda _seconds: None)
    max_bytes = 2048
    monkeypatch.setattr(price_feed, "MAX_RESPONSE_BYTES", max_bytes, raising=False)
    market = Market()
    refresh(market, "Standard", tmp_path)
    snapshot = tmp_path / "leagues" / f"{price_feed.league_key('Standard')}.json"
    previous = snapshot.read_bytes()
    large_reads = []

    class LargeResponse(io.BytesIO):
        def read(self, size=-1):
            large_reads.append(size)
            return super().read(size)

    def upstream(request, *, timeout):
        from urllib.parse import parse_qs, urlsplit

        category = parse_qs(urlsplit(request.full_url).query)["type"][0]
        payload, _ = market.fetch("", type=category)
        raw = json.dumps(payload).encode()
        response = LargeResponse(raw.ljust(max_bytes + 1)) if category == "UniqueAccessories" else io.BytesIO(raw)
        response.headers = {}
        return response

    monkeypatch.setattr(price_feed, "urlopen", upstream)
    status = run_collector(tmp_path, PoeNinja("Test/example.com"), clock, selection="Standard")
    assert large_reads == [max_bytes + 1]
    assert snapshot.read_bytes() == previous
    assert status["last_cycle_ok"] is False
    assert "Standard" in status["league_errors"]


def test_cycle_reports_only_largest_ninja_body_in_log_and_status(tmp_path, monkeypatch, caplog):
    clock = Clock(301)
    market = Market()
    monkeypatch.setattr(quote_age, "now", clock.now)
    monkeypatch.setattr(price_feed.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(price_feed, "MAX_RESPONSE_BYTES", 1024)
    caplog.set_level(logging.INFO)

    def upstream(request, *, timeout):
        category = parse_qs(urlsplit(request.full_url).query)["type"][0]
        payload, _ = market.fetch("", type=category)
        raw = json.dumps({**payload, "fixture": "body-must-stay-private"}).encode()
        if clock.seconds == 0 and category == "UniqueAccessories":
            raw = raw.ljust(2048)
        if clock.seconds > 0 and category == "Currency":
            raw = raw.ljust(512)
        response = io.BytesIO(raw)
        response.headers = {"Content-Length": str(len(raw))}
        return response

    monkeypatch.setattr(price_feed, "urlopen", upstream)
    collector = price_server.Collector(3600, clock=clock.monotonic, now=clock.now)
    source = PoeNinja("synthetic", observe_body_size=collector.observe_body_size)
    app = price_server.application(tmp_path, collector_alive=lambda: True, cycle_status=collector.status)
    statuses = []

    def wait(seconds):
        code, _, body = request(app, "/status.json")
        assert code == "200 OK"
        statuses.append(json.loads(body))
        return clock.wait(seconds)

    collector.run(lambda listed: refresh(source, "Standard", tmp_path, listed=listed), wait)
    assert [status.get("max_response_bytes") for status in statuses] == [1025, 512]
    assert statuses[0]["league_errors"]["Standard"]["error"] == "ResponseTooLarge"
    assert statuses[1]["league_errors"] == {}
    records = [record.getMessage() for record in caplog.records
               if record.levelno == logging.INFO and "Maior resposta do poe.ninja" in record.getMessage()]
    assert records == [
        "Maior resposta do poe.ninja | bytes=1025 | categoria=UniqueAccessories",
        "Maior resposta do poe.ninja | bytes=512 | categoria=Currency",
    ]
    assert "body-must-stay-private" not in caplog.text


@pytest.mark.parametrize("exception", [BadStatusLine, LineTooLong, HTTPException])
@pytest.mark.parametrize("transport", [price_feed, trade_static])
def test_market_transports_retry_malformed_http_before_returning_data(monkeypatch, exception, transport):
    attempts = []

    def upstream(*args, **kwargs):
        attempts.append(True)
        if len(attempts) < 3:
            raise exception("synthetic response failure")
        response = io.BytesIO(b"[{\"id\": \"Standard\"}]")
        response.status, response.headers = 200, {}
        return response

    monkeypatch.setattr(transport, "urlopen", upstream)
    monkeypatch.setattr(transport, "time", SimpleNamespace(sleep=lambda _: None))
    if transport is price_feed:
        assert PoeNinja("synthetic").leagues() == [{"id": "Standard", "name": "Standard"}]
    else:
        assert json.loads(trade_static.http_get("https://example.com", {}).body) == [{"id": "Standard"}]
    assert len(attempts) == 3


@pytest.mark.parametrize("status", [302, 503])
def test_a_probe_makes_one_http_attempt_on_redirect_or_failure(tmp_path, monkeypatch, status):
    attempts = []

    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            attempts.append(self.path)
            self.send_response(status if self.path == "/leagues" else 200)
            self.send_header("Location", "/redirected")
            self.end_headers()
            if self.path == "/redirected":
                self.wfile.write(b'[{"id": "Standard"}]')

    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setattr(price_feed, "time", SimpleNamespace(sleep=lambda _: None))
    with HTTPServer(("127.0.0.1", 0), Upstream) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        monkeypatch.setattr(price_feed, "_ROOT", f"http://127.0.0.1:{server.server_port}")
        try:
            with pytest.raises(HTTPError) as error:
                price_server.probe_leagues(PoeNinja("synthetic"), tmp_path)
            assert error.value.code == status
        finally:
            server.shutdown()
            worker.join()
    assert attempts == ["/leagues"]


def test_failed_cycles_back_off_up_to_the_interval_and_reset_after_success(tmp_path, monkeypatch):
    clock = Clock(6001)
    monkeypatch.setattr(quote_age, "now", clock.now)
    attempts = []

    class FlakyMarket(Market):
        def fetch(self, route, **params):
            if route == "leagues" and params.get("retry", True):
                attempts.append(clock.seconds)
                if len(attempts) in {1, 2, 3, 4, 6}:
                    raise HTTPError("https://example.com", 503, "synthetic outage", {}, None)
            return super().fetch(route, **params)

    status = run_collector(tmp_path, FlakyMarket(), clock, interval=1200)
    assert attempts == [0, 300, 900, 2100, 3300, 4500, 4800, 6000]
    assert status["last_cycle_ok"] is True
    assert status["consecutive_failures"] == 0


@pytest.mark.parametrize(("retry_after", "expected"), [
    ("900", 900), ("Fri, 27 Nov 2026 12:15:00 GMT", 900), ("99999", 1200), ("60", 300), ("bad", 300),
])
def test_429_honours_retry_after_and_suspends_upstream_requests(tmp_path, monkeypatch, retry_after, expected):
    clock = Clock(expected + 1)
    monkeypatch.setattr(quote_age, "now", clock.now)
    attempts = []

    class LimitedMarket(Market):
        def fetch(self, route, **params):
            attempts.append((clock.seconds, route))
            if len(attempts) == 2:
                raise HTTPError("https://example.com", 429, "synthetic limit", {"Retry-After": retry_after}, None)
            return super().fetch(route, **params)

    status = run_collector(tmp_path, LimitedMarket(), clock, interval=1200)
    assert attempts[:3] == [(0, "leagues"), (0, "exchange/current/overview"), (expected, "leagues")]
    assert status["last_cycle_ok"] is True


def test_rate_limited_probe_resumes_after_retry_after(tmp_path, monkeypatch):
    clock = Clock(1801)
    monkeypatch.setattr(quote_age, "now", clock.now)
    attempts = []

    class LimitedProbe(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                attempts.append(clock.seconds)
                if clock.seconds == 300:
                    raise HTTPError("https://example.com", 429, "synthetic limit", {"Retry-After": "900"}, None)
            return super().fetch(route, **params)

    run_collector(tmp_path, LimitedProbe(), clock)
    assert attempts == [0, 300, 1200, 1500, 1800]


@pytest.mark.parametrize(("change", "expected"), [
    ("new", [0, 600, 4200, 7800]), ("flagged_waiting", [0, 3600, 7200]),
    ("unchanged", [0, 3600, 7200]), ("still_waiting", [0, 3600, 7200]),
])
def test_probes_collect_only_when_the_league_list_has_news(tmp_path, monkeypatch, change, expected):
    clock = Clock(10800)
    monkeypatch.setattr(quote_age, "now", clock.now)
    league_requests, cycles = [], []

    class LaunchMarket(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                league_requests.append(clock.seconds)
                name = "New League" if clock.seconds >= 600 and change == "new" else "First League"
                return [{"id": name, "hasData": True} if change == "flagged_waiting" else {"id": name}], self.fetched
            if params["type"] == "Currency":
                cycles.append(clock.seconds)
            if change in {"flagged_waiting", "still_waiting"}:
                return {"items": [], "lines": []}, self.fetched
            return super().fetch(route, **params)

    run_collector(tmp_path, LaunchMarket(), clock)
    assert league_requests == list(range(0, 10800, 300))
    assert cycles == expected
    if change == "new":
        assert request(price_server.application(tmp_path), "/prices.json", query="league=New+League")[0] == "200 OK"


def test_missing_league_keeps_its_snapshot_through_grace_even_after_restart(tmp_path, monkeypatch):
    clock = Clock(0)
    monkeypatch.setattr(quote_age, "now", clock.now)
    app = price_server.application(tmp_path)

    class LeagueList(Market):
        ids = ["First League", "Standard"]

        def fetch(self, route, **params):
            if route == "leagues":
                return [{"id": name} for name in self.ids], self.fetched
            return super().fetch(route, **params)

    refresh(LeagueList(), "auto", tmp_path)
    first = request(app, "/prices.json", query="league=First+League")
    source = LeagueList()
    source.ids = ["Standard"]
    clock.seconds = 3600
    refresh(source, "auto", tmp_path)
    assert request(app, "/prices.json", query="league=First+League") == first
    initial_index = request(app, "/leagues.json")
    assert {row["id"] for row in json.loads(initial_index[2])["leagues"]} == {"First League", "Standard"}
    restarted_source = LeagueList()
    clock.seconds += 24 * 3600
    restarted_source.ids = []
    with pytest.raises(ValueError, match="ligas"):
        refresh(restarted_source, "auto", tmp_path)
    assert request(app, "/leagues.json") == initial_index

    restarted_source.ids = ["New League"]
    refresh(restarted_source, "auto", tmp_path)
    assert request(app, "/prices.json", query="league=First+League") == first

    restarted_source.ids = ["New League", "Standard"]
    refresh(restarted_source, "auto", tmp_path)
    assert request(app, "/prices.json", query="league=First+League")[0] == "404 Not Found"


@pytest.mark.parametrize("invalid", [None, {"id": "Currency", "entries": [None]}])
def test_trade_static_rejects_malformed_rows_without_crashing(invalid):
    with pytest.raises(ValueError):
        trade_static.money_arts({"result": [invalid]})


def test_repoe_keeps_valid_uniques_when_other_rows_have_invalid_shapes():
    rows = {
        "invalid": 1,
        "malformed_art": {"name": "Broken", "visual_identity": "invalid"},
        "good": {"name": "Example", "visual_identity": {"dds_file": "Art/Example.dds"},
                 "inventory_width": 1, "inventory_height": 1},
    }
    assert [row["id"] for row in repoe_uniques(rows, set())] == ["unique:Example"]
