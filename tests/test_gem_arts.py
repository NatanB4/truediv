import json

from truediv.gem_arts import GemArtLibrary, gem_index


def test_index_keeps_only_released_skill_support_and_meta_gems():
    payload = {
        "a": {"name": "Ice Nova", "item_class": "Active Skill Gem", "release_state": "released",
              "visual_identity": {"dds_file": "Art/2DItems/Gems/IceNovaSkillGem.dds"}},
        "b": {"name": "Chain I", "item_class": "Support Skill Gem", "release_state": "released",
              "visual_identity": {"dds_file": "Art/2DItems/Gems/Support/Chain I.dds"}},
        "c": {"name": "Old Gem", "item_class": "Active Skill Gem", "release_state": "unreleased",
              "visual_identity": {"dds_file": "Art/2DItems/Gems/Old.dds"}},
        "d": {"name": "Divine Orb", "item_class": "StackableCurrency", "release_state": "released",
              "visual_identity": {"dds_file": "Art/2DItems/Currency/Divine.dds"}},
    }
    index = gem_index(payload)
    assert set(index) == {"IceNovaSkillGem", "Chain_I"}
    assert index["Chain_I"][:2] == ("Chain I", "Support Skill Gem")


def test_arts_are_not_money_and_need_the_downloaded_art(tmp_path):
    lib = GemArtLibrary(tmp_path)
    lib.directory.mkdir(parents=True)
    lib.index_path.write_text(json.dumps({"IceNovaSkillGem": ["Ice Nova", "Active Skill Gem"],
                                          "Chain_I": ["Chain I", "Support Skill Gem"]}), encoding="utf-8")
    lib.art_dir.mkdir()
    (lib.art_dir / "IceNovaSkillGem.png").write_bytes(b"png")
    arts = lib.arts()
    assert [(a.name, a.money, a.kind) for a in arts] == [("Ice Nova", False, "Gem")]
