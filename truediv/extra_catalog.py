"""Extra feed catalog: art, name, and size for items missing from poe.ninja PoE 2.

Two sources merged by the server into `/catalog.json` (poe.ninja always wins when
it has the same entry):
- `extra_catalog.json`, versioned in the repository: manual entries (foil, gems,
  waystones, missing uniques), each checked by `validate`.
- RePoE PoE 2 importer (`repoe_uniques`): uniques in the game data that
  do not appear on poe.ninja yet (without a price, so they are shown without adding to profit).

To add an item manually, append an object to `extra_catalog.json` with
id, name, kind, width, height, and icon (HTTPS PNG on web.poecdn.com or
repoe-fork.github.io. cdn.poe2db.tw only for icons, PNG or WEBP, approved by the
user for the new waystone art), optionally with base_type, price_divine,
note, and source. The server publishes it on the next cycle. The client downloads the icon
(converting WEBP to RGBA PNG in the cache) and begins recognizing it.
"""

import json
from pathlib import Path
from urllib.parse import quote, urlsplit

from .feed_http import get_json

EXTRA_PATH = Path(__file__).with_name("extra_catalog.json")
REPOE = "https://repoe-fork.github.io/poe2"
# Host -> accepted icon extensions (poe2db publishes WEBP).
ICON_HOSTS = {"web.poecdn.com": (".png",), "repoe-fork.github.io": (".png",), "cdn.poe2db.tw": (".webp", ".png")}
KINDS = {"unique", "foil", "gem", "monetary", "tablet", "waystone"}
_FIELDS = {"id", "name", "kind", "base_type", "width", "height", "icon", "price_divine", "note", "source"}
_REPOE_MAX_BYTES = 8 * 1024 * 1024


def validate(row: dict) -> dict:
    """Normalized entry. Raises ValueError if anything is missing or a field or value is unexpected."""
    if not isinstance(row, dict) or set(row) - _FIELDS:
        raise ValueError(f"Campos inválidos: {sorted(set(row) - _FIELDS) if isinstance(row, dict) else row}")
    kind, width, height = row.get("kind"), row.get("width"), row.get("height")
    if kind not in KINDS:
        raise ValueError(f"Tipo desconhecido: {kind}")
    if not all(isinstance(v, int) and 1 <= v <= 4 for v in (width, height)):
        raise ValueError("Tamanho de grade inválido")
    item_id, name, icon = str(row.get("id", "")), str(row.get("name", "")).strip(), str(row.get("icon", ""))
    prefix = "unique" if kind in {"unique", "foil"} else kind
    if not item_id.startswith(prefix + ":") or not name:
        raise ValueError(f"id deve começar com '{prefix}:' e ter nome: {item_id}")
    parts = urlsplit(icon)
    allowed = ICON_HOSTS.get(parts.hostname or "", ())
    if parts.scheme != "https" or parts.username or parts.query or not allowed or not parts.path.lower().endswith(allowed):
        raise ValueError(f"Ícone precisa ser HTTPS de {sorted(ICON_HOSTS)} com extensão permitida: {icon}")
    price = row.get("price_divine")
    if price is not None and (not isinstance(price, (int, float)) or price < 0):
        raise ValueError("price_divine inválido")
    return {
        "id": item_id, "source_id": item_id.split(":", 1)[1], "name": name, "kind": kind,
        "category": "Extra" + kind.capitalize(), "base_type": row.get("base_type") or None,
        "icon": icon, "width": width, "height": height, "realm": "poe2",
        "source": row.get("source") or "manual", "note": row.get("note"),
        **({"price_divine": float(price)} if price is not None else {}),
    }


def load_extras(path: Path = EXTRA_PATH) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [validate(row) for row in data["items"]]


def repoe_icon(dds: str) -> str:
    """RePoE publishes each .dds as a .png at the same path (some paths include spaces)."""
    return f"{REPOE}/{quote(dds.removesuffix('.dds'))}.png"


def repoe_uniques(payload: dict, known_names: set[str]) -> list[dict]:
    """RePoE uniques whose names are not in the catalog yet."""
    out = []
    for row in payload.values():
        if not isinstance(row, dict):
            continue
        name = str(row.get("name", "")).strip()
        art = row.get("visual_identity")
        dds = art.get("dds_file") if isinstance(art, dict) else None
        if not name or name in known_names or not isinstance(dds, str) or not dds or row.get("is_alternate_art"):
            continue
        try:
            out.append(validate({
                "id": f"unique:{name}", "name": name, "kind": "unique", "base_type": row.get("item_class"),
                "width": row.get("inventory_width"), "height": row.get("inventory_height"),
                "icon": repoe_icon(dds), "source": "repoe",
            }))
        except ValueError:
            continue
    return out


def fetch_repoe_uniques() -> dict:
    payload, _ = get_json(f"{REPOE}/uniques.min.json", _REPOE_MAX_BYTES)
    if not isinstance(payload, dict):
        raise ValueError("uniques.min.json do RePoE em formato inesperado")
    return payload
