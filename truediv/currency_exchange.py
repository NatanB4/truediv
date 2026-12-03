"""Download da Currency Exchange oficial da GGG, com cache em disco.

Rota pública da API Reference: ``web.poecdn.com/api/currency-exchange/poe2/{hora}``,
uma resposta imutável por hora fechada (Cache-Control de 1 ano), com cerca de 1 hora
de atraso. As chaves são ``BaseItemTypeId``; o nome vem do RePoE
(``base_items.min.json``, uma vez por dia com ETag) para casar com o poe.ninja.

O servidor do Railway baixa a cada coleta. O app só baixa quando o snapshot do
servidor não trouxe a faixa das moedas (servidor bloqueado ou antigo), veja
``quote_ranges.ExchangeFeed``. As duas pontas usam esta classe. Sem rede ou com
erro, segue sem a faixa da GGG (a da confiança do poe.ninja continua).

Só biblioteca padrão: o servidor importa este módulo.
"""

from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import time
from typing import Callable
from urllib.error import HTTPError

from .catalog import _atomic_write
from .extra_catalog import REPOE
from .feed_http import ERRORS, get_json
from .price_range import DIVINE_ID, EXALTED_ID, ExchangeRange, by_name, exchange_ranges

EXCHANGE_URL = "https://web.poecdn.com/api/currency-exchange/poe2/{hour}"
NAMES_URL = f"{REPOE}/base_items.min.json"
HOUR = 3600
HOURS = 6  # janela da média ponderada: amortece horas com pouco volume
PUBLISH_DELAY = 300  # a hora fechada aparece alguns minutos depois
NAMES_SECONDS = 24 * 3600
_MAX_BYTES = 16 * 1024 * 1024
_FIELDS = ("volume_traded", "lowest_ratio", "highest_ratio")
_LOG = logging.getLogger(__name__)


def compact(payload: dict) -> list[dict]:
    """Só os mercados contra divine ou exalted, com os campos que a faixa usa."""
    markets = payload["markets"]
    if not isinstance(markets, list):
        raise ValueError("Currency Exchange sem mercados")
    rows = []
    for market in markets:
        pair = market.get("market_pair") if isinstance(market, dict) else None
        if not isinstance(pair, list) or len(pair) != 2 or not {DIVINE_ID, EXALTED_ID} & set(pair):
            continue
        if not isinstance(market.get("league"), str) or not all(isinstance(market.get(f), dict) for f in _FIELDS):
            continue
        rows.append({"league": market["league"], "pair": pair,
                     **{field: {k: market[field].get(k) for k in pair} for field in _FIELDS}})
    return rows


def parse_names(payload: dict) -> dict[str, str]:
    if not isinstance(payload, dict):
        raise ValueError("base_items do RePoE em formato inesperado")
    return {key: row["name"] for key, row in payload.items()
            if key.startswith("Metadata/Items/") and isinstance(row, dict) and isinstance(row.get("name"), str)}


class CurrencyExchange:
    """Horas fechadas em ``currency_exchange/{hora}.json``; no máximo uma tentativa por hora."""

    def __init__(self, directory: Path, get: Callable = get_json, clock: Callable[[], float] = time.time,
                 hours: int = HOURS) -> None:
        self.directory = directory / "currency_exchange"
        self.get = get
        self.clock = clock
        self.hours = hours
        self.next_attempt = 0.0
        self.last_success: float | None = None
        self.last_error: str | None = None
        self._names: dict | None = None

    def window(self) -> list[int]:
        current = int(self.clock()) // HOUR * HOUR
        return [current - HOUR * back for back in range(self.hours, 0, -1)]

    def _hour_path(self, hour: int) -> Path:
        return self.directory / f"{hour}.json"

    def sync(self) -> bool:
        """Baixa as horas que faltam e os nomes. Devolve True se chegou algo novo."""
        now = self.clock()
        if now < self.next_attempt:
            return False
        self.next_attempt = (int(now) // HOUR + 1) * HOUR + PUBLISH_DELAY
        changed = False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            for hour in self.window():
                path = self._hour_path(hour)
                if path.exists():
                    continue
                try:
                    payload, _ = self.get(EXCHANGE_URL.format(hour=hour), _MAX_BYTES)
                except HTTPError as error:
                    if error.code != 404:  # 404: hora ainda não publicada, tenta na próxima
                        raise
                    continue
                _atomic_write(path, json.dumps({"hour": hour, "markets": compact(payload)}).encode())
                changed = True
            changed = self._sync_names(now) or changed
            self._prune()
        except ERRORS as error:
            self.last_error = f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__
            _LOG.warning("Currency Exchange indisponível (%s). Seguindo sem a faixa da GGG.", self.last_error)
            return changed
        self.last_success, self.last_error = now, None
        return changed

    def _load_names(self) -> dict:
        if self._names is None:
            try:
                saved = json.loads((self.directory / "names.json").read_bytes())
                if not isinstance(saved.get("names"), dict):
                    raise ValueError("cache de nomes inválido")
                self._names = saved
            except FileNotFoundError:
                self._names = {}
            except ERRORS:
                _LOG.warning("Cache de nomes da Currency Exchange inválido; será baixado de novo.")
                self._names = {}
        return self._names

    def _sync_names(self, now: float) -> bool:
        saved = self._load_names()
        if saved and now - saved.get("fetched_at", 0) < NAMES_SECONDS:
            return False
        payload, etag = self.get(NAMES_URL, _MAX_BYTES, etag=saved.get("etag") if saved else None)
        changed = payload is not None
        names = parse_names(payload) if changed else saved["names"]
        self._names = {"etag": etag, "fetched_at": now, "names": names}
        _atomic_write(self.directory / "names.json", json.dumps(self._names, ensure_ascii=False).encode())
        return changed

    def _prune(self) -> None:
        keep = {self._hour_path(hour).name for hour in self.window()} | {"names.json"}
        for path in self.directory.glob("*.json"):
            if path.name not in keep:
                path.unlink(missing_ok=True)

    def hourly(self, league: str) -> list[list[dict]]:
        found = []
        for hour in self.window():
            try:
                markets = json.loads(self._hour_path(hour).read_bytes())["markets"]
            except FileNotFoundError:
                continue
            except ERRORS:
                _LOG.warning("Hora %s da Currency Exchange com cache inválido.", hour)
                continue
            found.append([m for m in markets if isinstance(m, dict) and m.get("league") == league])
        return found

    def ranges(self, league: str, exalted_per_divine: float) -> dict[str, ExchangeRange]:
        """Nome do item -> faixa da GGG em divine (vazio sem cache)."""
        names = self._load_names().get("names") or {}
        return by_name(exchange_ranges(self.hourly(league), exalted_per_divine), names)

    def __call__(self, league: str, exalted_per_divine: float) -> dict[str, ExchangeRange]:
        """Uso no servidor: tenta baixar (1x por hora) e devolve o que há em cache."""
        self.sync()
        return self.ranges(league, exalted_per_divine)

    def status(self) -> dict:
        def iso(epoch):
            return datetime.fromtimestamp(epoch, UTC).isoformat(timespec="seconds") if epoch else None
        cached = sum(self._hour_path(hour).exists() for hour in self.window())
        return {"last_success": iso(self.last_success), "last_error": self.last_error, "hours_cached": cached,
                "next_attempt": iso(self.next_attempt)}
