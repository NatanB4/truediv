"""Local unique catalog: name, base, grid size, and cached icon.

Comes from the feed's cumulative `/catalog.json` and serves the reader for large
items. Read the size from the poecdn icon link, which encodes `w` and `h`.
The local catalog is cumulative too. Entries are never removed.
"""

import base64
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import logging
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

from .catalog import _atomic_write
from .feed_http import ERRORS, get_bytes, get_json, require_https

ICON_HOST = "web.poecdn.com"
# Extra catalog entries (uniques poe.ninja omits) include explicit width and
# height and a RePoE icon, at a different resolution (~106 px/cell).
EXTRA_ICON_HOSTS = {"repoe-fork.github.io", "cdn.poe2db.tw"}
WEBP_ICON_HOSTS = {"cdn.poe2db.tw"}  # Accept WEBP from this source only (cache it as RGBA PNG).
_ICON_MAX_PX = 1024
_CATALOG_MAX_BYTES = 16 * 1024 * 1024
_ICON_MAX_BYTES = 512 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_CELL_PX = 47  # Inventory cell in poecdn icons (scale 1).
_CHECK_SECONDS = 6 * 3600
_ICON_PAUSE = 0.2  # Rate limit for the CDN: ~5 icons per second.
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class UniqueItem:
    id: str
    name: str
    base_type: str
    category: str
    width: int
    height: int
    icon_url: str

    @property
    def icon_file(self) -> str:
        return sha256(self.icon_url.encode()).hexdigest() + ".png"


def grid_size(icon_url: str) -> tuple[int, int]:
    """Reads width and height (in cells) from a poecdn icon link."""
    parts = urlsplit(icon_url)
    if parts.scheme != "https" or parts.hostname != ICON_HOST or "/gen/image/" not in parts.path:
        raise ValueError("Ícone fora do poecdn")
    token = parts.path.split("/gen/image/", 1)[1].split("/", 1)[0]
    meta = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))[2]
    if meta.get("realm") != "poe2":  # Only PoE 2 items. Poecdn also serves PoE 1.
        raise ValueError("Ícone que não é do PoE 2")
    width, height = meta["w"], meta["h"]
    if not all(isinstance(v, int) and 1 <= v <= 4 for v in (width, height)):
        raise ValueError("Tamanho de grade inválido")
    return width, height


def _png_dimensions(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or not raw.startswith(_PNG) or raw[8:16] != b"\0\0\0\rIHDR":
        raise ValueError("PNG sem cabeçalho IHDR")
    return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")


def cells_from_png(raw: bytes) -> tuple[int, int]:
    """Actual grid size from the art. The link sometimes requests a different size (33 of 718)."""
    width, height = _png_dimensions(raw)
    cells = max(1, round(width / _CELL_PX)), max(1, round(height / _CELL_PX))
    if not all(1 <= c <= 4 for c in cells):
        raise ValueError("Arte com tamanho fora da grade")
    return cells


def _extra_size(row: dict) -> tuple[int, int]:
    """Declared size of an extra entry (icon outside poecdn)."""
    parts = urlsplit(str(row.get("icon", "")))
    if parts.scheme != "https" or parts.hostname not in EXTRA_ICON_HOSTS or row.get("realm") != "poe2":
        raise ValueError("Entrada extra sem ícone permitido ou sem realm poe2")
    width, height = row.get("width"), row.get("height")
    if not all(isinstance(v, int) and 1 <= v <= 4 for v in (width, height)):
        raise ValueError("Tamanho de grade inválido")
    return width, height


def _is_webp(raw: bytes) -> bool:
    return raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"


def webp_to_png(raw: bytes) -> bytes:
    """WEBP (poe2db) -> RGBA PNG, with a dimension limit. Raises ValueError if decoding fails."""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format != "WEBP" or max(image.size) > _ICON_MAX_PX:
                raise ValueError("WEBP inválido ou grande demais")
            out = BytesIO()
            image.convert("RGBA").save(out, format="PNG")
    except (UnidentifiedImageError, OSError) as error:
        raise ValueError("WEBP ilegível") from error
    return out.getvalue()


def _from_poecdn(url: str) -> bool:
    return urlsplit(url).hostname == ICON_HOST


def parse_catalog(payload: dict) -> dict[str, UniqueItem]:
    """Extracts valid uniques. Skips malformed entries without stopping the rest."""
    if payload.get("schema_version") != 1 or not isinstance(payload.get("items"), dict):
        raise ValueError("Catálogo do feed em formato desconhecido")
    uniques = {}
    for key, row in payload["items"].items():
        if not isinstance(row, dict) or not str(row.get("id", "")).startswith("unique:"):
            continue
        try:
            icon = str(row["icon"])
            width, height = grid_size(icon) if _from_poecdn(icon) else _extra_size(row)
            item = UniqueItem(str(row["id"]), str(row["name"]), str(row.get("base_type") or ""),
                              str(row.get("category") or ""), width, height, str(row["icon"]))
        except ERRORS:
            _LOG.debug("Único ignorado no catálogo: %s", key)
            continue
        uniques[item.id] = item
    return uniques


class UniqueCatalog:
    def __init__(self, base_url: str, directory: Path) -> None:
        require_https(base_url)
        self.url = base_url.rstrip("/") + "/catalog.json"
        self.directory = directory / ".cache" / "uniques"
        self.icons = self.directory / "icons"
        self.path = self.directory / "uniques.json"
        self.items: dict[str, UniqueItem] = {}
        self.etag: str | None = None
        self.stop = Event()
        self.load()

    def load(self) -> None:
        try:
            saved = json.loads(self.path.read_bytes())
            self.items = {row["id"]: UniqueItem(**row) for row in saved["items"]}
            self.etag = saved.get("etag") if isinstance(saved.get("etag"), str) else None
        except FileNotFoundError:
            return
        except ERRORS:
            _LOG.warning("Cache de únicos inválido; será baixado de novo.")
            self.items, self.etag = {}, None

    def _save(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        rows = [asdict(item) for item in sorted(self.items.values(), key=lambda item: item.id)]
        _atomic_write(self.path, json.dumps({"etag": self.etag, "items": rows}, ensure_ascii=False).encode())

    def sync(self) -> int:
        """Updates the list. Returns the number of new uniques added (0 on 304)."""
        payload, etag = get_json(self.url, _CATALOG_MAX_BYTES, etag=self.etag)
        if payload is None:
            return 0
        fresh = parse_catalog(payload)
        added = len(fresh.keys() - self.items.keys())
        for key, item in fresh.items():
            known = self.items.get(key)
            if known and known.icon_url == item.icon_url:
                item = replace(item, width=known.width, height=known.height)  # Preserves the size measured from the artwork.
            self.items[key] = item  # Cumulative: entries removed from the feed remain here.
        self.etag = etag
        self._save()
        return added

    def icon_path(self, item: UniqueItem) -> Path:
        return self.icons / item.icon_file

    def missing_icons(self) -> list[UniqueItem]:
        return [item for item in self.items.values() if not self.icon_path(item).exists()]

    def fetch_icon(self, item: UniqueItem) -> Path:
        poecdn = _from_poecdn(item.icon_url)
        if poecdn:
            grid_size(item.icon_url)  # Downloads only from poecdn or allowed extra sources.
        elif urlsplit(item.icon_url).hostname not in EXTRA_ICON_HOSTS:
            raise ValueError("Ícone fora das fontes permitidas")
        host = urlsplit(item.icon_url).hostname
        webp_ok = host in WEBP_ICON_HOSTS
        raw, _ = get_bytes(item.icon_url, _ICON_MAX_BYTES, accept="image/png,image/webp" if webp_ok else "image/png")
        if raw and webp_ok and _is_webp(raw):
            raw = webp_to_png(raw)
        if not raw or not raw.startswith(_PNG):
            raise ValueError("Ícone não é PNG")
        # Art-based size is used only for poecdn (47 px/cell). Extra art has a declared size.
        if poecdn:
            width, height = cells_from_png(raw)
        else:
            if not all(1 <= size <= _ICON_MAX_PX for size in _png_dimensions(raw)):
                raise ValueError("PNG com dimensões fora do limite")
            width, height = item.width, item.height
        self.icons.mkdir(parents=True, exist_ok=True)
        path = self.icon_path(item)
        _atomic_write(path, raw)
        if (width, height) != (item.width, item.height):
            self.items[item.id] = replace(item, width=width, height=height)
        return path

    def measure_cached_icons(self) -> int:
        """Checks dimensions of downloaded icons. Returns how many were corrected."""
        fixed = 0
        for item in list(self.items.values()):
            if not _from_poecdn(item.icon_url):
                continue  # Extra entries have declared sizes, since the artwork has a different resolution.
            try:
                cells = cells_from_png(self.icon_path(item).read_bytes()[:32])
            except (FileNotFoundError, *ERRORS):
                continue
            if cells != (item.width, item.height):
                self.items[item.id] = replace(item, width=cells[0], height=cells[1])
                fixed += 1
        if fixed:
            self._save()
        return fixed

    def fetch_missing_icons(self) -> tuple[int, int]:
        done = failed = 0
        for item in self.missing_icons():
            if self.stop.is_set():
                break
            try:
                self.fetch_icon(item)
                done += 1
            except ERRORS:
                failed += 1
            self.stop.wait(_ICON_PAUSE)
        if done:
            self._save()
        return done, failed

    def start(self, log) -> None:
        Thread(target=self._run, args=(log,), name="unique-catalog", daemon=True).start()

    def _run(self, log) -> None:
        while not self.stop.is_set():
            try:
                added = self.sync()
                self.measure_cached_icons()
                pending = len(self.missing_icons())
                if added or pending:
                    log(f"Catálogo de únicos: {len(self.items)} itens ({added} novos), baixando {pending} ícones.")
                    done, failed = self.fetch_missing_icons()
                    log(f"Ícones de únicos: {done} baixados, {failed} falharam, {len(self.missing_icons())} pendentes.")
            except ERRORS as error:
                _LOG.warning("Catálogo de únicos indisponível (%s). Mantendo o cache.", type(error).__name__)
            self.stop.wait(_CHECK_SECONDS)
