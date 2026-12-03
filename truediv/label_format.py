"""Contrato do envio de recortes rotulados: constantes e validação, sem dependências.

Servidor, cliente e `tools/import_labels.py` usam este módulo; o recorte viaja como
pixels crus (RGB 64x64), nunca como arquivo de imagem."""

import base64
import binascii
from hashlib import sha256
import re

SIDE = 64
PIXEL_BYTES = SIDE * SIDE * 3  # 12288
PIXELS_B64_CHARS = PIXEL_BYTES // 3 * 4  # 16384, sem padding
MAX_BODY_BYTES = 20 * 1024
MAX_QUANTITY = 9999
SOURCES = frozenset({"passive", "return"})
RESOLUTIONS = frozenset({
    "1280x720", "1366x768", "1440x900", "1600x900", "1680x1050", "1920x1080", "1920x1200",
    "2560x1080", "2560x1440", "2560x1600", "3440x1440", "3840x1600", "3840x2160",
})
LABEL_FIELDS = frozenset({"item_id", "quantity", "catalog_version", "resolution", "source", "pixels_b64"})
UPLOAD_FIELDS = LABEL_FIELDS | {"install_id"}
SLUG = re.compile(r"^[a-z0-9][a-z0-9\-]{0,63}$")
UUID4 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class InvalidLabel(ValueError):
    """Registro fora do contrato. A mensagem é só para log; o cliente recebe erro genérico."""


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:64]


def check_label(data: object, fields: frozenset[str] = LABEL_FIELDS) -> tuple[dict, bytes]:
    """Valida o esquema estrito (campo desconhecido ou faltando recusa) e devolve (rótulo, pixels)."""
    if not isinstance(data, dict) or set(data) != fields:
        raise InvalidLabel("campos")
    item_id, version, resolution, source = data["item_id"], data["catalog_version"], data["resolution"], data["source"]
    quantity, encoded = data["quantity"], data["pixels_b64"]
    if not isinstance(item_id, str) or not SLUG.match(item_id):
        raise InvalidLabel("item_id")
    if not isinstance(version, str) or not SLUG.match(version):
        raise InvalidLabel("catalog_version")
    if not isinstance(resolution, str) or resolution not in RESOLUTIONS:
        raise InvalidLabel("resolution")
    if not isinstance(source, str) or source not in SOURCES:
        raise InvalidLabel("source")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 0 <= quantity <= MAX_QUANTITY:
        raise InvalidLabel("quantity")
    if not isinstance(encoded, str) or len(encoded) != PIXELS_B64_CHARS:
        raise InvalidLabel("pixels_b64")
    try:
        pixels = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise InvalidLabel("pixels_b64") from error
    if len(pixels) != PIXEL_BYTES:
        raise InvalidLabel("pixels_b64")
    label = {key: data[key] for key in sorted(LABEL_FIELDS - {"pixels_b64"})}
    return label, pixels


def label_id(label: dict, pixels: bytes) -> str:
    """sha256 dos pixels mais o rótulo: nome do registro e chave de dedup, gerado por quem recebe."""
    meta = "|".join(str(label[key]) for key in ("item_id", "quantity", "catalog_version", "resolution", "source"))
    return sha256(pixels + b"\0" + meta.encode()).hexdigest()
