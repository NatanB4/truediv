"""Origem de rede de uma requisição atrás do proxy e rate limit em memória.

Compartilhado pelo preço comunitário e pelo envio de recortes. O IP do cliente sai da entrada
mais à direita do `X-Forwarded-For` contando `TRUEDIV_PROXY_HOPS` proxies confiáveis; nunca da
primeira, que o cliente controla. Endereços e chaves ficam só em memória.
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
IPV6_PREFIX = 64  # um assinante recebe ao menos um /64: o host não troca de "rede" mudando o sufixo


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
    """Avisos de configuração do proxy, uma vez por processo. Nunca registra endereços."""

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
        return forwarded[-proxy_hops]  # as entradas da direita vêm dos nossos proxies, não do cliente
    _NOTES.once("short", logging.WARNING, "X-Forwarded-For com menos entradas que %s=%s: usando o endereço da"
                " conexão.", PROXY_HOPS_ENV, proxy_hops)
    return environ.get("REMOTE_ADDR", "")


def network_of(address: str) -> str | None:
    """Origem de rede normalizada: o IPv4 inteiro ou o /64 do IPv6. None quando não é um IP válido."""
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
    """Janela deslizante em memória. As chaves nunca são gravadas.

    Limite de uma instância: com 2+ réplicas cada uma conta separado e um restart zera os contadores."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float]) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self.hits: dict[str, deque] = {}
        self.lock = Lock()
        self.last_sweep = clock()

    def hit(self, key: str) -> int:
        """Registra um acesso; devolve 0 quando liberado ou os segundos até a próxima vaga."""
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
