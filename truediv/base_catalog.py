"""Base catalog (normal, magic, and rare item art) for the unique-item experiment.

Source: RePoE (data extracted from the PoE 2 client), with the name, class, size
on the grid, and PNG art. Bases serve as non-unique references: if an item looks
more like a base than any unique item, it is not unique.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import logging
from pathlib import Path
from threading import Event
from urllib.parse import quote, urlsplit

from .catalog import _atomic_write
from .feed_http import ERRORS, get_bytes, get_json
from .png_header import png_dimensions

SOURCE = "https://repoe-fork.github.io/poe2"  # PoE 2 client data (PoE 1 uses a different path).
ICON_HOST = "repoe-fork.github.io"


def is_poe2_art(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == ICON_HOST and parts.path.startswith("/poe2/")
_LIST_MAX_BYTES = 16 * 1024 * 1024
_ICON_MAX_BYTES = 1024 * 1024
_PAUSE = 0.1
# All inventory art serves as a non-unique reference (equipment,
# waystones, soul cores, fragments, and so on), except for art that never appears as a standalone item.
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
        """Equipment spans multiple cells. Everything else (waystones, currency, and so on) is always 1x1."""
        return self.domain in {"item", "flask"}

    @property
    def icon_file(self) -> str:
        return sha256(self.icon_url.encode()).hexdigest() + ".png"


# The bundled base index can predate the league. Fill just these entries for existing installations.
_ASSASSIN_COINS = tuple(
    BaseItem(f"Metadata/Items/AssassinCoins/AssassinCoin{i}", "Prospero's Coin", "AssassinCoin", 1, 1,
             f"{SOURCE}/Art/2DItems/Jewels/ShadowProsperosCoin{i}.png", "item")
    for i in (1, 2)
)


def bases_with_assassin_coins(items: dict[str, BaseItem]) -> Iterable[BaseItem]:
    """Supply missing coin art references to the reader on installs with an older base index."""
    reader_items = items.copy()
    for coin in _ASSASSIN_COINS:
        reader_items.setdefault(coin.id, coin)
    return reader_items.values()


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
            url = f"{SOURCE}/{quote(dds.removesuffix('.dds'))}.png"  # Some paths contain spaces.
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

    def fetch_assassin_coin_icons(self) -> tuple[int, int]:
        """Refresh only the two missing Prospero's Coin icons during the installed app's art sync."""
        return self.fetch_missing_icons(self.items.get(coin.id, coin) for coin in _ASSASSIN_COINS)

    def fetch_missing_icons(self, items: Iterable[BaseItem] | None = None) -> tuple[int, int]:
        done = failed = 0
        for item in self.items.values() if items is None else items:
            if self.stop.is_set():
                break
            path = self.icon_path(item)
            if path.exists():
                continue
            try:
                if not is_poe2_art(item.icon_url):
                    raise ValueError("Arte que não é do PoE 2")
                raw, _ = get_bytes(item.icon_url, _ICON_MAX_BYTES, accept="image/png")
                png_dimensions(raw)
                self.icons.mkdir(parents=True, exist_ok=True)
                _atomic_write(path, raw)
                done += 1
            except ERRORS:
                failed += 1
            self.stop.wait(_PAUSE)
        return done, failed
