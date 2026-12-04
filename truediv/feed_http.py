"""HTTP support for the TrueDiv feed: JSON with ETags and bounded downloads with a timeout."""

from http.client import HTTPException, IncompleteRead
import json
from math import isfinite
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .app_version import USER_AGENT

TIMEOUT = 10
ERRORS = (OSError, HTTPException, IncompleteRead, ValueError, KeyError, TypeError, OverflowError)


def require_https(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.fragment:
        raise ValueError("Use uma URL HTTPS sem credenciais")


def get_bytes(url: str, max_bytes: int, *, etag: str | None = None, accept: str = "*/*") -> tuple[bytes | None, str | None]:
    """Downloads up to max_bytes. Returns (None, etag) when the server responds with 304."""
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urlopen(Request(url, headers=headers), timeout=TIMEOUT) as response:
            raw = response.read(max_bytes + 1)
            new_etag = response.headers.get("ETag")
    except HTTPError as error:
        error.close()
        if error.code == 304:
            return None, etag
        raise
    if len(raw) > max_bytes:
        raise ValueError("Resposta maior que o limite permitido")
    return raw, new_etag


def get_json(url: str, max_bytes: int, *, etag: str | None = None) -> tuple[dict | None, str | None]:
    raw, new_etag = get_bytes(url, max_bytes, etag=etag, accept="application/json")
    if raw is None:
        return None, new_etag  # 304
    try:
        payload = json.loads(raw, parse_constant=lambda _: None, parse_float=_finite_float, parse_int=_bounded_int)
    except RecursionError as error:
        raise ValueError("Resposta JSON aninhada além do limite") from error
    if not isinstance(payload, dict):
        raise ValueError("Resposta JSON em formato desconhecido")
    return payload, new_etag


def _finite_float(token: str) -> float | None:
    value = float(token)
    return value if isfinite(value) else None


def _bounded_int(token: str) -> int | None:
    try:
        return int(token)
    except ValueError:  # Python's digit limit must not invalidate other quotes.
        return None


def post_json(url: str, body: dict, max_bytes: int = 64 * 1024) -> tuple[int, dict[str, str]]:
    """POST with JSON. Returns (status, headers) for 4xx/5xx too. Network errors propagate."""
    require_https(url)
    data = json.dumps(body).encode()
    headers = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT}
    try:
        with urlopen(Request(url, data=data, headers=headers, method="POST"), timeout=TIMEOUT) as response:
            response.read(max_bytes)
            return response.status, dict(response.headers.items())
    except HTTPError as error:
        found = dict(error.headers.items()) if error.headers else {}
        error.close()
        return error.code, found
