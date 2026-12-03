import logging

import pytest

from truediv import net_guard


@pytest.fixture(autouse=True)
def fresh_notes():
    net_guard._NOTES.seen.clear()
    yield
    net_guard._NOTES.seen.clear()


def test_proxy_hops_validated_at_boot(caplog):
    assert net_guard.load_proxy_hops({}) == 0
    assert net_guard.load_proxy_hops({net_guard.PROXY_HOPS_ENV: "1"}) == 1
    for bad in ("abc", "-1", "6"):
        with pytest.raises(SystemExit):
            net_guard.load_proxy_hops({net_guard.PROXY_HOPS_ENV: bad})
    with caplog.at_level(logging.ERROR):
        assert net_guard.load_proxy_hops({"RAILWAY_ENVIRONMENT_NAME": "production"}) == 0
    assert net_guard.PROXY_HOPS_ENV in caplog.text
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        net_guard.load_proxy_hops({"RAILWAY_ENVIRONMENT_NAME": "production", net_guard.PROXY_HOPS_ENV: "1"})
    assert caplog.text == ""


def test_client_ip_uses_rightmost_entries_of_trusted_proxies():
    environ = {"HTTP_X_FORWARDED_FOR": "1.1.1.1, 9.9.9.9", "REMOTE_ADDR": "10.0.0.1"}
    assert net_guard.client_ip(environ, 1) == "9.9.9.9"
    assert net_guard.client_ip(environ, 2) == "1.1.1.1"
    assert net_guard.client_ip(environ, 3) == "10.0.0.1"  # fewer entries than proxies: the connection
    assert net_guard.client_ip(environ, 0) == "10.0.0.1"


def test_proxy_notes_log_counts_never_addresses(caplog):
    with caplog.at_level(logging.INFO):
        net_guard.client_ip({"HTTP_X_FORWARDED_FOR": "203.0.113.5, 198.51.100.6", "REMOTE_ADDR": "10.0.0.1"}, 1)
        net_guard.client_ip({"HTTP_X_FORWARDED_FOR": "203.0.113.5", "REMOTE_ADDR": "10.0.0.1"}, 0)
        net_guard.client_ip({"HTTP_X_FORWARDED_FOR": "203.0.113.5", "REMOTE_ADDR": "10.0.0.1"}, 0)
    assert "2 entrada(s)" in caplog.text and caplog.text.count("Confira a variável") == 1
    assert "203.0.113" not in caplog.text and "198.51.100" not in caplog.text and "10.0.0.1" not in caplog.text


@pytest.mark.parametrize("address, expected", [
    ("203.0.113.7", "203.0.113.7"),
    (" 203.0.113.7 ", "203.0.113.7"),
    ("::ffff:203.0.113.7", "203.0.113.7"),
    ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
    ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
    ("2001:db8:1:3::1", "2001:db8:1:3::/64"),
    ("", None), ("not-an-ip", None), ("203.0.113.7:443", None), ("unknown", None),
])
def test_network_of_normalizes_origin(address, expected):
    assert net_guard.network_of(address) == expected
