import errno
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

from test_price_feed import Market, request
from test_price_server_resilience import Clock, run_collector
from truediv import price_server, price_storage, quote_age
from truediv.price_feed import refresh


@pytest.mark.parametrize(("failure", "selection", "expected"), [
    (503, "auto", ["First League", "Second"]),
    (None, "auto", ["First League", "Second"]),
    (503, "First League", ["First League"]),
])
def test_market_outage_stops_at_the_consecutive_league_threshold(tmp_path, monkeypatch, failure, selection, expected):
    clock = Clock(301)
    monkeypatch.setattr(quote_age, "now", clock.now)
    calls = []

    class Offline(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                return [{"id": name} for name in ("First League", "Second", "Third")], self.fetched
            calls.append((clock.seconds, params["league"], params["type"]))
            if failure is None:
                raise TimeoutError("synthetic timeout")
            raise HTTPError("https://example.com", failure, "synthetic outage", {}, None)

    status = run_collector(tmp_path, Offline(), clock, selection=selection)
    assert [(when, league) for when, league, kind in calls if kind == "Currency"] == [
        (when, league) for when in (0, 300) for league in expected
    ]
    assert status["last_cycle_ok"] is False
    assert status["consecutive_failures"] == 2
    assert list(status["league_errors"]) == expected


@pytest.mark.parametrize("middle", ["healthy", "empty", "404"])
def test_markets_with_a_response_break_the_outage_streak(tmp_path, monkeypatch, middle):
    monkeypatch.setattr(quote_age, "now", Clock(0).now)

    class Mixed(Market):
        def fetch(self, route, **params):
            if params["league"] in {"First League", "Third"}:
                raise HTTPError("https://example.com", 503, "synthetic outage", {}, None)
            if params["league"] == "Second":
                if middle == "404":
                    raise HTTPError("https://example.com", 404, "synthetic missing market", {}, None)
                if middle == "empty":
                    return {"items": [], "lines": []}, self.fetched
            return super().fetch(route, **params)

    result = refresh(Mixed(), "First League,Second,Third,Fourth", tmp_path)
    assert result.retry_error is None
    assert result.collected[-1] == "Fourth"


@pytest.mark.parametrize("response", ["empty", "html", "404"])
def test_unusable_scheduled_league_list_retries_in_five_minutes(tmp_path, monkeypatch, response):
    clock = Clock(3901)
    monkeypatch.setattr(quote_age, "now", clock.now)
    cycles = []

    class Garbled(Market):
        def fetch(self, route, **params):
            if route == "leagues" and params.get("retry", True):
                cycles.append(clock.seconds)
                if clock.seconds == 3600:
                    if response == "empty":
                        return [], self.fetched
                    if response == "404":
                        raise HTTPError("https://example.com", 404, "synthetic missing list", {}, None)
                    json.loads("<html>unavailable</html>")
            return super().fetch(route, **params)

    status = run_collector(tmp_path, Garbled(), clock)
    assert cycles == [0, 3600, 3900]
    assert status["last_cycle_ok"] is True


@pytest.mark.parametrize("failure", ["code", "disk"])
def test_failed_cycle_ignores_probe_triggers_while_backing_off(tmp_path, monkeypatch, failure):
    clock = Clock(2101)
    monkeypatch.setattr(quote_age, "now", clock.now)
    cycles = []
    later_league = []
    write_atomic = price_storage.write_atomic

    def write(path, data):
        if failure == "disk" and clock.seconds >= 600:
            raise OSError(errno.ENOSPC, "synthetic full volume")
        write_atomic(path, data)

    monkeypatch.setattr(price_storage, "write_atomic", write)

    class Launch(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                ids = ["First League", "Standard"]
                if clock.seconds >= 400:
                    ids.extend(["New League", "Later League"])
                if clock.seconds >= 1100:
                    ids.append("Probe Only")
                return [{"id": name} for name in ids], self.fetched
            if params["type"] == "Currency":
                if params["league"] == "First League":
                    cycles.append(clock.seconds)
                if params["league"] == "New League" and failure == "code":
                    raise AttributeError("synthetic local bug")
                if params["league"] == "Later League":
                    later_league.append(clock.seconds)
            return super().fetch(route, **params)

    status = run_collector(tmp_path, Launch(), clock)
    assert cycles == [0, 600, 900, 1500]
    assert status["last_cycle_ok"] is False
    assert status["consecutive_failures"] == 3
    if failure == "code":
        assert later_league == [600, 900, 1500]
        assert status["league_errors"]["New League"]["error"] == "AttributeError"
        assert request(price_server.application(tmp_path), "/prices.json", query="league=Later+League")[0] == "200 OK"


@pytest.mark.parametrize("selection", ["auto", "Standard"])
def test_unreadable_index_preserves_grace_and_returns_503(tmp_path, monkeypatch, selection):
    clock = Clock(0)
    monkeypatch.setattr(quote_age, "now", clock.now)
    source = Market()
    refresh(source, "auto", tmp_path)
    listed = [{"id": "Standard", "name": "Standard"}]
    clock.seconds = 3600
    refresh(source, "auto", tmp_path, listed=listed)
    index = tmp_path / "leagues.json"
    before = index.read_bytes()
    assert json.loads(before)["leagues"][1]["missing_since"] == clock.now().isoformat()
    read_bytes = Path.read_bytes
    fail_next_index_read = True

    def unavailable(path):
        nonlocal fail_next_index_read
        if path == index and fail_next_index_read:
            fail_next_index_read = False
            raise OSError(errno.EIO, "synthetic index read error")
        return read_bytes(path)

    clock.seconds += 3600
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", unavailable)
        with pytest.raises(OSError) as error:
            refresh(source, selection, tmp_path, listed=listed)
        assert error.value.errno == errno.EIO
        app = price_server.application(tmp_path)
        for route, query in [("/prices.json", "league=First+League"), ("/leagues.json", "")]:
            fail_next_index_read = True
            status, headers, _ = request(app, route, query=query)
            assert status == "503 Service Unavailable"
            assert headers["Cache-Control"] == "no-store"
    assert index.read_bytes() == before
    assert request(app, "/prices.json", query="league=First+League")[0] == "200 OK"


@pytest.mark.parametrize(("payload", "cache"), [
    (b'{"leagues":[', "no-store"),
    (b'{"leagues":{}}', "no-store"),
    (b'{"leagues":[{"name":"missing id"}]}', "no-store"),
    (b'{"leagues":[]}', "public, max-age=300"),
])
def test_only_malformed_empty_league_indexes_bypass_cache(tmp_path, payload, cache):
    (tmp_path / "leagues.json").write_bytes(payload)
    status, headers, body = request(price_server.application(tmp_path), "/leagues.json")
    assert status == "200 OK"
    assert headers["Cache-Control"] == cache
    assert json.loads(body)["leagues"] == []


def test_listed_ids_stays_bounded_in_source_order(tmp_path):
    listed = [{"id": f"League {i}", "name": f"League {i}"} for i in range(54)]
    refresh(Market(), "auto", tmp_path, listed=listed)
    index = json.loads((tmp_path / "leagues.json").read_bytes())
    assert index["schema_version"] == 1
    assert index["listed_ids"] == [row["id"] for row in listed[:50]]
