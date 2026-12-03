"""Artes extras do feed para o leitor monetário: tábuas, waystones, gemas e monetários.

O `/catalog.json` do feed traz, além dos únicos, entradas com outros prefixos
(veja `extra_catalog.py` e a categoria PrecursorTablets do `price_feed.py`). O
`UniqueCatalog` só guarda os únicos; esta subclasse reaproveita o cache, o
download de ícones e a atualização em segundo plano dele, guardando os outros
tipos numa pasta própria.
"""

from dataclasses import replace
from pathlib import Path

from .feed_http import ERRORS, get_json
from .money_reader import Art
from .unique_catalog import UniqueCatalog, UniqueItem, _extra_size, _from_poecdn, grid_size

PREFIXES = {"tablet:": "Tablet", "waystone:": "Waystone", "monetary:": "Money", "gem:": "SupportGem"}
NOT_MONEY = {"SupportGem"}  # gemas: nem moeda nem único; só evitam confundir o leitor
_CATALOG_MAX_BYTES = 16 * 1024 * 1024


def parse_extras(payload: dict) -> dict[str, UniqueItem]:
    """Entradas do catálogo com os prefixos de PREFIXES; quebradas são puladas."""
    if payload.get("schema_version") != 1 or not isinstance(payload.get("items"), dict):
        raise ValueError("Catálogo do feed em formato desconhecido")
    out = {}
    for row in payload["items"].values():
        item_id = str(row.get("id", "")) if isinstance(row, dict) else ""
        if not any(item_id.startswith(p) for p in PREFIXES):
            continue
        try:
            icon = str(row["icon"])
            width, height = grid_size(icon) if _from_poecdn(icon) else _extra_size(row)
            out[item_id] = UniqueItem(item_id, str(row["name"]), str(row.get("base_type") or ""),
                                      str(row.get("category") or ""), width, height, icon)
        except ERRORS:
            continue
    return out


class ExtraArtCatalog(UniqueCatalog):
    def __init__(self, base_url: str, directory: Path) -> None:
        super().__init__(base_url, directory)
        self.directory = directory / ".cache" / "extra_arts"
        self.icons = self.directory / "icons"
        self.path = self.directory / "extra_arts.json"
        self.items, self.etag = {}, None
        self.load()

    def sync(self) -> int:
        payload, etag = get_json(self.url, _CATALOG_MAX_BYTES, etag=self.etag)
        if payload is None:
            return 0
        fresh = parse_extras(payload)
        added = len(fresh.keys() - self.items.keys())
        for key, item in fresh.items():
            known = self.items.get(key)
            if known and known.icon_url == item.icon_url:
                item = replace(item, width=known.width, height=known.height)
            self.items[key] = item  # cumulativo, como o catálogo de únicos
        self.etag = etag
        self._save()
        return added

    def arts(self) -> list[Art]:
        """Artes 1x1 com ícone já baixado, no formato do leitor monetário."""
        out = []
        for item in list(self.items.values()):
            kind = next(k for p, k in PREFIXES.items() if item.id.startswith(p))
            path = self.icon_path(item)
            if (item.width, item.height) == (1, 1) and path.exists():
                out.append(Art(item.name, kind not in NOT_MONEY, kind, path, item.id))
        return out
