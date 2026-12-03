"""Catálogo de bases (arte de itens normais/mágicos/raros) para o experimento de únicos.

Fonte: RePoE (dados extraídos do jogo para PoE 2), que traz nome, classe, tamanho
na grade e a arte em PNG. As bases servem de referência de "não é único": se o
item se parece mais com uma base do que com qualquer único, ele não é único.
"""

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
from threading import Event
from urllib.parse import quote, urlsplit

from .catalog import _atomic_write
from .feed_http import ERRORS, get_bytes, get_json

SOURCE = "https://repoe-fork.github.io/poe2"  # dados do cliente do PoE 2 (o PoE 1 fica em outro caminho)
ICON_HOST = "repoe-fork.github.io"


def is_poe2_art(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == ICON_HOST and parts.path.startswith("/poe2/")
_LIST_MAX_BYTES = 16 * 1024 * 1024
_ICON_MAX_BYTES = 1024 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_PAUSE = 0.1
# Toda arte de inventário entra como referência de "não é único" (equipamento,
# waystones, soul cores, fragmentos...), menos o que não aparece como item solto.
_SKIP_CLASSES = {"HiddenItem", "Active Skill Gem", "Support Skill Gem", "Meta Skill Gem", "QuestItem", "PantheonSoul"}
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class BaseItem:
    id: str
    name: str
    item_class: str
    width: int
    height: int
    icon_url: str
    domain: str = ""

    @property
    def is_equipment(self) -> bool:
        """Equipamento ocupa várias células; o resto (waystone, moeda...) é sempre 1x1."""
        return self.domain in {"item", "flask"}

    @property
    def icon_file(self) -> str:
        return sha256(self.icon_url.encode()).hexdigest() + ".png"


def parse_bases(payload: dict) -> dict[str, BaseItem]:
    bases = {}
    for key, row in payload.items():
        try:
            if row.get("release_state") != "released" or row.get("item_class") in _SKIP_CLASSES:
                continue
            width, height = int(row["inventory_width"]), int(row["inventory_height"])
            dds = row["visual_identity"]["dds_file"]
            if not (1 <= width <= 4 and 1 <= height <= 4) or not dds.startswith("Art/2DItems/") or not dds.endswith(".dds"):
                continue
            url = f"{SOURCE}/{quote(dds.removesuffix('.dds'))}.png"  # há caminhos com espaço
            if not is_poe2_art(url):
                continue
            bases[key] = BaseItem(key, str(row["name"]), str(row["item_class"]), width, height, url,
                                  str(row.get("domain") or ""))
        except ERRORS:
            continue
    return bases


class BaseCatalog:
    def __init__(self, directory: Path) -> None:
        self.directory = directory / ".cache" / "bases"
        self.icons = self.directory / "icons"
        self.path = self.directory / "bases.json"
        self.items: dict[str, BaseItem] = {}
        self.stop = Event()
        try:
            rows = json.loads(self.path.read_bytes())["items"]
            self.items = {row["id"]: BaseItem(**row) for row in rows if is_poe2_art(row["icon_url"])}
        except FileNotFoundError:
            pass
        except ERRORS:
            _LOG.warning("Cache de bases inválido; será baixado de novo.")

    def sync(self) -> int:
        payload, _ = get_json(f"{SOURCE}/base_items.min.json", _LIST_MAX_BYTES)
        fresh = parse_bases(payload)
        added = len(fresh.keys() - self.items.keys())
        self.items.update(fresh)
        self.directory.mkdir(parents=True, exist_ok=True)
        rows = [asdict(item) for item in sorted(self.items.values(), key=lambda item: item.id)]
        _atomic_write(self.path, json.dumps({"source": SOURCE, "items": rows}, ensure_ascii=False).encode())
        return added

    def icon_path(self, item: BaseItem) -> Path:
        return self.icons / item.icon_file

    def fetch_missing_icons(self) -> tuple[int, int]:
        done = failed = 0
        for item in self.items.values():
            if self.stop.is_set():
                break
            path = self.icon_path(item)
            if path.exists():
                continue
            try:
                if not is_poe2_art(item.icon_url):
                    raise ValueError("Arte que não é do PoE 2")
                raw, _ = get_bytes(item.icon_url, _ICON_MAX_BYTES, accept="image/png")
                if not raw or not raw.startswith(_PNG):
                    raise ValueError("Arte não é PNG")
                self.icons.mkdir(parents=True, exist_ok=True)
                _atomic_write(path, raw)
                done += 1
            except ERRORS:
                failed += 1
            self.stop.wait(_PAUSE)
        return done, failed
