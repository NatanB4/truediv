import io
import json
import logging
import shutil
import socket
import sqlite3
from threading import Thread
from urllib.request import Request, urlopen

import pytest
from waitress import create_server

from truediv import community_prices as cp
from truediv.price_feed import league_key
from truediv.price_server import SERVER_OPTIONS, application

LEAGUE = "Runes of Aldur"
SALT = "s" * 40
INSTALLS = [f"{n:08x}-1111-4111-8111-111111111111" for n in range(40)]
ITEMS = ["exchange:divine", "exchange:chaos", "exchange:exalted", "unique:inscribed-ultimatum",
         "exchange:a", "exchange:b", "exchange:c", "exchange:d"]


def net(n):
    """A distinct public origin per honest voter (documentation range, never routed)."""
    return f"198.51.100.{n}"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def feed(tmp_path):
    (tmp_path / "leagues").mkdir()
    (tmp_path / "catalog.json").write_text(json.dumps({"items": {i: {"name": i} for i in ITEMS}}))
    quotes = {
        "a": {"item_id": "exchange:divine", "variant": None, "corrupted": False, "value_divine": 1.0},
        "b": {"item_id": "exchange:chaos", "variant": None, "corrupted": False, "value_divine": 10.0},
        "c": {"item_id": "exchange:chaos", "variant": "x", "corrupted": True, "value_divine": 99.0},
        "d": {"item_id": "exchange:exalted", "variant": None, "corrupted": False, "value_divine": 0.01},
    }
    (tmp_path / "leagues" / f"{league_key(LEAGUE)}.json").write_text(json.dumps(
        {"league": LEAGUE, "fetched_at": "2026-11-25T00:00:00+00:00", "quotes": quotes}))
    clock = Clock()
    service = cp.CommunityPrices(tmp_path, SALT, clock=clock)
    yield service, clock, tmp_path
    service.store.close()


def call(app, method, path, *, body=None, query="", ip="203.0.113.1", forwarded=None, etag=None):
    result = []
    raw = json.dumps(body).encode() if isinstance(body, dict) else (body or b"")
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "REMOTE_ADDR": ip,
               "CONTENT_LENGTH": str(len(raw)) if raw else "", "wsgi.input": io.BytesIO(raw)}
    if forwarded is not None:
        environ["HTTP_X_FORWARDED_FOR"] = forwarded
    if etag:
        environ["HTTP_IF_NONE_MATCH"] = etag
    out = b"".join(app(environ, lambda status, hdrs: result.extend((status, dict(hdrs)))))
    return result[0], result[1], out


def vote(install=INSTALLS[0], item="exchange:chaos", price=10.0, **extra):
    return {"install_id": install, "league": LEAGUE, "item_id": item, "price_divine": price,
            "kind": "sold", **extra}


def post(app, body, **kwargs):
    return call(app, "POST", "/community/v1/votes", body=body, **kwargs)


def prices(app, **kwargs):
    status, headers, body = call(app, "GET", "/community/v1/prices.json", query="league=Runes+of+Aldur", **kwargs)
    return status, headers, json.loads(body) if body else None


def items(app):
    return prices(app)[2]["items"]


def honest(app, count, item="exchange:chaos", price=10.0, start=0):
    for n in range(start, start + count):
        assert post(app, vote(install=INSTALLS[n], item=item, price=price), ip=net(n))[0].startswith("202")


@pytest.mark.parametrize("body", [
    vote(install="not-a-uuid"),
    vote(install="00000000-1111-1111-8111-111111111111"),  # v1, not v4
    vote(item="unknown"),
    vote(item="exchange:divine"),  # the unit of account
    {**vote(), "league": "Other League"},
    vote(price=0), vote(price=-1), vote(price=100_001), vote(price=True), vote(price="10"),
    {**vote(), "kind": "guess"},
    vote(extra="field"),
    {k: v for k, v in vote().items() if k != "kind"},
    b'{"install_id": "x", "price_divine": NaN}',
    b"not json", b"[]",
    vote(item="x" * 1100),  # body over 1 KB
])
def test_rejects_invalid_votes_with_generic_message(feed, body):
    status, _, out = post(feed[0], body)
    assert status.startswith("400")
    assert json.loads(out) == {"error": "pedido inválido"}


def test_accepts_vote_and_stores_only_hashes(feed):
    service, _, directory = feed
    status, _, out = post(service, vote(install=INSTALLS[0].upper()), ip="203.0.113.77")
    assert status.startswith("202") and json.loads(out) == {"ok": True}
    rows = sqlite3.connect(directory / "community.sqlite3").execute("SELECT * FROM votes").fetchall()
    assert len(rows) == 1
    flat = json.dumps(rows)
    assert INSTALLS[0] not in flat and "203.0.113" not in flat


def test_audit_scenario_one_ip_with_invented_installs_decides_nothing(feed):
    """F7: one IP, 5 random UUIDs. The Divine is refused, and any other item gets a single voice."""
    service = feed[0]
    for n in range(5):
        assert post(service, vote(install=INSTALLS[n], item="exchange:divine", price=2.0))[0].startswith("400")
        assert post(service, vote(install=INSTALLS[n], price=14.0))[0].startswith("202")
    assert items(service) == {}
    honest(service, 4, price=10.0, start=10)  # four honest networks + the attacker = quorum; the attacker is trimmed
    row = items(service)["exchange:chaos"]
    assert row["community_divine"] == 10.0 and row["votes"] == 5 and row["networks"] == 5


def test_one_network_presents_few_installs_per_day(feed):
    service, clock, _ = feed
    for n in range(cp.NETWORK_INSTALLS_DAY):
        assert post(service, vote(install=INSTALLS[n]))[0].startswith("202")
    assert post(service, vote(install=INSTALLS[0], price=11.0))[0].startswith("202")  # a known install still revises
    status, headers, _ = post(service, vote(install=INSTALLS[30]))
    assert status.startswith("429") and int(headers["Retry-After"]) > 0
    clock.now += cp.DAY + 1
    assert post(service, vote(install=INSTALLS[30]))[0].startswith("202")


def test_same_ip_across_days_stays_one_voice(feed):
    service, clock, _ = feed
    for n in range(cp.MIN_VOICES + 2):
        assert post(service, vote(install=INSTALLS[n], price=14.0))[0].startswith("202")
        clock.now += cp.DAY + 1  # new day, new invented install, same network
    assert items(service) == {}


def test_spoofed_forwarded_prefix_does_not_create_voices(feed):
    """Behind one trusted proxy only the rightmost entry counts; whatever the client writes before it is ignored."""
    service = cp.CommunityPrices(feed[2], SALT, proxy_hops=1, clock=feed[1])
    for n in range(cp.NETWORK_INSTALLS_DAY):
        forged = f"203.0.113.{n}, 192.0.2.{n}"
        status = post(service, vote(install=INSTALLS[n], price=14.0), ip="10.0.0.1",
                      forwarded=f"{forged}, 198.51.100.200")[0]
        assert status.startswith("202")
    assert items(service) == {}
    for n in range(10, 14):  # honest players behind the same proxy, each with its own origin
        status = post(service, vote(install=INSTALLS[n], price=10.0), ip="10.0.0.1", forwarded=f"198.51.100.{n}")[0]
        assert status.startswith("202")
    assert items(service)["exchange:chaos"]["community_divine"] == 10.0
    service.store.close()


def test_forwarded_header_reaches_the_app_through_waitress(feed):
    """Loopback only, with the production server options: waitress 3 drops X-Forwarded-For by default."""
    service = cp.CommunityPrices(feed[2], SALT, proxy_hops=1, clock=feed[1])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = create_server(application(feed[2], community=service), host="127.0.0.1", port=port, **SERVER_OPTIONS)
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for n in range(cp.MIN_VOICES):
            body = json.dumps(vote(install=INSTALLS[n], price=10.0)).encode()
            request = Request(f"http://127.0.0.1:{port}/community/v1/votes", data=body, method="POST", headers={
                "Content-Type": "application/json", "X-Forwarded-For": f"203.0.113.9, 198.51.100.{n}"})
            with urlopen(request, timeout=5) as response:
                assert response.status == 202
    finally:
        server.close()
        thread.join(timeout=5)
    assert items(service)["exchange:chaos"]["networks"] == cp.MIN_VOICES  # five origins, not the loopback
    service.store.close()


def test_ipv6_hosts_in_the_same_64_are_one_network(feed):
    service = feed[0]
    for n in range(cp.NETWORK_INSTALLS_DAY):
        assert post(service, vote(install=INSTALLS[n], price=12.0), ip=f"2001:db8:1:2::{n + 1}")[0].startswith("202")
    assert items(service) == {}
    for n in range(10, 15):
        assert post(service, vote(install=INSTALLS[n], price=12.0), ip=f"2001:db8:1:{n}::1")[0].startswith("202")
    assert items(service)["exchange:chaos"]["networks"] == 6


def test_unusable_origin_gets_no_voice(feed, caplog):
    service, _, directory = feed
    with caplog.at_level(logging.WARNING):
        for ip in ("", "not-an-ip"):
            status, _, out = post(service, vote(), ip=ip)
            assert status.startswith("503") and json.loads(out) == {"error": "indisponível"}
    assert "TRUEDIV_PROXY_HOPS" in caplog.text
    assert sqlite3.connect(directory / "community.sqlite3").execute("SELECT COUNT(*) FROM votes").fetchone()[0] == 0


def test_honest_quorum_publishes_trimmed_median(feed):
    service = feed[0]
    honest(service, 4, price=9.0)
    assert items(service) == {}  # 4 networks: below the quorum
    honest(service, 3, price=11.0, start=4)
    row = items(service)["exchange:chaos"]
    assert row == {"community_divine": 9.0, "votes": 7, "networks": 7, "low": 9.0, "high": 11.0,
                   "ninja_divine": 10.0, "clamped": False, "only_source": False}


def test_extreme_minority_cannot_move_honest_majority(feed):
    service = feed[0]
    honest(service, 6, price=10.0)
    honest(service, 2, price=14.9, start=6)  # inside the band, at the edge
    honest(service, 3, price=1000.0, start=8)  # outside the band: dropped
    row = items(service)["exchange:chaos"]
    assert row["community_divine"] == 10.0 and row["votes"] == 8 and row["clamped"]


def test_out_of_band_votes_do_not_count_toward_quorum(feed):
    service = feed[0]
    honest(service, 4, price=10.0)
    honest(service, 5, price=100.0, start=4)
    assert items(service) == {}


def test_only_source_needs_stricter_quorum_cap_and_consensus(feed):
    service, clock, _ = feed
    item = "unique:inscribed-ultimatum"
    for n in range(cp.NETWORK_INSTALLS_DAY):  # one IP with invented installs at the absurd value
        post(service, vote(install=INSTALLS[n], item=item, price=100_000.0))
    honest(service, cp.ONLY_SOURCE_MIN_VOICES, item=item, price=100_000.0, start=10)  # many networks, over the cap
    assert items(service) == {}
    honest(service, cp.ONLY_SOURCE_MIN_VOICES - 1, item=item, price=3.0, start=10)
    assert items(service) == {}  # one network short
    honest(service, 1, item=item, price=3.0, start=10 + cp.ONLY_SOURCE_MIN_VOICES - 1)
    row = items(service)[item]
    assert row["community_divine"] == 3.0 and row["only_source"] and row["networks"] == cp.ONLY_SOURCE_MIN_VOICES
    assert row["ninja_divine"] is None
    for n, price in enumerate([0.5, 1, 2, 4, 8, 16, 32, 64]):  # no consensus
        post(service, vote(install=INSTALLS[10 + n], item=item, price=price), ip=net(10 + n))
    assert item not in items(service)


def test_aggregate_rules():
    assert cp.aggregate([10.0] * 4, 10.0) is None
    edge = cp.aggregate([10.0, 10.0, 10.0, 14.0, 14.0], 10.0)
    assert edge["community_divine"] == 10.0  # one voice cut from each end even at the minimum
    low = cp.aggregate([6.7, 6.7, 6.7, 6.7, 6.7], 10.0)
    assert low["community_divine"] == 6.7 and not low["clamped"]
    assert cp.aggregate([6.6] * 5, 10.0) is None  # outside 1/1.5 of the official quote
    assert cp.aggregate([3.0] * 8, 0.0)["only_source"]  # zero official quote is no anchor


def test_rate_limit_per_install_and_per_network(feed):
    service, clock, _ = feed
    for n in range(cp.INSTALL_LIMIT):
        assert post(service, vote(price=1 + n % 5), ip="203.0.113.9")[0].startswith("202")
    status, headers, _ = post(service, vote(), ip="203.0.113.9")
    assert status.startswith("429") and int(headers["Retry-After"]) > 0
    assert post(service, vote(install=INSTALLS[1]), ip="203.0.113.9")[0].startswith("202")

    other = cp.CommunityPrices(feed[2], SALT, clock=clock)
    per_install = cp.NETWORK_LIMIT // cp.NETWORK_INSTALLS_DAY
    for n in range(cp.NETWORK_LIMIT):
        assert post(other, vote(install=INSTALLS[n // per_install], price=10.0), ip="192.0.2.7")[0].startswith("202")
    status, headers, _ = post(other, vote(install=INSTALLS[0]), ip="192.0.2.7")
    assert status.startswith("429") and "Retry-After" in headers
    clock.now += cp.LIMIT_WINDOW + 1
    assert post(other, vote(install=INSTALLS[0]), ip="192.0.2.7")[0].startswith("202")
    other.store.close()


def test_daily_caps_survive_restart(feed, monkeypatch):
    service, clock, directory = feed
    monkeypatch.setattr(cp, "INSTALL_DAY_LIMIT", 3)
    for item in ("exchange:a", "exchange:b", "exchange:c"):
        assert post(service, vote(item=item), ip=net(1))[0].startswith("202")
    assert post(service, vote(item="exchange:d"), ip=net(2))[0].startswith("429")
    restarted = cp.CommunityPrices(directory, SALT, clock=clock)  # in-memory limiters start empty
    assert post(restarted, vote(item="exchange:d"), ip=net(3))[0].startswith("429")

    monkeypatch.setattr(cp, "INSTALL_DAY_LIMIT", 150)
    monkeypatch.setattr(cp, "NETWORK_DAY_LIMIT", 4)
    for n, item in enumerate(("exchange:a", "exchange:b")):
        assert post(restarted, vote(install=INSTALLS[5 + n], item=item), ip=net(9))[0].startswith("202")
        assert post(restarted, vote(install=INSTALLS[7 + n], item=item), ip=net(9))[0].startswith("202")
    assert post(restarted, vote(install=INSTALLS[5], item="exchange:c"), ip=net(9))[0].startswith("429")
    restarted.store.close()


def test_migrates_volume_from_before_f7(feed):
    """Old schema without the origin column: boot migrates it, votes keep working, legacy rows never count."""
    _, clock, source = feed
    directory = source / "old-volume"
    directory.mkdir()
    shutil.copy(source / "catalog.json", directory / "catalog.json")
    shutil.copytree(source / "leagues", directory / "leagues")
    old = sqlite3.connect(directory / "community.sqlite3")
    old.execute("CREATE TABLE votes (league TEXT NOT NULL, item_id TEXT NOT NULL, voter TEXT NOT NULL,"
                " price_divine REAL NOT NULL, kind TEXT NOT NULL, created_at REAL NOT NULL,"
                " PRIMARY KEY (league, item_id, voter))")
    old.executemany("INSERT INTO votes VALUES (?, ?, ?, ?, ?, ?)",
                    [(LEAGUE, "exchange:chaos", f"legacy{n}", 14.0, "sold", clock.now) for n in range(9)])
    old.commit()
    old.close()
    migrated = cp.CommunityPrices(directory, SALT, clock=clock)
    assert post(migrated, vote(price=10.0), ip=net(0))[0].startswith("202")
    assert items(migrated) == {}
    honest(migrated, 4, price=10.0, start=1)
    assert items(migrated)["exchange:chaos"]["votes"] == 5
    columns = {row[1] for row in migrated.store.connection.execute("PRAGMA table_info(votes)")}
    assert "network" in columns
    migrated.store.close()


def test_prices_endpoint_publishes_with_etag_and_expires_old_votes(feed):
    service, clock, _ = feed
    honest(service, 5, price=12.0)
    status, headers, data = prices(service)
    assert status.startswith("200") and "max-age" in headers["Cache-Control"]
    assert data["league"] == LEAGUE and data["updated_at"].endswith("+00:00")
    assert set(data["items"]) == {"exchange:chaos"}

    assert prices(service, etag=headers["ETag"])[0].startswith("304")
    assert call(service, "HEAD", "/community/v1/prices.json", query="league=Runes+of+Aldur")[2] == b""
    honest(service, 1, price=13.0, start=9)
    assert prices(service, etag=headers["ETag"])[0].startswith("200")

    clock.now += cp.VOTE_TTL_SECONDS + 1
    assert items(service) == {}


def test_prices_endpoint_reuses_serialized_aggregation_for_one_minute(feed, monkeypatch):
    service, clock, _ = feed
    calls = []
    aggregate = service.prices

    def counted(league):
        calls.append(league)
        return aggregate(league)

    monkeypatch.setattr(service, "prices", counted)
    first = call(service, "GET", "/community/v1/prices.json", query="league=Runes+of+Aldur")
    assert first[0].startswith("200")
    clock.now += 59
    assert call(service, "GET", "/community/v1/prices.json", query="league=Runes+of+Aldur") == first
    assert calls == [LEAGUE]
    clock.now += 1
    assert call(service, "GET", "/community/v1/prices.json", query="league=Runes+of+Aldur") == first
    assert calls == [LEAGUE, LEAGUE]


def test_prices_endpoint_rejects_unknown_or_missing_league(feed):
    service = feed[0]
    assert call(service, "GET", "/community/v1/prices.json", query="league=Nope")[0].startswith("404")
    assert call(service, "GET", "/community/v1/prices.json")[0].startswith("400")
    assert call(service, "GET", "/community/v1/votes")[0].startswith("405")


def test_unexpected_error_is_generic_500(feed, caplog):
    service = feed[0]
    service.store.close()
    with caplog.at_level(logging.ERROR):
        status, _, out = post(service, vote())
    assert status.startswith("500") and json.loads(out) == {"error": "erro interno"}
    assert "Falha no preço comunitário" in caplog.text
    service.store = cp.VoteStore(feed[2] / "community.sqlite3")


def test_disabled_without_salt_keeps_feed_running(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        assert cp.load_salt({}) is None
        assert cp.load_salt({cp.SALT_ENV: "short"}) is None
    assert cp.SALT_ENV in caplog.text
    assert cp.load_salt({cp.SALT_ENV: SALT}) == SALT
    app = application(tmp_path)
    assert call(app, "POST", "/community/v1/votes", body=vote())[0].startswith("503")
    assert call(app, "GET", "/health")[0].startswith("200")


def test_server_routes_community_requests(feed):
    app = application(feed[2], community=feed[0])
    assert call(app, "POST", "/community/v1/votes", body=vote())[0].startswith("202")
