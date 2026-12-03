"""Liga a conferência de células ao envio opcional de recortes rotulados.

Sem o módulo `label_upload` (ou sem consentimento), nada sai da máquina. O recorte vai
como pixels crus 64x64 (nunca o arquivo), com a resolução da lista fixa do contrato.
"""

from hashlib import sha256
from pathlib import Path
from typing import Callable


from truediv.image_file import read_image
from truediv.layout import grid_rect_for

try:  # o cliente pode não estar instalado nesta versão
    from truediv import label_format, label_upload
except ImportError:  # pragma: no cover - depende da versão em uso
    label_format = label_upload = None

SOURCE = "return"  # só as células da volta de mapa ficam à vista para rotular


def make_uploader(base_url: str, install: str, enabled: Callable[[], bool]):
    """Cliente de envio, ou None sem o módulo ou com a URL desligada."""
    if label_upload is None or not base_url or base_url == "off":
        return None
    return label_upload.LabelUploader(base_url, install, enabled=enabled)


def resolution_for(grid_height: int) -> str | None:
    """Resolução da lista do contrato cuja grade tem esta altura (a largura não muda a altura)."""
    if label_format is None or grid_height <= 0:
        return None
    matches = []
    for text in label_format.RESOLUTIONS:
        width, height = (int(part) for part in text.split("x"))
        try:
            if abs(grid_rect_for(width, height).height - grid_height) <= 1:
                matches.append((width / height != 16 / 9, text))  # 16:9 primeiro: o mais comum
        except ValueError:
            continue
    return min(matches)[1] if matches else None


def catalog_version(fetched_at: str) -> str:
    """Data da cotação (ISO) no formato de slug do contrato: "2026-11-25"."""
    return fetched_at[:10]


def wire_id(item_id: str) -> str:
    """Id do item no contrato do envio, que só aceita slug. As moedas já são slugs; os únicos e os monetários extras
    têm o nome na chave (`unique:Lioneye's Glare`, `tablet:Breach Precursor Tablet`) e vão pelo slug do nome, que o
    servidor conhece (`label_intake._known_slugs`). Com a chave crua, o envio falhava calado (F11)."""
    return label_format.slugify(item_id.split(":", 1)[-1])


def sample(image: Path, item_id: str, quantity: int, fetched_at: str, grid_height: int):
    """`LabelSample` do recorte gravado, ou None se algo não cabe no contrato (não envia)."""
    if label_upload is None or label_format is None:
        return None
    item_id = wire_id(item_id)
    resolution = resolution_for(grid_height)
    version = catalog_version(fetched_at)
    crop = read_image(image)
    if crop is None or resolution is None or not label_format.SLUG.match(item_id) \
            or not label_format.SLUG.match(version) or not 0 <= quantity <= label_format.MAX_QUANTITY:
        return None
    pixels = label_upload.cell_pixels(crop)
    label_id = sha256(pixels + item_id.encode()).hexdigest()[:32]
    return label_upload.LabelSample(label_id, pixels, item_id, quantity, version, resolution, SOURCE)
