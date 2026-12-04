from datetime import UTC, datetime, timedelta

from truediv.extra_arts import ExtraArtCatalog, parse_extras
from truediv.money_reader import Art, MoneyPrices, exchange_id

NOW = datetime(2026, 11, 24, 20, 0, tzinfo=UTC)
POECDN_1X1 = ("https://web.poecdn.com/gen/image/WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvUHJlY3Vyc29yVGFibGV0cy9QcmVj"
              "dXJzb3JUYWJsZXRBYnlzcyIsInciOjEsImgiOjEsInNjYWxlIjoxLCJyZWFsbSI6InBvZTIifV0/478e9f6ae2/PrecursorTabletAbyss.png")
REPOE = "https://repoe-fork.github.io/poe2/Art/2DItems/Maps/EndgameMaps/EndgameMap15.png"


def _payload():
    return {"schema_version": 1, "items": {
        "tablet:Abyss Tablet": {"id": "tablet:Abyss Tablet", "name": "Abyss Tablet", "icon": POECDN_1X1},
        "waystone:Waystone (Tier 15)": {"id": "waystone:Waystone (Tier 15)", "name": "Waystone (Tier 15)",
                                        "icon": REPOE, "width": 1, "height": 1, "realm": "poe2"},
        "gem:Chain I": {"id": "gem:Chain I", "name": "Chain I", "icon": REPOE, "width": 1, "height": 1, "realm": "poe2"},
        "unique:Headhunter": {"id": "unique:Headhunter", "name": "Headhunter", "icon": POECDN_1X1},
        "waystone:quebrado": {"id": "waystone:quebrado", "name": "x", "icon": "http://exemplo.com/a.png"},
    }}


def test_parse_keeps_only_the_extra_kinds_and_valid_rows():
    items = parse_extras(_payload())
    assert set(items) == {"tablet:Abyss Tablet", "waystone:Waystone (Tier 15)", "gem:Chain I"}
    assert (items["tablet:Abyss Tablet"].width, items["tablet:Abyss Tablet"].height) == (1, 1)


def test_arts_mark_gems_as_not_money_and_need_the_icon(tmp_path):
    catalog = ExtraArtCatalog("https://feed.example.com", tmp_path)
    catalog.items = parse_extras(_payload())
    assert catalog.arts() == []  # without a downloaded icon, nothing is included
    for item in catalog.items.values():
        path = catalog.icon_path(item)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
    kinds = {a.name: (a.kind, a.money) for a in catalog.arts()}
    assert kinds == {"Abyss Tablet": ("Tablet", True), "Waystone (Tier 15)": ("Waystone", True),
                     "Chain I": ("SupportGem", False)}


def _quote(item_id, value, variant=None, corrupted=False, age=timedelta(hours=1)):
    return {"item_id": item_id, "value_divine": value, "variant": variant, "corrupted": corrupted,
            "fetched_at": (NOW - age).isoformat()}


def test_money_prices_by_name_by_id_and_by_poe_ninja_name(tmp_path):
    payload = {"quotes": {
        "1": _quote("tablet:abyss-tablet-rare", 0.75, "Rare"),
        "2": _quote("tablet:abyss-tablet-normal", 0.41, "Normal"),
        "3": _quote("tablet:Breach Tablet", 0.9, "Rare"),
        "4": _quote("tablet:Breach Tablet", 0.5, "Magic"),
        "5": _quote("exchange:vaal-siphoner", 0.0011),
        "6": _quote("exchange:kulemaks-invitation", 3.39),
        "7": _quote("tablet:Breach Tablet", 0.01, "Normal", corrupted=True),
        "8": _quote("exchange:kulemaks-invitation", 1.0, age=timedelta(days=9)),
    }}
    names = {"tablet:abyss-tablet-rare": "Abyss Tablet", "tablet:abyss-tablet-normal": "Abyss Tablet"}
    prices = MoneyPrices(payload, names, now=NOW)
    path = tmp_path / "x.png"
    assert prices.value(Art("Abyss Tablet", True, "Tablet", path, "tablet:abyss-tablet-rare")) == 0.41  # lower rarity
    assert prices.value(Art("Breach Tablet", True, "Tablet", path, "tablet:Breach Tablet")) == 0.5
    assert prices.value(Art("Vaal Siphoner", True, "IncubatorStackable", path)) == 0.0011
    assert prices.value(Art("Kulemak's Invitation", True, "MapFragment", path)) == 3.39
    assert prices.value(Art("Waystone (Tier 15)", True, "Waystone", path, "waystone:Waystone (Tier 15)")) == 0.0
    assert exchange_id("Kulemak's Invitation") == "exchange:kulemaks-invitation"
