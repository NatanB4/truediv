"""Connects cell review to optional upload of labeled crops.

Without the `label_upload` module or without consent, nothing leaves the machine. The crop is sent
as raw 64x64 pixels (never as the file), with a resolution from the contract's fixed list.
"""

from hashlib import sha256
from pathlib import Path
from typing import Callable


from truediv.image_file import read_image
from truediv.layout import grid_rect_for

try:  # The client may not be installed in this version.
    from truediv import label_format, label_upload
except ImportError:  # pragma: no cover - depends on the version in use
    label_format = label_upload = None

SOURCE = "return"  # Only cells from map returns are shown for labeling.


def make_uploader(base_url: str, install: str, enabled: Callable[[], bool]):
    """Upload client, or None if the module is absent or the URL is disabled."""
    if label_upload is None or not base_url or base_url == "off":
        return None
    return label_upload.LabelUploader(base_url, install, enabled=enabled)


def resolution_for(grid_height: int) -> str | None:
    """Resolution from the contract list with this grid height (width does not change the height)."""
    if label_format is None or grid_height <= 0:
        return None
    matches = []
    for text in label_format.RESOLUTIONS:
        width, height = (int(part) for part in text.split("x"))
        try:
            if abs(grid_rect_for(width, height).height - grid_height) <= 1:
                matches.append((width / height != 16 / 9, text))  # 16:9 first because it is the most common.
        except ValueError:
            continue
    return min(matches)[1] if matches else None


def catalog_version(fetched_at: str) -> str:
    """Quote date (ISO) in the contract's slug format: "2026-11-25"."""
    return fetched_at[:10]


def wire_id(item_id: str) -> str:
    """Item ID in the upload contract, which accepts only slugs. Currencies already use slugs. Uniques and extra valuables
    include the name in the key (`unique:Lioneye's Glare`, `tablet:Breach Precursor Tablet`) and use its slug, which the
    server knows (`label_intake._known_slugs`). Upload failed silently with the raw key (F11)."""
    return label_format.slugify(item_id.split(":", 1)[-1])


def sample(image: Path, item_id: str, quantity: int, fetched_at: str, grid_height: int):
    """`LabelSample` for the saved crop, or None if anything is outside the contract (no upload)."""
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
