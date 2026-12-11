import json

import pytest

from truediv.extra_catalog import EXTRA_PATH, load_extras, repoe_icon, repoe_uniques, validate
from truediv.price_feed import refresh
from truediv.unique_catalog import UniqueCatalog, parse_catalog
from test_price_feed import Market

REPOE_ICON = "https://repoe-fork.github.io/poe2/Art/2DItems/Amulets/Uniques/Talisman.png"


def _extra(**over):
    row = {"id": "unique:Patua", "name": "Patua", "kind": "unique", "width": 1, "height": 1, "icon": REPOE_ICON}
    return {**row, **over}


def test_validate_normalises_and_rejects_bad_rows():
    entry = validate(_extra(price_divine=2))
    assert entry["realm"] == "poe2" and entry["source"] == "manual" and entry["price_divine"] == 2.0
    for bad in (_extra(kind="weapon"), _extra(width=5), _extra(id="Patua"), _extra(icon="http://x.example.com/a.png"),
                _extra(icon="https://evil.example.com/a.png"), _extra(extra_field=1), _extra(price_divine=-1)):
        with pytest.raises(ValueError):
            validate(bad)


def test_shipped_extra_file_is_valid():
    assert isinstance(load_extras(EXTRA_PATH), list)


def test_repoe_importer_only_adds_names_the_catalog_does_not_have():
    payload = {
        "a": {"name": "Headhunter", "inventory_width": 2, "inventory_height": 1, "item_class": "Belt",
              "visual_identity": {"dds_file": "Art/2DItems/Belts/Uniques/Headhunter.dds"}},
        "b": {"name": "The Road Warrior", "inventory_width": 2, "inventory_height": 2, "item_class": "Boots",
              "visual_identity": {"dds_file": "Art/2DItems/Armours/Boots/Uniques/Road Warrior.dds"}},
        "c": {"name": "Broken", "inventory_width": 9, "inventory_height": 1, "visual_identity": {"dds_file": "x.dds"}},
    }
    rows = repoe_uniques(payload, {"Headhunter"})
    assert [r["name"] for r in rows] == ["The Road Warrior"]
    assert rows[0]["icon"] == repoe_icon("Art/2DItems/Armours/Boots/Uniques/Road Warrior.dds")
    assert "%20" in rows[0]["icon"] and rows[0]["source"] == "repoe"


@pytest.mark.usefixtures("feed_market_clock")
def test_feed_merges_extras_without_overriding_poe_ninja_and_drops_stale_repoe(tmp_path):
    market = Market()
    ninja_name = market.active  # the only unique the test poe.ninja quotes
    stale = validate(_extra(id="unique:Old Copy", name=ninja_name, source="repoe"))
    (tmp_path / "catalog.json").write_text(json.dumps({"schema_version": 1, "items": {stale["id"]: stale}}),
                                           encoding="utf-8")  # old RePoE copy
    extras = [validate(_extra(price_divine=3)),
              validate(_extra(id=f"unique:{ninja_name}", name=ninja_name, source="repoe"))]
    refresh(market, "auto", tmp_path, extras)
    catalog = json.loads((tmp_path / "catalog.json").read_text(encoding="utf-8"))["items"]
    prices = json.loads((tmp_path / "prices.json").read_text(encoding="utf-8"))["quotes"]
    assert catalog["unique:Patua"]["width"] == 1
    assert "unique:Old Copy" not in catalog  # poe.ninja now has this name: remove the copy
    assert catalog[f"unique:{ninja_name}"].get("source") != "repoe"  # and its entry wins
    manual = [q for q in prices.values() if q["item_id"] == "unique:Patua"]
    assert manual and manual[0]["value_divine"] == 3.0 and manual[0]["source"] == "manual"


def test_client_accepts_extra_entries_with_declared_size(tmp_path, monkeypatch):
    payload = {"schema_version": 1, "items": {
        "unique:Patua": validate(_extra()),
        "unique:Evil": {**validate(_extra(id="unique:Evil", name="Evil")), "icon": "https://evil.example.com/a.png"},
        "unique:NoRealm": {**validate(_extra(id="unique:NoRealm", name="NoRealm")), "realm": None},
    }}
    assert list(parse_catalog(payload)) == ["unique:Patua"]
    png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (212).to_bytes(4, "big") + (212).to_bytes(4, "big") + b"\0" * 8
    monkeypatch.setattr("truediv.unique_catalog.get_bytes", lambda url, limit, accept: (png, None))
    catalog = UniqueCatalog("https://feed.example.com", tmp_path)
    catalog.items = parse_catalog(payload)
    catalog.fetch_icon(catalog.items["unique:Patua"])
    item = catalog.items["unique:Patua"]
    assert (item.width, item.height) == (1, 1)  # 212 px does not become 4x4: the declared size wins
    assert catalog.measure_cached_icons() == 0


def test_oversized_extra_png_is_refused_without_image_decoding(tmp_path, monkeypatch):
    from PIL import Image

    from truediv.unique_catalog import UniqueItem

    png = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (2048).to_bytes(4, "big") * 2 + b"\0" * 8
    monkeypatch.setattr(Image, "open", lambda *_args: pytest.fail("oversized PNG must be refused at IHDR"))
    monkeypatch.setattr("truediv.unique_catalog.get_bytes", lambda url, limit, accept: (png, None))
    catalog = UniqueCatalog("https://feed.example.com", tmp_path)
    item = UniqueItem("unique:Example", "Example", "Amulet", "Accessories", 1, 1, REPOE_ICON)
    with pytest.raises(ValueError, match="dimens"):
        catalog.fetch_icon(item)
    assert not catalog.icon_path(item).exists()


def test_shipped_extras_include_the_inscribed_ultimatum_as_money():
    from truediv.extra_catalog import load_extras

    rows = {r["id"]: r for r in load_extras()}
    row = rows["monetary:Inscribed Ultimatum"]
    assert (row["name"], row["kind"], row["width"], row["height"]) == ("Inscribed Ultimatum", "monetary", 1, 1)
    assert row["icon"].startswith("https://repoe-fork.github.io/poe2/") and row["icon"].endswith(".png")
