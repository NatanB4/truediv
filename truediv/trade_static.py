"""Catálogo oficial de itens monetários do PoE 2 (api/trade2/data/static da GGG).

O servidor do feed baixa a rota uma vez por dia e na troca de liga, valida o esquema
e publica no /catalog.json a seção `money_arts` ({id, name, category, icon_url}).
Os clientes só baixam os ícones novos do poecdn. Não é uma API documentada para
terceiros: é o mesmo dado que o site de trade usa. Por isso:
- User-Agent com a versão do app, sem e-mail ou nome do usuário;
- respeita Retry-After e os cabeçalhos X-Rate-Limit-* (adia até liberar);
- If-None-Match quando há ETag;
- se falhar ou mudar de formato, fica o último catálogo válido (salvo no volume).
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import IncompleteRead
import json
import logging
from pathlib import Path
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .app_version import USER_AGENT
from .atomic_file import write_atomic

URL = "https://www.pathofexile.com/api/trade2/data/static"
CDN = "https://web.poecdn.com"
REFRESH_SECONDS = 24 * 3600
FAILURE_BACKOFF_SECONDS = 3 * 3600  # erro sem Retry-After (ex.: 403 do Cloudflare): não insistir a cada ciclo
MAX_BYTES = 4 * 1024 * 1024
MIN_ENTRIES = 100  # a rota tem ~770; bem menos que isso é resposta quebrada
STATE_FILE = "trade_static.json"
_ERRORS = (OSError, IncompleteRead, ValueError, KeyError, TypeError)
_LOG = logging.getLogger(__name__)


class HttpStatusError(OSError):
    """Resposta HTTP inesperada (o código fica em last_result)."""


class RateLimited(Exception):
    def __init__(self, seconds: float) -> None:
        super().__init__(f"aguardar {seconds:.0f}s")
        self.seconds = seconds


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: dict[str, str]


def http_get(url: str, headers: dict[str, str]) -> Response:
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            body = response.read(MAX_BYTES + 1)
            return Response(response.status, body, dict(response.headers))
    except HTTPError as error:
        try:
            return Response(error.code, b"", dict(error.headers or {}))
        finally:
            error.close()


def rate_limit_wait(headers: dict[str, str]) -> float:
    """Segundos a esperar segundo Retry-After e X-Rate-Limit-*-State (0 se liberado).

    Formato da GGG: X-Rate-Limit-Ip: "max:janela:castigo,..." e
    X-Rate-Limit-Ip-State: "usados:janela:castigo_restante,...".
    """
    lower = {k.lower(): v for k, v in headers.items()}
    wait = 0.0
    try:
        wait = max(wait, float(lower.get("retry-after", 0) or 0))
    except ValueError:
        pass
    for name, value in lower.items():
        if not (name.startswith("x-rate-limit-") and name.endswith("-state")):
            continue
        limits = lower.get(name.removesuffix("-state"), "")
        for state, rule in zip(value.split(","), limits.split(",")):
            try:
                used, window, penalty = (int(x) for x in state.split(":"))
                limit = int(rule.split(":")[0])
            except ValueError:
                continue
            wait = max(wait, float(penalty))
            if used >= limit:
                wait = max(wait, float(window))
    return wait


def money_arts(static: dict) -> list[dict]:
    """Valida o esquema e devolve as entradas monetárias. ValueError se estiver estranho."""
    groups = static.get("result") if isinstance(static, dict) else None
    if not isinstance(groups, list) or not groups:
        raise ValueError("trade2 static sem 'result'")
    rows, seen = [], set()
    for group in groups:
        category, entries = group.get("id"), group.get("entries")
        if not isinstance(category, str) or not isinstance(entries, list):
            raise ValueError("grupo do trade2 static sem id/entries")
        for entry in entries:
            item_id, name, image = entry.get("id"), entry.get("text"), entry.get("image")
            if not (isinstance(item_id, str) and isinstance(name, str)):
                raise ValueError("entrada do trade2 static sem id/text")
            if name.startswith("[DNT") or item_id in seen:
                continue  # item interno não lançado; ids repetidos ficam com o primeiro
            if not (isinstance(image, str) and image.startswith("/gen/image/") and image.endswith(".png")):
                continue  # sem ícone utilizável (ou fora do poecdn): não serve para reconhecer
            seen.add(item_id)
            rows.append({"id": item_id, "name": name, "category": category, "icon_url": CDN + image})
    if len(rows) < MIN_ENTRIES or not any(r["category"] == "Currency" for r in rows):
        raise ValueError(f"trade2 static incompleto ({len(rows)} entradas)")
    return rows


class TradeStatic:
    """Último catálogo válido do trade2 static, atualizado 1x/dia e na troca de liga."""

    def __init__(self, directory: Path, get: Callable[[str, dict], Response] = http_get,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = directory / STATE_FILE
        self.get, self.clock = get, clock
        state = self._load()
        self.rows: list[dict] = state.get("rows", [])
        self.etag: str | None = state.get("etag")
        self.league: str | None = state.get("league")
        self.fetched_at: float = state.get("fetched_epoch", 0.0)
        self.blocked_until: float = state.get("blocked_until", 0.0)
        self.last_attempt: float = state.get("last_attempt", 0.0)
        self.last_result: str | None = state.get("last_result")  # "200", "304", "403", "ValueError"...

    def _load(self) -> dict:
        try:
            state = json.loads(self.path.read_bytes())
            if state.get("rows"):
                state["rows"] = money_arts({"result": _regroup(state["rows"])})  # revalida o que veio do disco
            return state
        except FileNotFoundError:
            return {}
        except _ERRORS as error:  # estado corrompido: começa do zero e baixa de novo
            _LOG.warning("trade_static.json inválido (%s); será baixado de novo", type(error).__name__)
            return {}

    def _save(self) -> None:
        state = {"rows": self.rows, "etag": self.etag, "league": self.league,
                 "fetched_epoch": self.fetched_at, "blocked_until": self.blocked_until,
                 "last_attempt": self.last_attempt, "last_result": self.last_result,
                 "fetched_at": datetime.fromtimestamp(self.fetched_at, UTC).isoformat() if self.fetched_at else None}
        write_atomic(self.path, json.dumps(state, ensure_ascii=False).encode("utf-8"))

    def status(self) -> dict:
        """Diagnóstico público (sem as entradas): permite ver de fora por que a seção falta."""
        def iso(epoch):
            return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="seconds") if epoch else None
        return {"entries": len(self.rows), "league": self.league, "last_result": self.last_result,
                "last_attempt": iso(self.last_attempt), "fetched_at": iso(self.fetched_at),
                "retry_after": iso(self.blocked_until) if self.blocked_until > self.clock() else None}

    def due(self, league: str) -> bool:
        now = self.clock()
        if now < self.blocked_until:
            return False
        return not self.rows or league != self.league or now - self.fetched_at >= REFRESH_SECONDS

    def __call__(self, league: str) -> list[dict]:
        """Entradas a publicar; tenta atualizar quando é hora (falha mantém as anteriores)."""
        if self.due(league):
            try:
                self._refresh(league)
            except RateLimited as wait:
                self.blocked_until = self.clock() + wait.seconds
                self._save()
                _LOG.warning("trade2 static: limite de requisições, nova tentativa em %.0fs", wait.seconds)
            except _ERRORS as error:
                self.last_result = self.last_result if isinstance(error, HttpStatusError) else type(error).__name__
                self.blocked_until = self.clock() + FAILURE_BACKOFF_SECONDS
                self._save()
                _LOG.warning("trade2 static indisponível (%s); mantido o último válido", self.last_result)
        return self.rows

    def _refresh(self, league: str) -> None:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.etag and self.rows:
            headers["If-None-Match"] = self.etag
        self.last_attempt = self.clock()
        response = self.get(URL, headers)
        self.last_result = str(response.status)
        wait = rate_limit_wait(response.headers)
        if response.status in (429, 503) or (response.status >= 400 and wait):
            raise RateLimited(wait or 3600.0)
        if response.status == 304 and self.rows:
            self.league, self.fetched_at = league, self.clock()
        elif response.status == 200:
            if len(response.body) > MAX_BYTES:
                raise ValueError("trade2 static maior que o limite")
            self.rows = money_arts(json.loads(response.body))
            self.etag = {k.lower(): v for k, v in response.headers.items()}.get("etag")
            self.league, self.fetched_at = league, self.clock()
        else:
            raise HttpStatusError(f"trade2 static respondeu {response.status}")
        # mesmo com sucesso, a GGG pode pedir para segurar a próxima chamada
        self.blocked_until = self.clock() + wait if wait else 0.0
        self._save()


def _regroup(rows: list[dict]) -> list[dict]:
    """Linhas salvas -> formato do trade2 static (para reaproveitar a validação ao carregar)."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["category"], []).append(
            {"id": r["id"], "text": r["name"], "image": r["icon_url"].removeprefix(CDN)})
    return [{"id": k, "entries": v} for k, v in groups.items()]
