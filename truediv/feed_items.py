"""Identity of items quoted by the server, independent of local icons."""

import logging

from .feed_http import ERRORS, get_json
from .quote_age import UNIT_IDS

_CATALOG_MAX_BYTES = 16 * 1024 * 1024
_PREFIXES = frozenset({"exchange", "unique", "tablet", "waystone", "monetary", "gem"})
_LOG = logging.getLogger(__name__)


def item_id_is_valid(item_id: object) -> bool:
    if not isinstance(item_id, str):
        return False
    prefix, _, name = item_id.partition(":")
    return item_id in UNIT_IDS or (prefix in _PREFIXES and bool(name.strip()))


class PriceItemIndex:
    """Checks new IDs against the cumulative catalog that the server publishes before prices."""

    def __init__(self, base: str) -> None:
        self.url = base + "/catalog.json"
        self._ids: set[str] = set()
        self._etag: str | None = None

    def unknown(self, candidates: set[str]) -> set[str]:
        if not candidates - self._ids:
            return set()
        try:
            catalog, etag = get_json(self.url, _CATALOG_MAX_BYTES, etag=self._etag)
            if catalog is not None:
                if type(catalog.get("schema_version")) is not int or catalog["schema_version"] != 1:
                    raise ValueError("Catálogo do feed em versão desconhecida")
                items = catalog["items"]
                if not isinstance(items, dict) or not items:
                    raise ValueError("Catálogo do feed sem itens")
                ids = {key for key, row in items.items()
                       if item_id_is_valid(key) and isinstance(row, dict) and row.get("id") == key}
                if not ids:
                    raise ValueError("Catálogo do feed sem IDs válidos")
                self._ids, self._etag = ids, etag
        except ERRORS as error:
            # Without an up-to-date catalog, unknown IDs may be new releases. Readers use them only if recognized.
            _LOG.debug("Catálogo de IDs indisponível (%s)", type(error).__name__)
            return set()
        return candidates - self._ids if self._ids else set()
