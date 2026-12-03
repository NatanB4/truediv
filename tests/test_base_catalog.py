from truediv.base_catalog import is_poe2_art, parse_bases


def row(name, dds, cls="Belt", w=2, h=1, state="released", domain="item"):
    return {"name": name, "item_class": cls, "inventory_width": w, "inventory_height": h,
            "release_state": state, "domain": domain, "visual_identity": {"dds_file": dds}}


def test_only_released_poe2_equipment_with_grid_size():
    bases = parse_bases({
        "belt": row("Heavy Belt", "Art/2DItems/Belts/Basetypes/Belt2.dds"),
        "unreleased": row("Old Belt", "Art/2DItems/Belts/Old.dds", state="unreleased"),
        "waystone": row("Waystone (Tier 15)", "Art/2DItems/Maps/EndgameMaps/EndgameMap15.dds", cls="Map", w=1, domain="area"),
        "gem": row("Fireball", "Art/2DItems/Gems/Fireball.dds", cls="Active Skill Gem", w=1),
        "huge": row("Huge", "Art/2DItems/Huge.dds", w=5),
    })
    assert sorted(bases) == ["belt", "waystone"]
    assert bases["belt"].icon_url == "https://repoe-fork.github.io/poe2/Art/2DItems/Belts/Basetypes/Belt2.png"


def test_art_must_come_from_the_poe2_data():
    assert is_poe2_art("https://repoe-fork.github.io/poe2/Art/2DItems/Belts/Belt2.png")
    assert not is_poe2_art("https://repoe-fork.github.io/Art/2DItems/Belts/Belt2.png")  # PoE 1
    assert not is_poe2_art("http://repoe-fork.github.io/poe2/Art/x.png")
    assert not is_poe2_art("https://evil.example.com/poe2/Art/x.png")


def test_art_paths_with_spaces_are_encoded():
    bases = parse_bases({"orb": row("Crusader's Exalted Orb", "Art/2DItems/Currency/Influence Exalts/CrusaderOrb.dds",
                                    cls="StackableCurrency", w=1)})
    assert bases["orb"].icon_url.endswith("/Influence%20Exalts/CrusaderOrb.png")
