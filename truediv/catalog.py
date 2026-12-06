"""Updates the PoE 2 Currency Exchange cache and provides offline reads."""

from __future__ import annotations

import argparse
import json
import logging
import math
import struct
import time
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .app_version import USER_AGENT
from .atomic_file import write_atomic as _atomic_write
from .contracts import PriceSnapshot
from .local_catalog import CATALOG_FILE as _CATALOG_FILE, NO_QUOTE_DATE, LocalCatalog
from .price_range import SOURCE_CONFIDENCE, base_width, confidence_range, UNKNOWN_WIDTH, volatility

__all__ = ["DEFAULT_TYPES", "LocalCatalog", "update_catalog"]

DEFAULT_TYPES = (
    "Currency", "Fragments", "Runes", "Essences", "Breach", "Ritual",
    "Abyss", "Delirium", "Expedition", "SoulCores", "Idols", "Verisium",
)
_OVERVIEW_URL = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
_ICON_ORIGIN = "https://web.poecdn.com"
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
_TIMEOUT_SECONDS = 10
_REQUEST_PAUSE_SECONDS = 0.15
_RETRY_BACKOFF_SECONDS = (0.5, 1.0)
_UPDATE_ERRORS = (OSError, IncompleteRead, ValueError, KeyError, TypeError, OverflowError)
_LOGGER = logging.getLogger(__name__)

# The Exchange also sells non-stackable items and does not report stack sizes.
# IDs checked against the PoE2DB item pages for Runes of Aldur.
_NON_STACKABLE_IDS = frozenset({
    "against-the-darkness", "amanamus-gaze", "an-audience-with-the-king",
    "azmeri-reliquary-key",
    "breachlord-sac", "breachstone", "carved-cunning", "carved-majesty",
    "carved-mischief", "carved-tenacity", "cowardly-fate", "cryptic-key",
    "deadly-fate", "head-of-the-king",
    "kulemaks-invitation", "kurgals-gaze", "origin-core", "origin-cradle",
    "origin-spark", "quipolatls-thesis", "ravens-reflection", "simulacrum",
    "tecrods-gaze", "the-triskelion-reforged", "twilight-reliquary-key",
    "ulamans-gaze", "victorious-fate",
})


def _download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    for backoff in (*_RETRY_BACKOFF_SECONDS, None):
        time.sleep(_REQUEST_PAUSE_SECONDS)
        try:
            with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                return response.read()
        except HTTPError as error:
            error.close()
            if backoff is None or not 500 <= error.code < 600:
                raise
        except (OSError, IncompleteRead):
            if backoff is None:
                raise
        time.sleep(backoff)
    raise AssertionError("HTTP retry loop exhausted")


def _fetch_overview(league: str, item_type: str) -> dict:
    query = urlencode({"league": league, "type": item_type})
    return json.loads(_download(f"{_OVERVIEW_URL}?{query}"))


def _number(value: object, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Esperado um número na resposta da poe.ninja")
    number = float(value)
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        raise ValueError("Cotação ou taxa inválida na resposta da poe.ninja")
    return number


def _exchange_rates(core: dict) -> tuple[float, float]:
    primary = core["primary"]
    rates = core["rates"]
    divine_per_primary = 1.0 if primary == "divine" else _number(
        rates["divine"], positive=True
    )
    exalted_per_primary = 1.0 if primary == "exalted" else _number(
        rates["exalted"], positive=True
    )
    return divine_per_primary, _number(exalted_per_primary / divine_per_primary, positive=True)


def _exalted_price(row: dict, exalted_per_divine: float) -> float:
    if "value_exalted" in row:
        return row["value_exalted"]
    return row["value_divine"] * exalted_per_divine


def _icon_path(item_id: str, image: str | None) -> Path:
    key = json.dumps((item_id, image))
    filename = sha256(key.encode("utf-8")).hexdigest() + ".png"
    return Path("icons") / filename


def _is_single_cell_png(header: bytes) -> bool:
    if len(header) < 24 or not header.startswith(_PNG_HEADER):
        raise ValueError("O ícone recebido não é PNG")
    width, height = struct.unpack_from(">II", header, 16)
    # The CDN uses 64 px per cell in current icons and 48 px in legacy icons.
    return 0 < width <= 64 and 0 < height <= 64


def _cache_icon(path: Path, image: str | None) -> bool:
    if image is not None and (
        not isinstance(image, str) or not image.startswith("/") or image.startswith("//")
    ):
        raise ValueError("Caminho de ícone inválido")
    if path.is_file():
        with path.open("rb") as icon:
            return _is_single_cell_png(icon.read(24))

    if image is None:
        raise ValueError("A fonte não informou o ícone")
    content = _download(_ICON_ORIGIN + image)
    if not _is_single_cell_png(content):
        return False
    _atomic_write(path, content)
    return True


def _parse_prices(overview: dict) -> dict[str, tuple[float, dict]]:
    if not isinstance(overview["items"], list) or not isinstance(overview["lines"], list):
        raise ValueError("Formato de catálogo inválido")
    return {line["id"]: (_number(line["primaryValue"]), line) for line in overview["lines"]}


def _market_range(line: dict, value: float, divine_per_primary: float) -> dict:
    raw_volume = line.get("volumePrimaryValue")
    try:
        volume = raw_volume * divine_per_primary if type(raw_volume) in (int, float) else None
    except OverflowError:
        volume = None
    history = line.get("sparkline")
    try:
        if base_width(volume_divine=volume) == UNKNOWN_WIDTH and not volatility(history):
            return {}
        bounds = confidence_range(value, volume_divine=volume, sparkline=history)
    except OverflowError:
        return {}
    return {"low_divine": bounds[0], "high_divine": bounds[1], "range_source": SOURCE_CONFIDENCE} if bounds else {}


def _cache_item(
    directory: Path,
    row: dict,
    value_divine: float,
    exalted_per_divine: float,
    previous: dict,
) -> dict | None:
    item_id = row["id"]
    image = row.get("image")
    previous_source = previous.get("icon_source")
    source = previous_source if image is None else image
    icon_path = _icon_path(item_id, source)
    if previous and (image is None or previous_source in (None, image)):
        cached_path = Path(previous["icon_path"])
        if cached_path.parent == icon_path.parent and (directory / cached_path).is_file():
            icon_path = cached_path
    name, category = row["name"], row["category"]
    if not all(isinstance(value, str) and value for value in (name, category)):
        raise ValueError("Metadados do item inválidos")
    value_exalted = _number(value_divine * exalted_per_divine)
    if not _cache_icon(directory / icon_path, source):
        _LOGGER.debug("Ícone fora da grade 1x1 para %s", item_id)
        return None

    return {
        "id": item_id,
        "name": name,
        "category": category,
        "icon_path": icon_path.as_posix(),
        "value_divine": value_divine,
        "value_exalted": value_exalted,
        "icon_source": source,
    }


@dataclass(frozen=True)
class _CatalogUpdate:
    snapshot: PriceSnapshot
    counts: dict[str, int]
    new: int
    refreshed: int
    retained: int


def update_catalog(
    league: str,
    cache_dir: str | Path,
    types: Iterable[str] = DEFAULT_TYPES,
) -> tuple[PriceSnapshot, dict[str, int]]:
    """Merges items into the cache and returns the exchange rate and the count by queried type.

    Missing items or items whose update failed keep their last quote.
    The count by type includes new items and items that received quotes.
    The Exalted/Divine rate comes from the first type with quotes (Currency by default).
    If all queried types are empty, Currency provides the rate only.
    """
    result = _update_catalog(league, cache_dir, types)
    return result.snapshot, result.counts


def _read_previous_items(directory: Path, league: str) -> dict[str, dict]:
    """Items already cached. Prices apply only in the league in which they were read. Cache entries from another league have no quote
    date (the item and last value are kept for recognition), so they cannot be treated as new-league quotes."""
    try:
        cache = json.loads((directory / _CATALOG_FILE).read_bytes())
    except FileNotFoundError:
        return {}

    snapshot = cache["snapshot"]
    previous = {}
    for row in cache["items"]:
        if row["id"] in _NON_STACKABLE_IDS:
            continue
        row.setdefault("price_updated_at", snapshot["fetched_at"])
        if snapshot["league"] != league:
            row["price_updated_at"] = NO_QUOTE_DATE
        row["value_exalted"] = _exalted_price(row, snapshot["exalted_per_divine"])
        previous[row["id"]] = row
    return previous


def _update_catalog(league: str, cache_dir: str | Path, types: Iterable[str]) -> _CatalogUpdate:
    if not isinstance(league, str) or not league.strip():
        raise ValueError("Informe o nome da liga")
    league = league.strip()
    if isinstance(types, str):
        raise ValueError("Informe os tipos em uma coleção")
    requested_types = tuple(types)
    if not requested_types or any(
        not isinstance(kind, str) or not kind.strip() for kind in requested_types
    ):
        raise ValueError("Informe ao menos um tipo de item válido")

    directory = Path(cache_dir)
    previous = _read_previous_items(directory, league)
    (directory / "icons").mkdir(parents=True, exist_ok=True)
    updated: dict[str, dict] = {}
    counts = dict.fromkeys(requested_types, 0)
    exalted_per_divine = None
    has_empty_type = False
    for item_type in counts:
        try:
            overview = _fetch_overview(league, item_type)
            prices = _parse_prices(overview)
            if not overview["items"] or not prices:
                has_empty_type = True
                continue
            divine_per_primary, type_rate = _exchange_rates(overview["core"])
        except _UPDATE_ERRORS as error:
            _LOGGER.warning("Falha ao carregar o tipo %s (%s)", item_type, error)
            continue

        if exalted_per_divine is None:
            exalted_per_divine = type_rate
        initial_count = len(updated)
        for row in overview["items"]:
            item_id = row.get("id") if isinstance(row, dict) else None
            try:
                if not isinstance(item_id, str) or not item_id:
                    raise ValueError("ID de item inválido")
                if item_id in updated or item_id not in prices or item_id in _NON_STACKABLE_IDS:
                    continue
                primary_value, line = prices[item_id]
                value_divine = _number(primary_value * divine_per_primary)
                item = _cache_item(
                    directory, row, value_divine, exalted_per_divine, previous.get(item_id, {})
                )
                if item is not None:
                    updated[item_id] = {**item, **_market_range(line, value_divine, divine_per_primary)}
            except _UPDATE_ERRORS as error:
                _LOGGER.warning("Item %r ignorado no tipo %s (%s)", item_id, item_type, error)
        counts[item_type] = len(updated) - initial_count

    if exalted_per_divine is None:
        if not has_empty_type:
            raise ValueError("Nenhum tipo retornou uma cotação válida")
        try:
            currency = _fetch_overview(league, "Currency")
            _, exalted_per_divine = _exchange_rates(currency["core"])
        except _UPDATE_ERRORS as error:
            raise ValueError(f"Sem taxa Exalted/Divine para a liga {league!r}") from error

    snapshot = PriceSnapshot(
        league=league,
        fetched_at=datetime.now(UTC).isoformat(),
        exalted_per_divine=exalted_per_divine,
        source="poe.ninja",
    )
    for row in updated.values():
        row["price_updated_at"] = snapshot.fetched_at
    merged = previous | updated
    payload = {
        "snapshot": asdict(snapshot),
        "items": [merged[item_id] for item_id in sorted(merged)],
    }
    catalog_json = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2)
    _atomic_write(directory / _CATALOG_FILE, (catalog_json + "\n").encode("utf-8"))
    new = len(updated.keys() - previous.keys())
    return _CatalogUpdate(snapshot, counts, new, len(updated) - new, len(merged) - len(updated))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", required=True, help="Nome da liga na poe.ninja")
    parser.add_argument("--cache", type=Path, required=True, help="Diretório do cache")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    try:
        result = _update_catalog(args.league, args.cache, DEFAULT_TYPES)
    except _UPDATE_ERRORS as error:
        _LOGGER.error("Falha ao atualizar o catálogo (%s)", error)
        return 1

    print(f"{result.snapshot.league} | {result.snapshot.exalted_per_divine:g} Exalted/Divine")
    print(f"{result.new} itens novos | {result.refreshed} preços atualizados | "
          f"{result.retained} itens mantidos sem preço novo")
    for item_type, count in result.counts.items():
        print(f"{item_type}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
