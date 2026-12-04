from threading import Lock
from types import SimpleNamespace

import cv2
import numpy as np

from truediv.unique_catalog import UniqueItem
from truediv.unique_ensemble import Ensemble
from truediv.unique_head import UniqueHead
from truediv.unique_prototypes import NewArt, Prototypes, build, extend_head, pending
from truediv.unique_reader import UniqueReader


class _Catalog:
    def __init__(self, cache, items):
        self.cache = cache
        self.items = {i.id: i for i in items}

    def icon_path(self, item):
        return self.cache / ".cache" / "uniques" / "icons" / item.icon_file


def _item(key, name, url, w=1, h=1):
    return UniqueItem(key, name, "Base", "Cat", w, h, url)


def _icon(path, alpha=True, color=(40, 120, 200)):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.zeros((47, 47, 4 if alpha else 3), np.uint8)
    img[8:40, 8:40, :3] = color
    if alpha:
        img[8:40, 8:40, 3] = 255
    cv2.imwrite(str(path), img)
    return path


def _relative(catalog, item):
    return catalog.icon_path(item).relative_to(catalog.cache).as_posix()


def test_pending_finds_new_arts_new_names_and_waits_for_missing_icons(tmp_path):
    old = _item("a", "Old", "https://x/a.png")
    alias = _item("d", "Alias", "https://x/a.png")
    new = _item("b", "Thunderstep", "https://x/b.png", 2, 2)
    twin1, twin2 = _item("e", "Twin One", "https://x/e.png"), _item("f", "Twin Two", "https://x/e.png")
    later = _item("c", "Not Yet", "https://x/c.png")
    catalog = _Catalog(tmp_path, [old, alias, new, twin1, twin2, later])
    for item in (old, new, twin1):
        _icon(catalog.icon_path(item))
    arts, renamed = pending([_relative(catalog, old)], [["Old"]], catalog, tmp_path)
    assert renamed == {0: ["Alias"]}
    assert sorted((a.names, a.size) for a in arts) == [(["Thunderstep"], (2, 2)), (["Twin One", "Twin Two"], (1, 1))]
    assert not any("Not Yet" in a.names for a in arts)  # no icon yet: next round
    skip = {a.icon for a in arts}
    assert pending([_relative(catalog, old)], [["Old"]], catalog, tmp_path, skip)[0] == []


class _Embedder:
    def embed(self, images):
        return np.stack([np.concatenate([img.reshape(-1, 3).mean(axis=0), [img.shape[0]]]) for img in images])


class _Head:
    proxies = np.zeros((2, 4), np.float32)

    @staticmethod
    def project(features):
        return features / np.linalg.norm(features, axis=1, keepdims=True)


def test_build_is_deterministic_and_skips_icons_without_alpha(tmp_path):
    good = NewArt("g.png", _icon(tmp_path / "g.png"), ["Good"], (1, 1))
    flat = NewArt("f.png", _icon(tmp_path / "f.png", alpha=False), ["Flat"], (1, 1))
    first, bad = build([good, flat], {}, _Head(), None, _Embedder())
    again, _ = build([good], {}, _Head(), None, _Embedder())
    assert [a.names for a in first.arts] == [["Good"]] and [a.names for a in bad] == [["Flat"]]
    assert first.head.shape == (1, 4) and np.isclose(np.linalg.norm(first.head[0]), 1)
    np.testing.assert_array_equal(first.head, again.head)


def _small_head():
    return UniqueHead(np.zeros((4, 3), np.float32), np.zeros(3, np.float32), np.zeros((3, 2), np.float32),
                      np.zeros(2, np.float32), np.eye(2, dtype=np.float32), [["A"], ["B"]],
                      np.array(["unique", "base"]), np.array([[1, 1], [2, 2]]), ["a.png", "b.png"])


def test_extend_head_appends_at_the_end_and_keeps_old_indices():
    art = NewArt("n.png", None, ["New One"], (2, 2))
    protos = Prototypes([art], {1: ["B Alias"]}, np.array([[0.6, 0.8]], np.float32), None)
    head = extend_head(_small_head(), protos)
    assert head.names == [["A"], ["B", "B Alias"], ["New One"]]
    assert list(head.kinds) == ["unique", "base", "unique"] and head.icons[-1] == "n.png"
    assert head.sizes.tolist() == [[1, 1], [2, 2], [2, 2]] and head.proxies.shape == (3, 2)


def test_ensemble_extend_maps_the_new_art_to_the_app_index(tmp_path):
    ensemble = object.__new__(Ensemble)
    w1, b1, w2, b2 = np.eye(3, dtype=np.float32), np.zeros(3, np.float32), np.eye(3, dtype=np.float32), np.zeros(3, np.float32)
    ensemble.heads = [(w1, b1, w2, b2, np.array([[1, 0, 0]], np.float32))] * 3
    ensemble.meta = [{"name": "A", "kind": "unique", "w": 1, "h": 1}]
    ensemble.sizes, ensemble.unique, ensemble.paths, ensemble.to_app = np.array([[1, 1]]), np.array([True]), [tmp_path], [0]
    ensemble.trained = 1
    ensemble.extend([np.array([[0, 1, 0]], np.float32)] * 3, ["New"], np.array([[1, 1]]), [tmp_path], [5])
    sims = ensemble.similarities(np.array([[0.0, 1.0, 0.0]]))
    # the most similar prototype is added without removing trained artwork from the list
    assert sims.shape == (1, 2) and ensemble.recall_candidates(sims[0], (1, 1), top=1) == [0, 5]


def test_prototypes_only_add_to_the_shortlist_never_push_trained_arts_out():
    from truediv.footprint import TOP, UniqueArt

    art = object.__new__(UniqueArt)
    art.trained = 5
    ok = np.ones(7, bool)
    row = np.array([0.5, 0.4, 0.3, 0.2, 0.1, 0.9, 0.35])  # prototypes: 5 (first overall) and 6 (fourth)
    ranked, first = art._rank(row, ok)
    assert ranked == [0, 1, 2, 5, 3, 4, 6] and first == TOP + 1  # 5 at first NCC; 6 only in the cascade
    ok[5:] = False
    assert art._rank(row, ok) == ([0, 1, 2, 3, 4], TOP)  # no prototype of that size: as before


def test_reader_prepares_each_art_once_and_applies_between_captures(tmp_path):
    item = _item("b", "Thunderstep", "https://x/b.png")
    catalog = _Catalog(tmp_path, [item])
    _icon(catalog.icon_path(item))
    applied = []
    reader = object.__new__(UniqueReader)
    reader.art = SimpleNamespace(head=_Head(), ensemble=None, extend=applied.append)
    reader.art.head.icons, reader.art.head.names = [], []
    reader.catalog, reader._cache, reader.embedder = catalog, tmp_path, _Embedder()
    reader._arts_lock, reader._prepare_lock, reader._queued = Lock(), Lock(), set()
    assert reader.prepare_new_arts() == 1
    assert reader.prepare_new_arts() == 0  # previous batch pending
    reader._apply_new_arts()
    reader._apply_new_arts()
    assert len(applied) == 1 and applied[0].arts[0].names == ["Thunderstep"]
    assert reader.prepare_new_arts() == 0  # already queued: do not add again


def test_icon_under_a_linked_cache_subfolder_still_counts_as_inside_the_cache(tmp_path):
    """Worktree with `data/cache/.cache` linked (junction) to the real folder. `resolve()` put the icon outside the cache
    folder, so no new artwork got a prototype and new uniques silently disappeared (measurement samples, 2026-11-27)."""
    import os
    import sys

    import pytest

    from truediv.unique_prototypes import _relative

    real, cache = tmp_path / "real", tmp_path / "wt" / "cache"
    (real / "icons").mkdir(parents=True)
    cache.mkdir(parents=True)
    (real / "icons" / "a.png").write_bytes(b"x")
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(real), str(cache / ".cache"))
        else:
            os.symlink(real, cache / ".cache", target_is_directory=True)
    except OSError:
        pytest.skip("sem permissão para criar a ligação")
    assert _relative(cache / ".cache" / "icons" / "a.png", cache) == ".cache/icons/a.png"
    assert _relative(tmp_path / "fora.png", cache) is None


def test_catalog_size_fix_adds_the_art_in_the_frame_the_game_draws(tmp_path, monkeypatch):
    """Threaded Light (measurement sample): catalog says 2x2 and game occupies 2x3. The versioned correction
    (unique_catalog_fixes.json) creates the right frame with the icon at the same scale and enters as new artwork."""
    from truediv import unique_catalog_fixes as fixes
    from truediv import unique_prototypes

    assert all(fix.name and fix.size for fix in fixes.size_fixes())  # the versioned file loads and includes a reason
    icons = tmp_path / "uniques" / "icons"
    icons.mkdir(parents=True)
    rgba = np.zeros((94, 94, 4), np.uint8)
    rgba[10:80, 20:70] = (40, 90, 200, 255)
    cv2.imwrite(str(icons / "a.png"), rgba)
    item = SimpleNamespace(id="unique:x", name="Tall Focus", width=2, height=2)
    catalog = SimpleNamespace(items={item.id: item}, icon_path=lambda i: icons / "a.png")
    monkeypatch.setattr(unique_prototypes, "size_fixes", lambda: (fixes.SizeFix("Tall Focus", (2, 3), 18),))
    arts, _ = pending([".cache/known.png"], [["Known"]], catalog, tmp_path)
    fixed = [a for a in arts if a.size == (2, 3)]
    assert len(fixed) == 1 and fixed[0].names == ["Tall Focus"]
    out = cv2.imread(str(fixed[0].path), cv2.IMREAD_UNCHANGED)
    assert out.shape == (141, 94, 4) and (out[18:112] == rgba).all() and not out[:18].any() and not out[112:].any()
    assert fixes.refit(np.zeros((150, 94, 4), np.uint8), (2, 3)) is None  # does not fit: the correction would be wrong
    assert any(a.size == (2, 2) and a.names == ["Tall Focus"] for a in arts)  # the catalog artwork remains
