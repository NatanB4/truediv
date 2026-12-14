"""Labeled crop upload: real localhost server, client with fake transport (no external network)."""

import base64
import json
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from waitress import create_server

from tools import import_labels
from truediv import label_intake
from truediv import label_format as fmt
from truediv.label_intake import LabelIntake
from truediv.label_upload import FAILED, REJECTED, SENT, LabelSample, LabelUploader
from truediv.price_server import application

SALT = "s" * 40
TOKEN = "t" * 40
INSTALL = "11111111-1111-4111-8111-111111111111"


def _pixels(seed: int) -> bytes:
    return bytes((seed + i) % 256 for i in range(fmt.PIXEL_BYTES))


def _sample(seed: int = 1, **over) -> LabelSample:
    fields = dict(label_id=f"id{seed}", pixels=_pixels(seed), item_id="chaos", quantity=7,
                  catalog_version="2026-11-25", resolution="1920x1080", source="passive")
    return LabelSample(**{**fields, **over})


def _body(seed: int = 1, **over) -> dict:
    body = {"install_id": INSTALL, "item_id": "chaos", "quantity": 7, "catalog_version": "2026-11-25",
            "resolution": "1920x1080", "source": "passive", "pixels_b64": base64.b64encode(_pixels(seed)).decode()}
    return {**body, **over}


class Server:
    def __init__(self, directory: Path, **options) -> None:
        directory.mkdir(exist_ok=True)
        (directory / "catalog.json").write_text(json.dumps({"items": {"exchange:chaos": {"name": "Chaos Orb"}}}))
        options.setdefault("disk_usage", lambda _p: (100, 10, 90))  # the machine's real disk must not alter the test
        self.intake = LabelIntake(directory, SALT, admin_token=TOKEN, **options)
        self.http = create_server(application(directory, labels=self.intake), host="127.0.0.1", port=0, threads=2,
                                  clear_untrusted_proxy_headers=False)
        self.base = f"http://127.0.0.1:{self.http.effective_port}"
        Thread(target=self.http.run, daemon=True).start()

    def call(self, path: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
        request = Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.read(), dict(response.headers)
        except HTTPError as error:
            with error:
                return error.code, error.read(), dict(error.headers)

    def send(self, body: dict | bytes):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.call("/labels", raw, {"Content-Type": "application/json"}, "POST")[0]

    def admin(self, path: str, token: str | None = TOKEN):
        return self.call(path, headers={"Authorization": f"Bearer {token}"} if token else {})

    def transport(self):
        """Fake client: replaces production HTTPS with the local server and never leaves the machine."""
        def post(url: str, body: dict):
            assert url.startswith("https://feed.invalid/")
            status, _body, headers = self.call(
                url.removeprefix("https://feed.invalid"), json.dumps(body).encode(),
                {"Content-Type": "application/json"}, "POST")
            return status, headers
        return post


@pytest.fixture
def server(tmp_path):
    instance = Server(tmp_path / "feed")
    yield instance
    instance.http.close()
    instance.intake.store.close()


def _wait(uploader: LabelUploader, label_id: str, wanted: str) -> None:
    for _ in range(200):
        if uploader.status(label_id) == wanted:
            return
        uploader.stop.wait(0.05)
    raise AssertionError(f"{label_id}: {uploader.status(label_id)} != {wanted}")


def test_upload_roundtrip_export_and_import(server, tmp_path):
    uploader = LabelUploader("https://feed.invalid", INSTALL, enabled=lambda: True, post=server.transport(),
                             sleep=lambda _s: False)
    for n in (1, 2):
        uploader.submit(_sample(n))
        _wait(uploader, f"id{n}", SENT)
    uploader.submit(_sample(1))  # same label_id: no duplication
    uploader.close()
    assert server.send(_body(2)) == 202  # same content resent out of band: deduplication on the server
    assert json.loads(server.admin("/labels/count")[1]) == {"total": 2}

    status, raw, headers = server.admin("/labels/export")
    assert status == 200 and headers["Content-Type"] == "application/x-ndjson"
    export = tmp_path / "export.jsonl"
    export.write_bytes(raw)
    out = tmp_path / "inbox"
    assert import_labels.import_file(export, out) == (2, 0, 0)
    assert import_labels.import_file(export, out) == (0, 2, 0)  # duplicate is not rewritten
    pngs = list(out.glob("*.png"))
    assert len(pngs) == 2 and all(p.read_bytes().startswith(b"\x89PNG") for p in pngs)
    assert all(fmt.HEX64.match(p.stem) for p in pngs)  # name generated locally: just the sha256


@pytest.mark.parametrize("pixels", [b"", _pixels(1)[:-3], _pixels(1) + b"\0\0\0"])
def test_wrong_pixel_size_is_rejected(server, pixels):
    assert server.send(_body(pixels_b64=base64.b64encode(pixels).decode())) == 400


@pytest.mark.parametrize("item", ["../../etc/passwd", "<script>alert(1)</script>", "Chaos", "chaos/../x", "", "x" * 65,
                                  "no-such-item"])
def test_item_id_allowlist_and_catalog(server, item):
    assert server.send(_body(item_id=item)) == 400


@pytest.mark.parametrize("over", [
    {"extra": "x"}, {"quantity": 10000}, {"quantity": -1}, {"quantity": True}, {"quantity": 1.5},
    {"resolution": "1234x567"}, {"source": "other"}, {"catalog_version": "../v"}, {"install_id": "abc"},
])
def test_strict_schema(server, over):
    assert server.send(_body(**over)) == 400


def test_missing_field_and_bad_json(server):
    body = _body()
    del body["source"]
    assert server.send(body) == 400
    assert server.send(b"{not json") == 400
    assert server.send(b'{"a":' + b"[" * 15000 + b"}") == 400  # depth
    assert server.send(b"[" * 15000) == 400


def test_giant_body_is_refused_before_reading(server):
    assert server.send(b"{" + b" " * 100_000) == 400
    assert json.loads(server.admin("/labels/count")[1]) == {"total": 0}


def test_daily_install_quota(tmp_path):
    instance = Server(tmp_path / "feed", install_day_limit=2)
    try:
        assert [instance.send(_body(n)) for n in (1, 2, 3)] == [202, 202, 429]
        other = _body(4, install_id="22222222-2222-4222-8222-222222222222")
        assert instance.send(other) == 202  # quota is per installation
    finally:
        instance.http.close()
        instance.intake.store.close()


def test_global_quota_and_full_disk(tmp_path):
    full = Server(tmp_path / "a", disk_usage=lambda _p: (100, 81, 19))
    capped = Server(tmp_path / "b", max_labels=1)
    try:
        assert full.send(_body()) == 503
        assert [capped.send(_body(n)) for n in (1, 2)] == [202, 503]
    finally:
        for instance in (full, capped):
            instance.http.close()
            instance.intake.store.close()


@pytest.fixture
def daily_labels(tmp_path):
    now = [20_000 * 86400 + 10]
    instance = Server(tmp_path / "feed", clock=lambda: now[0], proxy_hops=1)
    yield instance, now
    instance.http.close()
    instance.intake.store.close()


def _send_from(server, ip, seed, *, install=INSTALL):
    return server.call("/labels", json.dumps(_body(seed, install_id=install)).encode(),
                       {"X-Forwarded-For": ip}, "POST")[0]


def test_daily_network_cap_is_independent_and_resets(daily_labels, monkeypatch):
    server, now = daily_labels
    monkeypatch.setattr(label_intake, "NETWORK_DAY_LIMIT", 2, raising=False)
    for seed in (1, 2):
        assert _send_from(server, "192.0.2.1", seed) == 202
        now[0] += 3601
    assert _send_from(server, "192.0.2.1", 3) == 429
    assert _send_from(server, "192.0.2.2", 4) == 202
    now[0] += 86400
    assert _send_from(server, "192.0.2.1", 3) == 202


def test_daily_distinct_install_cap_groups_ipv6_by_network(daily_labels, monkeypatch):
    server, now = daily_labels
    other = "22222222-2222-4222-8222-222222222222"
    monkeypatch.setattr(label_intake, "NETWORK_INSTALLS_DAY", 1, raising=False)
    assert _send_from(server, "2001:db8:1:2::1", 1) == 202
    assert _send_from(server, "2001:db8:1:2::2", 2, install=other) == 429
    assert _send_from(server, "2001:db8:1:2::3", 3) == 202
    assert _send_from(server, "2001:db8:1:3::1", 4, install=other) == 202
    now[0] += 86400
    assert _send_from(server, "2001:db8:1:2::2", 2, install=other) == 202


def test_global_daily_cap_survives_restart_and_warns_once_per_day(daily_labels, monkeypatch, caplog):
    server, now = daily_labels
    monkeypatch.setattr(label_intake, "GLOBAL_DAY_LIMIT", 6, raising=False)
    for seed in range(1, 5):
        assert _send_from(server, f"192.0.2.{seed}", seed) == 202
    assert not [r for r in caplog.records if r.name == label_intake.__name__]
    for seed in (5, 6):
        assert _send_from(server, f"192.0.2.{seed}", seed) == 202
    assert _send_from(server, "192.0.2.7", 7) == 429
    assert len([r for r in caplog.records if r.name == label_intake.__name__ and r.levelname == "WARNING"]) == 1

    restarted = Server(server.intake.directory, clock=lambda: now[0], proxy_hops=1)
    try:
        assert _send_from(restarted, "192.0.2.8", 8) == 429
        now[0] += 86400
        for seed in range(8, 13):
            assert _send_from(restarted, f"192.0.2.{seed}", seed) == 202
        assert len([r for r in caplog.records if r.name == label_intake.__name__ and r.levelname == "WARNING"]) == 2
    finally:
        restarted.http.close()
        restarted.intake.store.close()


def test_admin_needs_bearer_header_never_query(server, tmp_path):
    server.send(_body())
    assert server.admin("/labels/count", token=None)[0] == 401
    assert server.admin("/labels/count", token="wrong")[0] == 401
    assert server.call(f"/labels/count?token={TOKEN}")[0] == 400  # token in query: rejected
    assert server.call(f"/labels/export?access_token={TOKEN}", headers={"Authorization": f"Bearer {TOKEN}"})[0] == 400
    assert server.admin("/labels/count")[0] == 200
    assert server.call("/labels", method="GET")[0] == 405


def test_admin_off_without_token(tmp_path):
    (tmp_path / "feed").mkdir()
    intake = LabelIntake(tmp_path / "feed", SALT, admin_token=None)
    http = create_server(application(tmp_path / "feed", labels=intake), host="127.0.0.1", port=0)
    Thread(target=http.run, daemon=True).start()
    try:
        request = Request(f"http://127.0.0.1:{http.effective_port}/labels/count",
                          headers={"Authorization": "Bearer "})
        with pytest.raises(HTTPError) as caught:
            urlopen(request, timeout=5)
        assert caught.value.code == 404
        caught.value.close()
    finally:
        http.close()
        intake.store.close()


def test_labels_disabled_without_salt(tmp_path):
    http = create_server(application(tmp_path), host="127.0.0.1", port=0)
    Thread(target=http.run, daemon=True).start()
    try:
        request = Request(f"http://127.0.0.1:{http.effective_port}/labels", data=b"{}", method="POST")
        with pytest.raises(HTTPError) as caught:
            urlopen(request, timeout=5)
        assert caught.value.code == 503
        caught.value.close()
    finally:
        http.close()


def test_store_keeps_no_ip_and_only_hmac_voter(server):
    server.send(_body())
    columns = [row[1] for row in server.intake.store.connection.execute("PRAGMA table_info(labels)")]
    assert "ip" not in columns and "install_id" not in columns
    voter = server.intake.store.connection.execute("SELECT voter FROM labels").fetchone()[0]
    assert voter != INSTALL and len(voter) == 64


def _record(seed: int = 1, **over) -> bytes:
    label, pixels = fmt.check_label({k: v for k, v in _body(seed).items() if k != "install_id"})
    record = {"id": fmt.label_id(label, pixels), **label, "pixels_b64": base64.b64encode(pixels).decode()}
    return json.dumps({**record, **over}).encode()


def test_import_rejects_tampered_records(tmp_path):
    good = _record(1)
    tampered = [
        _record(2, quantity=8),  # label changed, ID unchanged
        _record(2, pixels_b64=base64.b64encode(_pixels(9)).decode()),  # pixels changed, ID unchanged
        _record(3, pixels_b64=base64.b64encode(_pixels(3)[:-3]).decode()),  # wrong size
        _record(4, extra="x"),  # unknown field
        _record(5, id="../../evil"),  # ID outside the format (path traversal)
        _record(6, item_id="<script>"),
        b"[" * 100 + b"]" * 100,
        b"x" * (fmt.MAX_BODY_BYTES * 2),
    ]
    source = tmp_path / "in.jsonl"
    source.write_bytes(b"\n".join([good, *tampered]) + b"\n")
    out = tmp_path / "inbox"
    assert import_labels.import_file(source, out) == (1, 0, len(tampered))
    assert [p.suffix for p in sorted(out.iterdir())] == [".json", ".png"]  # only the valid record, named after the hash


def test_uploader_is_noop_without_consent_or_off(server):
    calls = []

    def post(url, body):
        calls.append(url)
        return 202, {}

    LabelUploader("https://feed.invalid", INSTALL, post=post).submit(_sample())  # opt-in disabled (default)
    LabelUploader("off", INSTALL, enabled=lambda: True, post=post).submit(_sample())
    LabelUploader("", INSTALL, enabled=lambda: True, post=post).submit(_sample())
    assert calls == []


def test_uploader_retries_with_backoff_then_sends():
    answers = iter([OSError("rede"), (503, {"Retry-After": "5"}), (429, {}), (202, {})])
    waits, changes = [], []

    def post(_url, _body):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    uploader = LabelUploader("https://feed.invalid", INSTALL, enabled=lambda: True, post=post,
                             sleep=lambda s: waits.append(s) or False, on_change=lambda i, s: changes.append((i, s)))
    uploader.submit(_sample())
    _wait(uploader, "id1", SENT)
    uploader.close()
    assert waits[:3] == [2.0, 8.0, 30.0] and changes[0] == ("id1", "queued")


def test_uploader_gives_up_and_marks_rejected():
    uploader = LabelUploader("https://feed.invalid", INSTALL, enabled=lambda: True,
                             post=lambda *_: (503, {}), sleep=lambda _s: False)
    uploader.submit(_sample(1))
    _wait(uploader, "id1", FAILED)
    uploader.close()
    refused = LabelUploader("https://feed.invalid", INSTALL, enabled=lambda: True, post=lambda *_: (400, {}),
                            sleep=lambda _s: False)
    refused.submit(_sample(2))
    _wait(refused, "id2", REJECTED)
    refused.submit(_sample(3, pixels=b"short"))  # invalid: never reaches the network
    assert refused.status("id3") == REJECTED
    refused.close()
