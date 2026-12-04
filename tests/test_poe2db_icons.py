"""New waystone artwork icons (cdn.poe2db.tw, WEBP). The user approved this source for icons only."""
from io import BytesIO

import pytest
from PIL import Image

from truediv import unique_catalog
from truediv.extra_arts import ExtraArtCatalog
from truediv.extra_catalog import load_extras, validate
from truediv.unique_catalog import UniqueItem, webp_to_png

POE2DB = "https://cdn.poe2db.tw/image/Art/2DItems/Maps/EndgameMaps/EndgameMap1.webp"


def _webp(size=(47, 47)) -> bytes:
    image = Image.new("RGBA", size, (200, 30, 30, 0))
    image.paste((10, 200, 10, 255), (5, 5, 30, 30))
    out = BytesIO()
    image.save(out, format="WEBP", lossless=True)
    return out.getvalue()


def _row(icon, **extra):
    return {"id": "waystone:Waystone (Tier 1) arte nova", "name": "Waystone (Tier 1)", "kind": "waystone",
            "width": 1, "height": 1, "icon": icon, "source": "poe2db", **extra}


def test_shipped_catalog_has_one_new_art_per_waystone_tier():
    rows = [r for r in load_extras() if "poe2db" in r["icon"]]
    assert len(rows) == 16 and {r["source"] for r in rows} == {"poe2db"}
    names = {r["name"] for r in rows}
    assert names == {f"Waystone (Tier {n})" for n in range(1, 17)}
    old = {r["name"] for r in load_extras() if r["id"].startswith("waystone:") and "poe2db" not in r["icon"]}
    assert names <= old  # same name entry: new artwork is a second artwork for the same tier


@pytest.mark.parametrize("icon", [
    "http://cdn.poe2db.tw/image/a.webp",  # no HTTPS
    "https://cdn.poe2db.tw/image/a.jpg",  # unsupported extension
    "https://web.poecdn.com/gen/image/a.webp",  # WEBP only from poe2db
    "https://evil.example.com/a.webp",  # host not in the list
    "https://cdn.poe2db.tw/image/a.webp?x=1",  # no query
])
def test_icon_hosts_and_extensions_are_restricted(icon):
    with pytest.raises(ValueError):
        validate(_row(icon))


def test_poe2db_webp_is_accepted():
    assert validate(_row(POE2DB))["icon"] == POE2DB


def test_webp_becomes_rgba_png_with_the_same_size():
    png = webp_to_png(_webp())
    with Image.open(BytesIO(png)) as image:
        assert image.format == "PNG" and image.mode == "RGBA" and image.size == (47, 47)
        assert image.getpixel((10, 10)) == (10, 200, 10, 255) and image.getpixel((40, 40))[3] == 0


@pytest.mark.parametrize("raw", [_webp((2000, 10)), b"RIFF0000WEBPlixo"])
def test_oversized_or_broken_webp_is_rejected(raw):
    with pytest.raises(ValueError):
        webp_to_png(raw)


def _catalog(tmp_path, monkeypatch, payload: bytes):
    monkeypatch.setattr(unique_catalog, "get_bytes", lambda url, limit, **kw: (payload, None))
    catalog = ExtraArtCatalog("https://feed.example.com", tmp_path)
    return catalog


def test_client_saves_the_poe2db_webp_icon_as_png(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path, monkeypatch, _webp())
    item = UniqueItem("waystone:Waystone (Tier 1) arte nova", "Waystone (Tier 1)", "", "ExtraWaystone", 1, 1, POE2DB)
    path = catalog.fetch_icon(item)
    assert path.suffix == ".png" and path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_client_refuses_webp_from_hosts_other_than_poe2db(tmp_path, monkeypatch):
    catalog = _catalog(tmp_path, monkeypatch, _webp())
    item = UniqueItem("waystone:X", "X", "", "ExtraWaystone", 1, 1,
                      "https://repoe-fork.github.io/poe2/Art/2DItems/Maps/X.png")
    with pytest.raises(ValueError):
        catalog.fetch_icon(item)
