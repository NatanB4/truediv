import json
import os
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode

import pytest
import waitress

from test_price_feed import Market, request
from test_price_server_resilience import Clock, run_collector
from truediv import price_server, quote_age
from truediv.price_feed import RefreshResult


@pytest.mark.parametrize(("code", "appearance", "category", "expected"), [
    (404, 400, None, 600),
    (503, 400, None, 600),
    (503, 5000, "UniqueWeapons", 5100),
])
def test_local_failure_keeps_the_probe_running(tmp_path, monkeypatch, code, appearance, category, expected):
    clock = Clock(10800)
    monkeypatch.setattr(quote_age, "now", clock.now)
    cycles, launches = [], []

    class LocalFailure(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                ids = ["Event League", "Standard"]
                if clock.seconds >= appearance:
                    ids.append("New League")
                return [{"id": league} for league in ids], self.fetched
            league, kind = params["league"], params["type"]
            if kind == "Currency":
                if league == "Event League":
                    cycles.append(clock.seconds)
                if league == "New League":
                    launches.append(clock.seconds)
            if league == "Event League" and (category is None or category == kind):
                raise HTTPError("https://example.com", code, "private detail", {}, None)
            return super().fetch(route, **params)

    status = run_collector(tmp_path, LocalFailure(), clock)
    assert cycles == ([0, 600, 4200, 7800] if appearance == 400 else [0, 3600, 5100, 8700])
    assert launches[0] == expected
    app = price_server.application(tmp_path, collector_alive=lambda: True, cycle_status=lambda: status)
    found = json.loads(request(app, "/status.json")[2])
    assert found["last_cycle_ok"] and found["consecutive_failures"] == 0
    assert found["league_errors"]["Event League"]["categories"][category or "Currency"] == f"HTTP {code}"
    assert "private detail" not in json.dumps(found)


@pytest.mark.parametrize("invalid", [
    b'{"leagues":[', b'{"leagues":null}', b'{"leagues":[{"name":"missing id"}]}', b'[]',
    b'{"leagues":[null, {"id":" auto "}, {"id":"Only on disk","name":"Only on disk"}]}',
    b'\xff',
])
def test_corrupt_index_is_logged_and_repaired(tmp_path, monkeypatch, caplog, invalid):
    clock = Clock(1)
    monkeypatch.setattr(quote_age, "now", clock.now)
    index = tmp_path / "leagues.json"
    index.write_bytes(invalid)
    assert price_server.probe_leagues(Market(), tmp_path)
    status = run_collector(tmp_path, Market(), clock)
    assert status["last_cycle_ok"] is True
    found = json.loads(index.read_bytes())
    assert found["schema_version"] == 1
    assert [row["id"] for row in found["leagues"]] == ["First League", "Standard", *(
        ["Only on disk"] if b"Only on disk" in invalid else []
    )]
    assert "leagues.json" in caplog.text


def test_rotation_drops_capped_leagues_without_triggering_early_collection(tmp_path, monkeypatch):
    clock = Clock(3601)
    monkeypatch.setattr(quote_age, "now", clock.now)
    ids = [f"League {i}" for i in range(10)]
    full_lists = []

    class Rotating(Market):
        def fetch(self, route, **params):
            if route == "leagues":
                if params.get("retry", True):
                    full_lists.append(clock.seconds)
                offset = (clock.seconds // 300) % len(ids)
                return [{"id": league} for league in ids[offset:] + ids[:offset]], self.fetched
            return super().fetch(route, **params)

    status = run_collector(tmp_path, Rotating(), clock)
    assert full_lists == [0, 3600]
    assert status["last_cycle_ok"] is True
    app = price_server.application(tmp_path)
    rows = json.loads(request(app, "/leagues.json")[2])["leagues"]
    assert [row["id"] for row in rows] == ids[2:]
    assert all("missing_since" not in row for row in rows)
    assert request(app, "/prices.json", query=urlencode({"league": ids[0]}))[0] == "404 Not Found"


@pytest.mark.parametrize("mode", ["base_exception", "unexpected_return"])
def test_unexpected_worker_exit_fails_the_process(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRUEDIV_LEAGUE", "auto")
    monkeypatch.delenv("TRUEDIV_COMMUNITY_SALT", raising=False)
    result = subprocess.run([sys.executable, "-c", """
import sys
import threading
import waitress
from truediv import price_server

class Server:
    def run(self):
        for worker in threading.enumerate():
            if worker.daemon:
                worker.join()

    def close(self):
        pass

def fail(*args, **kwargs):
    if sys.argv[1] == "base_exception":
        raise BaseException("synthetic worker failure")

waitress.create_server = lambda *args, **kwargs: Server()
price_server.Collector.run = fail
price_server.main()
""", mode], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert result.returncode == 1
    assert "Thread de coleta encerrou inesperadamente" in result.stderr.decode("utf-8")
    if mode == "base_exception":
        assert b"synthetic worker failure" in result.stderr


def test_whitespace_grace_uses_default(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUEDIV_LEAGUE_GRACE_SECONDS", " \t ")
    monkeypatch.setenv("TRUEDIV_REFRESH_SECONDS", "3600")
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TRUEDIV_COMMUNITY_SALT", raising=False)
    monkeypatch.setattr(waitress, "create_server", lambda *args, **kwargs: pytest.exit("valid config"))
    with pytest.raises(pytest.exit.Exception, match="valid config"):
        price_server.main()


def test_grace_shorter_than_interval_fails_at_boot(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUEDIV_LEAGUE_GRACE_SECONDS", "3599")
    monkeypatch.setenv("TRUEDIV_REFRESH_SECONDS", "3600")
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(waitress, "create_server", lambda *args, **kwargs: pytest.fail("server started"))
    with pytest.raises(SystemExit, match="TRUEDIV_LEAGUE_GRACE_SECONDS.*TRUEDIV_REFRESH_SECONDS"):
        price_server.main()


def test_probe_outage_logs_one_trace_until_the_source_recovers(caplog):
    clock = Clock(1501)
    collector = price_server.Collector(3600, clock=clock.monotonic, now=clock.now)

    def probe():
        if clock.seconds != 900:
            raise OSError("synthetic probe outage")

    result = RefreshResult("L", None, 0, 0, None, False)
    collector.run(lambda _: result, clock.wait, probe)
    failures = [record for record in caplog.records if "Sondagem de ligas falhou" in record.message]
    assert [bool(record.exc_info) for record in failures] == [True, False, True, False]
