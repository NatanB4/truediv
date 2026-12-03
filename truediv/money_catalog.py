"""Catálogo monetário oficial: ícones e nomes atuais do trade do Path of Exile 2.

Fonte (autorizada pelo usuário): `https://www.pathofexile.com/api/trade2/data/static`,
o mesmo dado do site de trade. JSON de ~185 KB: categorias (Currency, Fragments, Runes,
Essences, Breach, Ritual, Delirium, Expedition, Vaal, Abyss, Verisium, UncutGems,
LineageSupportGems, Waystones) com id (o mesmo do poe.ninja), nome oficial e ícone no
web.poecdn.com (~640 PNG distintos).

Em tempo de uso o app lê o cache local (`<cache>/.cache/official_money/`). Quando o feed
publicar a seção `money_arts` no `/catalog.json`, ela substitui o download direto; até
lá, `python -m truediv.money_catalog sync --cache data/cache` popula o cache (1x por dia
basta; respeita ETag). Sem cache, o leitor segue com o catálogo do app e o RePoE.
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
_WRITE_FAILURES_MAX = 3  # gravações seguidas que falham: não é um ícone, é a pasta
_LOG = logging.getLogger(__name__)


def icon_file(image: str) -> str:
    """Nome do arquivo local do ícone: o hash do poecdn muda quando a arte muda."""
    parts = image.rstrip("/").split("/")
    return re.sub(r"\W+", "_", "_".join(parts[-2:]).removesuffix(".png")) + ".png"


def parse_static(payload: dict) -> list[tuple[str, str, str, str]]:
    """(categoria, id, nome, caminho do ícone) de cada entrada com ícone do poecdn."""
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
        """Artes monetárias oficiais com ícone em cache. O id vira o do poe.ninja (exchange:)."""
        out = []
        for group, item_id, name, image in self.rows:
            path = self.icons / icon_file(image)
            if path.exists():
                out.append(Art(name, True, "Waystone" if group == "Waystones" else group, path, f"exchange:{item_id}"))
        return out

    def sync(self) -> int:
        """Baixa o static (se mudou) e os ícones que faltam. Devolve quantos ícones novos. Ícone que não baixa ou não
        grava não derruba o resto; com o disco cheio ou a pasta negada, para na hora e levanta o erro do disco."""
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
                continue  # um ícone que falha não derruba o resto; tenta de novo no próximo sync
            if not raw or not raw.startswith(_PNG):
                continue
            try:
                write_atomic(target, raw)
            except OSError as error:  # fora do except da rede: com o disco cheio, baixava todos e não dizia nada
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
