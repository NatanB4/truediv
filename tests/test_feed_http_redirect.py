from http.client import HTTPResponse
import io
from types import SimpleNamespace
from urllib.request import HTTPHandler, HTTPSHandler
import urllib.request

import pytest

from truediv.feed_http import get_bytes


def _redirect_chain(monkeypatch, target):
    calls = []
    reads = []

    def respond(_handler, request):
        calls.append(request.full_url)
        redirected = len(calls) <= 2
        if redirected:
            location = "/relative" if len(calls) == 1 else target
            raw = f"HTTP/1.1 302 Found\r\nLocation: {location}\r\n\r\n".encode()
        else:
            raw = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"
        response = HTTPResponse(SimpleNamespace(makefile=lambda _: io.BytesIO(raw)))
        response.begin()
        response.url, response.msg = request.full_url, response.reason
        read = response.read

        def tracked_read(*args):
            if not response.isclosed():
                reads.append(request.full_url)
            return read(*args)

        response.read = tracked_read
        return response

    monkeypatch.setattr(urllib.request, "_opener", None)
    monkeypatch.setattr(HTTPSHandler, "https_open", respond)
    monkeypatch.setattr(HTTPHandler, "http_open", respond)
    return calls, reads


@pytest.mark.parametrize("target", ["http://cdn.example.com/icon.png", "https://other.example.com/icon.png"])
def test_download_refuses_untrusted_second_redirect_before_connecting(monkeypatch, target):
    calls, _ = _redirect_chain(monkeypatch, target)
    with pytest.raises(ValueError, match="HTTPS|redirecionamento"):
        get_bytes("https://cdn.example.com/start", 128)
    assert calls == ["https://cdn.example.com/start", "https://cdn.example.com/relative"]


def test_download_follows_https_redirect_to_an_explicitly_allowed_host(monkeypatch):
    target = "https://models.example.com/icon.png"
    calls, reads = _redirect_chain(monkeypatch, target)
    raw, _ = get_bytes("https://cdn.example.com/start", 128, allowed_hosts={"cdn.example.com", "models.example.com"})
    assert raw == b"{}"
    assert calls == ["https://cdn.example.com/start", "https://cdn.example.com/relative", target]
    assert reads == [target]
