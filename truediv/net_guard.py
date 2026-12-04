"""Network origin of a request behind the proxy and in-memory rate limiting.

Shared by community pricing and crop uploads. Get the client IP from the right side of
`X-Forwarded-For` by counting `TRUEDIV_PROXY_HOPS` trusted proxies, never from the first
entry, which the client controls. Addresses and keys stay in memory only.
"""

from collections import deque
import ipaddress
import logging
import math
from threading import Lock
from typing import Callable, Mapping

_LOG = logging.getLogger(__name__)

PROXY_HOPS_ENV = "TRUEDIV_PROXY_HOPS"
MAX_PROXY_HOPS = 5
IPV6_PREFIX = 64  # A subscriber receives at least a /64, so a host cannot change "networks" by changing the suffix.


def load_proxy_hops(environ: Mapping[str, str]) -> int:
    raw = environ.get(PROXY_HOPS_ENV, "0").strip() or "0"
    if not raw.isdigit() or int(raw) > MAX_PROXY_HOPS:
        raise SystemExit(f"{PROXY_HOPS_ENV} precisa ser um inteiro entre 0 e {MAX_PROXY_HOPS}.")
    hops = int(raw)
    if hops == 0 and any(key.startswith("RAILWAY_") for key in environ):
        _LOG.error("%s=0 no Railway: o endereço da conexão é o proxy, então todos os clientes viram uma rede só"
                   " (limite por IP compartilhado e preço comunitário sem quórum). Use 1.", PROXY_HOPS_ENV)
    return hops


class _ProxyNotes:
    """Proxy configuration warnings, once per process. Never logs addresses."""

    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.lock = Lock()

    def once(self, key: str, level: int, message: str, *args) -> None:
        with self.lock:
            if key in self.seen:
                return
            self.seen.add(key)
        _LOG.log(level, message, *args)


_NOTES = _ProxyNotes()


def client_ip(environ, proxy_hops: int) -> str:
    forwarded = [p.strip() for p in environ.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    if not proxy_hops:
        if forwarded:
            _NOTES.once("unused", logging.WARNING, "Requisição com X-Forwarded-For e %s=0: usando o endereço da"
                        " conexão (o proxy). Confira a variável.", PROXY_HOPS_ENV)
        return environ.get("REMOTE_ADDR", "")
    _NOTES.once("count", logging.INFO, "X-Forwarded-For da primeira requisição: %s entrada(s) | %s=%s",
                len(forwarded), PROXY_HOPS_ENV, proxy_hops)
    if len(forwarded) >= proxy_hops:
        return forwarded[-proxy_hops]  # The rightmost entries come from our proxies rather than the client.
    _NOTES.once("short", logging.WARNING, "X-Forwarded-For com menos entradas que %s=%s: usando o endereço da"
                " conexão.", PROXY_HOPS_ENV, proxy_hops)
    return environ.get("REMOTE_ADDR", "")


def network_of(address: str) -> str | None:
    """Normalized network origin: full IPv4 address or IPv6 /64. None if it is not a valid IP."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.version == 4:
        return str(ip)
    return str(ipaddress.ip_network(f"{ip}/{IPV6_PREFIX}", strict=False))


class RateLimiter:
    """In-memory sliding window. Keys are never written to disk.

    Single-instance limit: with 2+ replicas each counts independently, and a restart clears the counters."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float]) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self.hits: dict[str, deque] = {}
        self.lock = Lock()
        self.last_sweep = clock()

    def hit(self, key: str) -> int:
        """Records an access. Returns 0 when allowed or the seconds until a slot opens."""
        now = self.clock()
        with self.lock:
            if now - self.last_sweep >= self.window:
                self.hits = {k: q for k, q in self.hits.items() if q and q[-1] > now - self.window}
                self.last_sweep = now
            queue = self.hits.setdefault(key, deque())
            while queue and queue[0] <= now - self.window:
                queue.popleft()
            if len(queue) >= self.limit:
                return max(1, math.ceil(queue[0] + self.window - now))
            queue.append(now)
            return 0
