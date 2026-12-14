"""Request limit in the real server (127.0.0.1, ephemeral port, raw socket), compared with that server without the limit."""

import base64
import json
import re
import socket
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import waitress
from waitress import create_server
from waitress.channel import HTTPChannel

from truediv import app_version, community_prices, label_format, label_intake, price_server
from truediv.price_feed import league_key
from truediv.price_server import MAX_REQUEST_BODY, MAX_REQUEST_HEADER, SERVER_OPTIONS, application

LIMITS = {"max_request_body_size", "max_request_header_size"}
LEAGUE, SALT, TOKEN = "Runes of Aldur", "s" * 40, "t" * 40
INSTALL = "11111111-1111-4111-8111-111111111111"
LABEL_MAX, VOTE_MAX = label_format.MAX_BODY_BYTES, community_prices.MAX_BODY_BYTES
LABEL = {"install_id": INSTALL, "item_id": "chaos", "quantity": 7, "catalog_version": "2026-11-25",
         "resolution": "1920x1080", "source": "passive",
         "pixels_b64": base64.b64encode(bytes(label_format.PIXEL_BYTES)).decode()}
VOTE = {"install_id": INSTALL, "league": LEAGUE, "item_id": "exchange:chaos", "price_divine": 10.0, "kind": "sold"}
LABELS, VOTES = "/labels", "/community/v1/votes"


def padded(body: dict, size: int) -> bytes:
    """Valid JSON of exactly `size` bytes: trailing whitespace does not change content."""
    raw = json.dumps(body).encode()
    assert len(raw) <= size
    return raw.ljust(size)


class Server:
    def __init__(self, directory, options: dict) -> None:
        (directory / "leagues").mkdir(parents=True)
        catalog = json.dumps({"items": {"exchange:chaos": {"name": "Chaos Orb"}}})
        snapshot = json.dumps({"league": LEAGUE, "fetched_at": "2026-11-25T00:00:00+00:00", "quotes": {
            "a": {"item_id": "exchange:chaos", "variant": None, "corrupted": False, "value_divine": 10.0}}})
        index = json.dumps({"schema_version": 1, "leagues": [{"id": LEAGUE, "name": LEAGUE}]})
        for name, text in (("catalog.json", catalog), ("prices.json", snapshot), ("leagues.json", index),
                           (f"leagues/{league_key(LEAGUE)}.json", snapshot)):
            (directory / name).write_bytes(text.encode())
        self.labels = label_intake.LabelIntake(directory, SALT, admin_token=TOKEN, disk_usage=lambda _p: (100, 10, 90))
        self.votes = community_prices.CommunityPrices(directory, SALT)
        app = application(directory, community=self.votes, labels=self.labels)
        self.calls: list[str] = []

        def counted(environ, start_response):
            self.calls.append(environ["PATH_INFO"])
            return app(environ, start_response)

        # One socket map per server: with the default (wasyncore global), both loops would share sockets.
        self.http = create_server(counted, host="127.0.0.1", port=0, map={}, **options)
        self.thread = Thread(target=self.http.run, daemon=True)
        self.thread.start()

    def connect(self):
        return socket.create_connection(("127.0.0.1", self.http.effective_port), timeout=10)

    def send(self, raw: bytes) -> bytes:
        with self.connect() as sock:
            sock.sendall(raw)
            return read_all(sock)

    def close(self) -> None:
        self.http.close()
        self.thread.join(timeout=5)
        self.labels.store.close()
        self.votes.store.close()


def read_all(sock) -> bytes:
    """Until the server closes. Tests leave no unread bytes on the other side, which would cause RST and lose the response."""
    chunks = []
    while chunk := sock.recv(65536):
        chunks.append(chunk)
    return b"".join(chunks)


def status(reply: bytes) -> int:
    return int(reply.split(b" ", 2)[1])


def same(reply: bytes) -> bytes:
    return re.sub(rb"\r\nDate: [^\r]*", b"", reply)


def head(method: str, path: str, *lines: str) -> bytes:
    return "\r\n".join([f"{method} {path} HTTP/1.1", "Host: x", "Connection: close", *lines, "", ""]).encode()


def post(path: str, body: bytes) -> bytes:
    return head("POST", path, "Content-Type: application/json", f"Content-Length: {len(body)}") + body


def chunked(path: str, body: bytes, size: int) -> bytes:
    blocks = [body[i:i + size] for i in range(0, len(body), size)]
    return head("POST", path, "Transfer-Encoding: chunked") + b"".join(
        b"%x\r\n%s\r\n" % (len(b), b) for b in blocks) + b"0\r\n\r\n"


@pytest.fixture
def pair(tmp_path):
    """(with limit, without limit): the second has pre-limit options and serves as the comparison."""
    servers = [Server(tmp_path / "new", SERVER_OPTIONS),
               Server(tmp_path / "old", {k: v for k, v in SERVER_OPTIONS.items() if k not in LIMITS})]
    yield servers
    for server in servers:
        server.close()


@pytest.fixture
def server(tmp_path):
    found = Server(tmp_path / "feed", SERVER_OPTIONS)
    yield found
    found.close()


@pytest.fixture
def received(monkeypatch):
    """Bytes the server read from sockets."""
    total = SimpleNamespace(bytes=0)
    original = HTTPChannel.recv

    def recv(self, size):
        data = original(self, size)
        total.bytes += len(data)
        return data

    monkeypatch.setattr(HTTPChannel, "recv", recv)
    return total


def test_limits_come_from_the_largest_route_body():
    assert SERVER_OPTIONS["max_request_body_size"] == MAX_REQUEST_BODY == 4 * max(LABEL_MAX, VOTE_MAX)
    assert SERVER_OPTIONS["max_request_header_size"] == MAX_REQUEST_HEADER == 64 * 1024


@pytest.mark.parametrize(("override", "expected_agent"), [
    (None, app_version.USER_AGENT),
    ("", app_version.USER_AGENT),
    ("  TrueDiv-test/2.0  ", "TrueDiv-test/2.0"),
])
def test_main_starts_with_the_limits_and_collector_user_agent(tmp_path, monkeypatch, override, expected_agent):
    class Started(Exception):
        pass

    found = {}
    collector = price_server.Collector(3600)
    source_factory = Mock()

    def fake(_app, **options):
        found.update(options)
        raise Started

    monkeypatch.setattr(waitress, "create_server", fake)
    monkeypatch.setattr(price_server, "Collector", lambda interval: collector)
    monkeypatch.setattr(price_server, "PoeNinja", source_factory)
    monkeypatch.setenv("TRUEDIV_DATA_DIR", str(tmp_path))
    if override is None:
        monkeypatch.delenv("TRUEDIV_USER_AGENT", raising=False)
    else:
        monkeypatch.setenv("TRUEDIV_USER_AGENT", override)
    monkeypatch.setenv("TRUEDIV_LEAGUE", "auto")
    monkeypatch.setenv("PORT", "8080")
    monkeypatch.delenv(community_prices.SALT_ENV, raising=False)
    with pytest.raises(Started):
        price_server.main()
    assert {k: found.get(k) for k in SERVER_OPTIONS} == SERVER_OPTIONS
    source_factory.assert_called_once_with(expected_agent, observe_body_size=collector.observe_body_size)


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST"])
def test_small_requests_answer_byte_for_byte_as_before(pair, method):
    for path in ("/health", "/leagues.json", "/catalog.json", "/prices.json", "/prices.json?league=Runes%20of%20Aldur",
                 "/prices.json?league=nope", "/nope", "/community/v1/prices.json?league=Runes%20of%20Aldur",
                 "/labels/count"):
        new, old = [s.send(head(method, path)) for s in pair]
        assert new.startswith(b"HTTP/1.1 ") and same(new) == same(old), path


def test_feed_cache_still_answers_304(pair):
    etag = re.search(rb'(?i)etag: ("[0-9a-f]+")', pair[0].send(head("GET", "/catalog.json"))).group(1).decode()
    new, old = [s.send(head("GET", "/catalog.json", f"If-None-Match: {etag}")) for s in pair]
    assert status(new) == 304 and same(new) == same(old)


@pytest.mark.parametrize(("path", "body", "size", "expected"), [
    (LABELS, LABEL, LABEL_MAX, 202), (VOTES, VOTE, VOTE_MAX, 202),
    (LABELS, LABEL, LABEL_MAX + 1, 400), (VOTES, VOTE, VOTE_MAX + 1, 400),
    (LABELS, LABEL, MAX_REQUEST_BODY - 1, 400), (VOTES, VOTE, MAX_REQUEST_BODY - 1, 400)])
def test_bodies_up_to_the_ceiling_get_the_route_answer(pair, path, body, size, expected):
    new, old = [s.send(post(path, padded(body, size))) for s in pair]
    assert status(new) == expected and same(new) == same(old)
    assert pair[0].calls == [path]


@pytest.mark.parametrize("size", [2, 64, 1024, 4096, 8192])
@pytest.mark.parametrize(("path", "body", "total"), [(LABELS, LABEL, LABEL_MAX), (VOTES, VOTE, VOTE_MAX)])
def test_chunked_largest_legit_body_passes(pair, path, body, total, size):
    new, old = [s.send(chunked(path, padded(body, total), size)) for s in pair]
    assert status(new) == 202 and same(new) == same(old)


@pytest.mark.parametrize("path", [LABELS, VOTES, "/health", "/nope"])
@pytest.mark.parametrize("length", [MAX_REQUEST_BODY, 2**30 - 1, 10**15])
def test_declared_body_over_the_ceiling_is_refused_without_reading_it(server, received, path, length):
    request = head("POST", path, f"Content-Length: {length}")
    assert status(server.send(request)) == 413  # only the header was sent: no body was awaited
    assert received.bytes == len(request)
    assert server.calls == []


def test_chunked_over_the_ceiling_stops_at_the_ceiling(server, received):
    """The advertised body in one chunk is 1 GiB. The server gives up on crossing the limit."""
    line = b"40000000\r\n"
    request = head("POST", LABELS, "Transfer-Encoding: chunked") + line
    assert status(server.send(request + b"x" * (MAX_REQUEST_BODY - len(line)))) == 413
    assert received.bytes == len(request) + MAX_REQUEST_BODY - len(line)
    assert server.calls == []


def test_endless_chunk_line_stops_at_the_ceiling(server):
    request = head("POST", LABELS, "Transfer-Encoding: chunked")
    assert status(server.send(request + b"1" * MAX_REQUEST_BODY)) == 413
    assert server.calls == []


def test_expect_continue_does_not_lift_the_ceiling(server, received):
    request = head("POST", LABELS, f"Content-Length: {2**30 - 1}", "Expect: 100-continue")
    with server.connect() as sock:
        sock.sendall(request)
        first = sock.recv(65536)
        if b" 413 " not in first:  # waitress 3 requests the body before rejecting: receives only up to the limit
            assert first.startswith(b"HTTP/1.1 100 ")
            sock.sendall(b"x" * MAX_REQUEST_BODY)
            first += read_all(sock)
    assert b" 413 " in first
    assert received.bytes <= len(request) + MAX_REQUEST_BODY
    assert server.calls == []


def test_request_hidden_after_a_refused_one_never_runs(server):
    raw = head("POST", LABELS, f"Content-Length: {MAX_REQUEST_BODY}") + head("GET", "/health")
    assert server.send(raw).count(b"HTTP/1.") == 1
    assert server.calls == []


@pytest.mark.parametrize("lines", [
    ("Content-Length: -1",), ("Content-Length: abc",), ("Content-Length: +10",), ("Content-Length: 1e3",),
    ("Content-Length: 0",), ("Content-Length:",), (), ("Content-Length: 10", "Content-Length: 10"),
    ("Transfer-Encoding: gzip",)])
@pytest.mark.parametrize("path", [LABELS, VOTES])
def test_odd_content_length_answers_as_before(pair, path, lines):
    new, old = [s.send(head("POST", path, *lines)) for s in pair]
    assert 400 <= status(new) < 600 and same(new) == same(old)


def test_content_length_with_thousands_of_digits_does_not_stop_the_server(pair):
    """Waitress closes this channel without a response with or without the limit. The server keeps running."""
    new, old = [s.send(head("POST", LABELS, "Content-Length: " + "9" * 5000)) for s in pair]
    assert new == old
    assert pair[0].calls == []
    assert status(pair[0].send(head("GET", "/health"))) == 200


def test_client_that_declares_more_than_it_sends_does_not_hold_the_server(server):
    with server.connect() as sock:
        sock.sendall(post(LABELS, b"{}").replace(b"Content-Length: 2", b"Content-Length: 20000"))
        assert status(server.send(head("GET", "/health"))) == 200
    assert status(server.send(head("GET", "/health"))) == 200
    assert server.calls == ["/health", "/health"]


def test_client_that_declares_less_than_it_sends_gets_the_route_answer(pair):
    raw = post(LABELS, b"{}" + b" " * 98).replace(b"Content-Length: 100", b"Content-Length: 2")
    new, old = [s.send(raw) for s in pair]
    assert status(new) == 400 and same(new) == same(old)
    assert pair[0].calls == [LABELS]


def test_header_over_the_ceiling_is_refused_without_the_route(server, received):
    start = b"GET /health HTTP/1.1\r\nHost: x\r\nX-Big: "
    assert status(server.send(start + b"a" * (MAX_REQUEST_HEADER - len(start)))) == 431  # without the end of the header
    assert received.bytes == MAX_REQUEST_HEADER
    assert server.calls == []


def test_header_just_under_the_ceiling_passes(pair):
    base = head("GET", "/health", "X-Big: ")
    raw = base.replace(b"X-Big: ", b"X-Big: " + b"a" * (MAX_REQUEST_HEADER - 1 - len(base)))
    assert len(raw) == MAX_REQUEST_HEADER - 1
    new, old = [s.send(raw) for s in pair]
    assert status(new) == 200 and same(new) == same(old)


def test_many_small_headers_are_also_limited(server):
    line, start = b"X-A: 1\r\n", b"GET /health HTTP/1.1\r\n"
    raw = start + line * ((MAX_REQUEST_HEADER - len(start)) // len(line))
    assert status(server.send(raw.ljust(MAX_REQUEST_HEADER, b"a"))) == 431
    assert server.calls == []
