"""Per-origin limit for POST /labels and reads: the whole /64 is one client, as with votes. Direct WSGI without networking."""

import base64
import io
import json
import logging

import pytest

from truediv.label_format import PIXEL_BYTES
from truediv.label_intake import ADMIN_HOUR_LIMIT, IP_HOUR_LIMIT, LabelIntake

TOKEN = "t" * 40
PAST = IP_HOUR_LIMIT + 1


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**options):
        folder = tmp_path / str(len(made))
        folder.mkdir()
        made.append(LabelIntake(folder, "s" * 40, admin_token=TOKEN, disk_usage=lambda _p: (100, 10, 90),
                                clock=lambda: 1000.0, **options))
        return made[-1]

    yield build
    for intake in made:
        intake.store.close()


def _ask(intake, address, forwarded=None, path="/labels", **extra):
    """One request. The empty body stops right after the origin limit (400), before the installation limit."""
    seen = []
    environ = {"REQUEST_METHOD": "POST" if path == "/labels" else "GET", "PATH_INFO": path, "REMOTE_ADDR": address,
               "wsgi.input": io.BytesIO(), **extra}
    if forwarded is not None:
        environ["HTTP_X_FORWARDED_FOR"] = forwarded
    intake(environ, lambda status, headers: seen.append((int(status[:3]), dict(headers))))
    (answer,) = seen  # one response: rejected, and the request goes no further
    return answer


def _statuses(intake, addresses, **options):
    return [_ask(intake, address, **options)[0] for address in addresses]


def test_many_addresses_of_the_same_64_share_one_limit(make):
    intake = make()
    addresses = [f"2001:db8:1:2:{n:x}:{n:x}::{n:x}" for n in range(PAST + 3)]
    assert _statuses(intake, addresses) == [400] * IP_HOUR_LIMIT + [429] * 4
    status, headers = _ask(intake, "2001:0DB8:1:2::ffff")
    assert status == 429 and int(headers["Retry-After"]) > 0
    assert _ask(intake, "2001:db8:1:3::1")[0] == 400  # the neighboring /64 goes through


def test_different_64s_do_not_share(make):
    assert set(_statuses(make(), [f"2001:db8:1:{n:x}::1" for n in range(PAST + 3)])) == {400}


def test_ipv4_is_one_client_each(make):
    intake = make()
    assert set(_statuses(intake, [f"198.51.{n // 250}.{n % 250}" for n in range(PAST + 3)])) == {400}
    assert _statuses(intake, ["203.0.113.7"] * PAST) == [400] * IP_HOUR_LIMIT + [429]
    assert _ask(intake, "203.0.113.8")[0] == 400


def test_mapped_ipv4_is_the_same_client_as_the_ipv4_and_not_one_single_64(make):
    intake = make()
    assert set(_statuses(intake, [f"::ffff:198.51.{n // 250}.{n % 250}" for n in range(PAST + 3)])) == {400}
    assert set(_statuses(intake, ["203.0.113.7"] * IP_HOUR_LIMIT)) == {400}
    assert _ask(intake, "::ffff:203.0.113.7")[0] == 429 and _ask(intake, "::FFFF:CB00:7107")[0] == 429


def test_forged_forwarded_for_does_not_change_the_client(make):
    behind = make(proxy_hops=1)
    for n in range(IP_HOUR_LIMIT):
        assert _ask(behind, "10.0.0.1", f"2001:db8:{n:x}::1, 2001:db8:1:2::{n:x}")[0] == 400
    assert _ask(behind, "10.0.0.1", "9.9.9.9, 2001:db8:1:2:dead::1")[0] == 429
    assert _ask(behind, "10.0.0.1", "2001:db8:1:2::1, 2001:db8:1:9::1")[0] == 400  # the rightmost entry counts
    direct = make()  # no proxy: the entire header is from the client
    statuses = [_ask(direct, f"2001:db8:1:2::{n:x}", f"198.51.100.{n % 250}")[0] for n in range(PAST)]
    assert statuses == [400] * IP_HOUR_LIMIT + [429]


def test_request_without_a_usable_origin_is_refused_like_a_vote(make, caplog):
    intake = make(proxy_hops=1)
    with caplog.at_level(logging.WARNING):
        for text in ("unknown", "203.0.113.7:443", "não-é-ip"):
            assert _ask(intake, "10.0.0.1", text)[0] == 503
        assert _ask(intake, "", CONTENT_LENGTH="5")[0] == 503
    assert "TRUEDIV_PROXY_HOPS" in caplog.text and "203.0.113" not in caplog.text
    assert intake.by_ip.hits == {}


def test_reading_is_limited_by_64_too(make):
    intake = make()
    tries = [f"2001:db8:1:2::{n:x}" for n in range(ADMIN_HOUR_LIMIT + 1)]
    options = {"path": "/labels/count", "HTTP_AUTHORIZATION": "Bearer errado"}
    assert _statuses(intake, tries, **options) == [401] * ADMIN_HOUR_LIMIT + [429]
    options["HTTP_AUTHORIZATION"] = f"Bearer {TOKEN}"
    assert _statuses(intake, ["2001:db8:1:2::1", "2001:db8:1:3::1"], **options) == [429, 200]


def test_valid_label_still_enters(make):
    intake = make()
    (intake.directory / "catalog.json").write_text(json.dumps({"items": {"exchange:chaos": {"name": "Chaos Orb"}}}))
    raw = json.dumps({"install_id": "11111111-1111-4111-8111-111111111111", "item_id": "chaos", "quantity": 7,
                      "catalog_version": "2026-11-25", "resolution": "1920x1080", "source": "passive",
                      "pixels_b64": base64.b64encode(bytes(PIXEL_BYTES)[:-1] + b"\x07").decode()}).encode()
    sent = {"CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw)}
    assert _ask(intake, "2001:db8:1:2::1", **sent)[0] == 202 and intake.store.count() == 1
