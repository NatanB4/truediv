import base64
import io
import json
from urllib.error import HTTPError

import pytest

from truediv import feed_http
from truediv.unique_catalog import UniqueCatalog, grid_size, parse_catalog

def png(width_px, height_px):
    header = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
    return header + width_px.to_bytes(4, "big") + height_px.to_bytes(4, "big") + b"x" * 8


PNG = png(94, 47)  # 2x1, like Mageblood


def icon(name, w, h, host="web.poecdn.com", realm="poe2"):
    meta = [25, 14, {"f": f"2DItems/{name}", "w": w, "h": h, "scale": 1, "realm": realm}]
    token = base64.urlsafe_b64encode(json.dumps(meta).encode()).decode().rstrip("=")
    return f"https://{host}/gen/image/{token}/abc/{name}.png"


def catalog(*rows):
    items = {f"k{i}": row for i, row in enumerate(rows)}
    items["exchange"] = {"id": "exchange:chaos", "name": "Chaos Orb", "icon": None}
    return {"schema_version": 1, "items": items}


MAGEBLOOD = {"id": "unique:Mageblood Utility Belt", "name": "Mageblood", "base_type": "Utility Belt",
             "category": "UniqueAccessories", "icon": icon("Mageblood", 2, 1)}
KAOM = {"id": "unique:Kaom's Heart Conqueror Plate", "name": "Kaom's Heart", "base_type": "Conqueror Plate",
        "category": "UniqueArmours", "icon": icon("Kaom", 2, 3)}


class Response(io.BytesIO):
    def __init__(self, body, etag=None):
        super().__init__(body)
        self.headers = {"ETag": etag} if etag else {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def test_grid_size_comes_from_the_poecdn_link():
    assert grid_size(MAGEBLOOD["icon"]) == (2, 1)
    assert grid_size(KAOM["icon"]) == (2, 3)
    with pytest.raises(ValueError):
        grid_size(icon("Evil", 2, 1, host="evil.example.com"))
    with pytest.raises(ValueError):
        grid_size(icon("Huge", 9, 1))


def test_parse_keeps_only_valid_uniques():
    broken = {"id": "unique:Broken", "name": "Broken", "icon": "https://web.poecdn.com/nope.png"}
    uniques = parse_catalog(catalog(MAGEBLOOD, broken))
    assert list(uniques) == ["unique:Mageblood Utility Belt"]
    assert uniques["unique:Mageblood Utility Belt"].width == 2


def test_sync_is_cumulative_and_revalidates_with_etag(tmp_path, monkeypatch):
    responses = [
        Response(json.dumps(catalog(MAGEBLOOD, KAOM)).encode(), '"v1"'),
        Response(json.dumps(catalog(KAOM)).encode(), '"v2"'),  # Mageblood disappeared from the feed
    ]
    sent = []

    def fake_urlopen(request, timeout):
        sent.append(dict(request.header_items()))
        if responses:
            return responses.pop(0)
        raise HTTPError(request.full_url, 304, "Not Modified", {}, io.BytesIO())

    monkeypatch.setattr(feed_http, "urlopen", fake_urlopen)
    uniques = UniqueCatalog("https://feed.example.com", tmp_path)
    assert uniques.sync() == 2
    assert uniques.sync() == 0
    assert "unique:Mageblood Utility Belt" in uniques.items  # cumulative: it stays
    assert uniques.sync() == 0 and sent[-1].get("If-none-match") == '"v2"'
    reopened = UniqueCatalog("https://feed.example.com", tmp_path)
    assert len(reopened.items) == 2 and reopened.etag == '"v2"'


def test_icons_are_png_only_and_downloaded_once(tmp_path, monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if request.full_url.endswith("catalog.json"):
            return Response(json.dumps(catalog(MAGEBLOOD, KAOM)).encode(), '"v1"')
        return Response(PNG if "Mageblood" in request.full_url else b"<html>not an image</html>")

    monkeypatch.setattr(feed_http, "urlopen", fake_urlopen)
    monkeypatch.setattr("truediv.unique_catalog._ICON_PAUSE", 0)
    uniques = UniqueCatalog("https://feed.example.com", tmp_path)
    uniques.sync()
    assert uniques.fetch_missing_icons() == (1, 1)  # Kaom came as HTML: rejected
    mageblood = uniques.items["unique:Mageblood Utility Belt"]
    assert uniques.icon_path(mageblood).read_bytes() == PNG
    assert [item.name for item in uniques.missing_icons()] == ["Kaom's Heart"]
    before = len(calls)
    uniques.fetch_missing_icons()
    assert sum("Mageblood" in url for url in calls[before:]) == 0  # already cached


def test_catalog_url_must_be_https(tmp_path):
    with pytest.raises(ValueError):
        UniqueCatalog("http://feed.example.com", tmp_path)


def test_art_size_wins_when_the_link_disagrees(tmp_path, monkeypatch):
    apep = {"id": "unique:Apep", "name": "Apep's Supremacy", "base_type": "Shield",
            "category": "UniqueArmours", "icon": icon("Apep", 2, 3)}  # the link says 2x3

    def fake_urlopen(request, timeout):
        if request.full_url.endswith("catalog.json"):
            return Response(json.dumps(catalog(apep)).encode(), '"v1"')
        return Response(png(94, 94))  # artwork is 2x2

    monkeypatch.setattr(feed_http, "urlopen", fake_urlopen)
    monkeypatch.setattr("truediv.unique_catalog._ICON_PAUSE", 0)
    uniques = UniqueCatalog("https://feed.example.com", tmp_path)
    uniques.sync()
    uniques.fetch_missing_icons()
    assert (uniques.items["unique:Apep"].width, uniques.items["unique:Apep"].height) == (2, 2)
    reopened = UniqueCatalog("https://feed.example.com", tmp_path)
    assert reopened.items["unique:Apep"].height == 2  # saved


def test_only_poe2_items_enter_the_catalog():
    with pytest.raises(ValueError):
        grid_size(icon("Old", 2, 1, realm="poe1"))
    with pytest.raises(ValueError):
        grid_size(icon("NoRealm", 2, 1, realm=None))
    poe1 = {**MAGEBLOOD, "id": "unique:PoE1 Belt", "icon": icon("PoE1", 2, 1, realm="poe1")}
    assert list(parse_catalog(catalog(MAGEBLOOD, poe1))) == ["unique:Mageblood Utility Belt"]
