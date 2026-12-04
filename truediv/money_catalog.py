"""Official currency catalog: current Path of Exile 2 trade icons and names.

Source (authorized by the user): `https://www.pathofexile.com/api/trade2/data/static`,
the same data used by the trade site. ~185 KB JSON with categories (Currency, Fragments, Runes,
Essences, Breach, Ritual, Delirium, Expedition, Vaal, Abyss, Verisium, UncutGems,
LineageSupportGems, Waystones), ID (same as poe.ninja), official name, and icon on
web.poecdn.com (~640 distinct PNGs).

At runtime the app reads the local cache (`<cache>/.cache/official_money/`). When the feed
publishes `money_arts` in `/catalog.json`, it replaces the direct download. Until then,
`python -m truediv.money_catalog sync --cache data/cache` populates the cache (once a day is
enough, and it honors ETag). Without a cache, the reader uses the app catalog and RePoE.
"""

import argparse
import errno
import json
import logging
import re
from pathlib import Path

from .feed_http import ERRORS, get_bytes, get_json
from .image_file import write_atomic
from .money_reader import Art

URL = "https://www.pathofexile.com/api/trade2/data/static"
CDN = "https://web.poecdn.com"
_STATIC_MAX_BYTES = 4 * 1024 * 1024
_ICON_MAX_BYTES = 512 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_WRITE_FAILURES_MAX = 3  # Consecutive write failures indicate a folder problem rather than a single icon problem.
_LOG = logging.getLogger(__name__)


def icon_file(image: str) -> str:
    """Local icon filename. The poecdn hash changes when the art changes."""
    parts = image.rstrip("/").split("/")
    return re.sub(r"\W+", "_", "_".join(parts[-2:]).removesuffix(".png")) + ".png"


def parse_static(payload: dict) -> list[tuple[str, str, str, str]]:
    """(category, ID, name, icon path) for each entry with a poecdn icon."""
    rows = []
    for group in payload.get("result", []):
        for entry in group.get("entries", []):
            image, name, item_id = entry.get("image"), entry.get("text"), entry.get("id")
            if isinstance(image, str) and image.startswith("/gen/image/") and isinstance(name, str) \
                    and isinstance(item_id, str) and name and not name.startswith("[DNT"):
                rows.append((str(group.get("id", "")), item_id, name, image))
    return rows


class OfficialMoneyCatalog:
    def __init__(self, cache: Path) -> None:
        self.directory = Path(cache) / ".cache" / "official_money"
        self.icons = self.directory / "icons"
        self.path = self.directory / "static.json"
        self.etag: str | None = None
        self.rows: list[tuple[str, str, str, str]] = []
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.rows = parse_static(saved["payload"])
            self.etag = saved.get("etag")
        except (FileNotFoundError, *ERRORS):
            self.rows = []

    def arts(self) -> list[Art]:
        """Official currency art with cached icons. Use the poe.ninja ID (exchange:)."""
        out = []
        for group, item_id, name, image in self.rows:
            path = self.icons / icon_file(image)
            if path.exists():
                out.append(Art(name, True, "Waystone" if group == "Waystones" else group, path, f"exchange:{item_id}"))
        return out

    def sync(self) -> int:
        """Downloads static data if changed and any missing icons. Returns the number of new icons. A failed icon download or write
        does not stop the rest. A full disk or denied directory stops immediately and raises the disk error."""
        payload, etag = get_json(URL, _STATIC_MAX_BYTES, etag=self.etag)
        if payload is not None:
            rows = parse_static(payload)
            if not rows:
                raise ValueError("trade2 static sem entradas reconhecíveis")
            self.directory.mkdir(parents=True, exist_ok=True)
            write_atomic(self.path, json.dumps({"etag": etag, "payload": payload}, ensure_ascii=False).encode())
            self.rows, self.etag = rows, etag
        self.icons.mkdir(parents=True, exist_ok=True)
        added = failures = 0
        for image in sorted({row[3] for row in self.rows}):
            target = self.icons / icon_file(image)
            if target.exists():
                continue
            try:
                raw, _ = get_bytes(CDN + image, _ICON_MAX_BYTES, accept="image/png")
            except ERRORS:
                continue  # One icon failing does not stop the others. Retry on the next sync.
            if not raw or not raw.startswith(_PNG):
                continue
            try:
                write_atomic(target, raw)
            except OSError as error:  # Outside the network exception handler. A full disk used to let all downloads run without reporting the failure.
                failures += 1
                _LOG.warning("Ícone monetário %s não foi gravado (%s, errno %s).", target.name, type(error).__name__, error.errno)
                if error.errno == errno.ENOSPC or failures >= _WRITE_FAILURES_MAX:
                    raise
                continue
            failures = 0
            added += 1
        return added


def main() -> int:
    parser = argparse.ArgumentParser(description="Catálogo monetário oficial (trade2 static) em cache local")
    parser.add_argument("command", choices=["sync"])
    parser.add_argument("--cache", type=Path, default=Path("data/cache"))
    args = parser.parse_args()
    catalog = OfficialMoneyCatalog(args.cache)
    added = catalog.sync()
    print(f"{len(catalog.rows)} entradas oficiais, {len(catalog.arts())} com ícone ({added} novos)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
