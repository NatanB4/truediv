"""Downloaded catalog art must pass the IHDR limit before it can be cached."""

from io import BytesIO
import json

import cv2
from PIL import Image
import pytest

from truediv import base_catalog, gem_arts, money_catalog


@pytest.fixture
def pngs(monkeypatch):
    buffer = BytesIO()
    Image.new("RGB", (8, 8)).save(buffer, format="PNG")
    small = buffer.getvalue()
    oversized = small[:16] + (1025).to_bytes(4, "big") + small[20:]

    def unexpected_decode(*args, **kwargs):
        pytest.fail("catalog downloads must inspect IHDR without decoding pixels")

    monkeypatch.setattr(Image, "open", unexpected_decode)
    monkeypatch.setattr(cv2, "imdecode", unexpected_decode)
    monkeypatch.setattr(cv2, "imread", unexpected_decode)
    return {"small": small, "oversized": oversized}


def repoe_rows(item_class):
    return {
        name: {"name": name, "item_class": item_class, "release_state": "released",
               "inventory_width": 1, "inventory_height": 1,
               "visual_identity": {"dds_file": f"Art/2DItems/{name}.dds"}}
        for name in ("small", "oversized")
    }


def stub_downloads(monkeypatch, module, rows, pngs):
    monkeypatch.setattr(module, "get_json", lambda *args, **kwargs: (rows, None))
    monkeypatch.setattr(module, "get_bytes", lambda url, *args, **kwargs: (pngs[url.rsplit("/", 1)[1][:-4]], None))


def test_base_download_checks_ihdr_before_caching(tmp_path, monkeypatch, pngs):
    stub_downloads(monkeypatch, base_catalog, repoe_rows("Belt"), pngs)
    monkeypatch.setattr(base_catalog, "_PAUSE", 0)
    catalog = base_catalog.BaseCatalog(tmp_path)
    assert catalog.sync() == 2
    assert catalog.fetch_missing_icons() == (1, 1)
    assert {row["id"] for row in json.loads(catalog.path.read_bytes())["items"]} == {"small", "oversized"}
    assert catalog.icon_path(catalog.items["small"]).read_bytes() == pngs["small"]
    assert not catalog.icon_path(catalog.items["oversized"]).exists()


def test_gem_download_checks_ihdr_before_caching(tmp_path, monkeypatch, pngs):
    stub_downloads(monkeypatch, gem_arts, repoe_rows("Active Skill Gem"), pngs)
    library = gem_arts.GemArtLibrary(tmp_path)
    assert library.sync() == (1, 1)
    assert (library.art_dir / "small.png").read_bytes() == pngs["small"]
    assert not (library.art_dir / "oversized.png").exists()


def test_money_download_checks_ihdr_before_caching(tmp_path, monkeypatch, pngs):
    rows = {"result": [{"id": "Currency", "entries": [
        {"id": name, "text": name, "image": f"/gen/image/{name}.png"} for name in pngs
    ]}]}
    stub_downloads(monkeypatch, money_catalog, rows, pngs)
    catalog = money_catalog.OfficialMoneyCatalog(tmp_path)
    assert catalog.sync() == 1
    art, = catalog.arts()
    assert art.name == "small" and art.path.read_bytes() == pngs["small"]
