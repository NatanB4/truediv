"""Catálogo extra do feed: o que o poe.ninja PoE 2 não tem (arte, nome e tamanho).

Duas origens, mescladas pelo servidor no `/catalog.json` (o poe.ninja sempre vence
quando tem a mesma entrada):
- `extra_catalog.json`, versionado no repositório: entradas manuais (foil, gemas,
  waystones, únicos que faltam), cada uma validada por `validate`;
- importador do RePoE PoE 2 (`repoe_uniques`): únicos que existem nos dados do
  jogo mas ainda não aparecem no poe.ninja (sem preço: aparecem, não somam lucro).

Como adicionar um item à mão: acrescente um objeto em `extra_catalog.json` com
id, name, kind, width, height e icon (PNG HTTPS em web.poecdn.com ou
repoe-fork.github.io; cdn.poe2db.tw só para ícone, PNG ou WEBP — aprovado pelo
usuário para a arte nova dos waystones), opcionalmente base_type, price_divine,
note e source. O servidor publica no próximo ciclo; o cliente baixa o ícone
(WEBP vira PNG RGBA no cache) e passa a reconhecer.
"""

import json
from pathlib import Path
from urllib.parse import quote, urlsplit

from .feed_http import get_json

EXTRA_PATH = Path(__file__).with_name("extra_catalog.json")
REPOE = "https://repoe-fork.github.io/poe2"
# host -> extensões aceitas para o ícone (o poe2db publica WEBP)
ICON_HOSTS = {"web.poecdn.com": (".png",), "repoe-fork.github.io": (".png",), "cdn.poe2db.tw": (".webp", ".png")}
KINDS = {"unique", "foil", "gem", "monetary", "tablet", "waystone"}
_FIELDS = {"id", "name", "kind", "base_type", "width", "height", "icon", "price_divine", "note", "source"}
_REPOE_MAX_BYTES = 8 * 1024 * 1024


def validate(row: dict) -> dict:
    """Entrada normalizada; ValueError se faltar algo ou vier campo/valor fora do esperado."""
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
    """O RePoE publica cada .dds como .png no mesmo caminho (há caminhos com espaço)."""
    return f"{REPOE}/{quote(dds.removesuffix('.dds'))}.png"


def repoe_uniques(payload: dict, known_names: set[str]) -> list[dict]:
    """Únicos do RePoE cujo nome ainda não está no catálogo."""
    out = []
    for row in payload.values():
        name = str(row.get("name", "")).strip()
        dds = (row.get("visual_identity") or {}).get("dds_file")
        if not name or name in known_names or not dds or row.get("is_alternate_art"):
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
