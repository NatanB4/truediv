"""Readers in a folder with accented, Cyrillic, and Japanese characters give the same reading down to the last confidence digit.

Put the seed data in a temporary folder (never the data folder), with all the models and some of the icons. Build the
inventory image from the artwork itself. Previously, on Windows with an absolute path, all monetary item, gem, and
unique artwork returned `None`: no uniques, no monetary items, and no error.
"""
from pathlib import Path
import shutil
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from truediv import label_bridge, unique_ml
from truediv.base_catalog import BaseCatalog
from truediv.catalog import LocalCatalog
from truediv.contracts import GridRect
from truediv.extra_arts import ExtraArtCatalog
from truediv.gem_arts import GemArtLibrary
from truediv.image_file import read_image
from truediv.liquid_color import is_emotion
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import MoneyReader, money_arts
from truediv.money_variants import thumb
from truediv.unique_catalog import UniqueCatalog
from truediv.unique_catalog_fixes import size_fixes
from truediv.unique_head import HEAD_FILE, UniqueHead
from truediv.unique_reader import UniqueReader
from truediv.vision import InventoryReader

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "seed" / "data"
URL = "https://example.com"
NAME = "Usuário Ação/Привет мир/日本語"
RECT = GridRect(0, 0, 630, 262)
UNIQUES = (("Headhunter", 0, 0), ("Temporalis", 0, 3), ("Goldrim", 3, 0), ("Astramentis", 3, 4))
COINS = (("chaos", 0, 6), ("divine", 2, 6), ("regal", 4, 6))
GEM, OFFICIAL = (0, 8), (2, 8)


def _icons() -> tuple[set[Path], Path]:
    """Icons copied to the folder: those in the image, liquids, uniques without a class in the head, and a sample of the rest."""
    cache = SEED / "cache"
    uniques, official = UniqueCatalog(URL, cache), OfficialMoneyCatalog(cache).arts()
    head_icons = {cache / rel for rel in UniqueHead.load(SEED / "models" / HEAD_FILE).icons}
    named = {name for name, _, _ in UNIQUES} | {fix.name for fix in size_fixes()}
    items = sorted(uniques.items.values(), key=lambda i: i.id)
    new = [i for i in items if uniques.icon_path(i) not in head_icons][:3]
    keep = {uniques.icon_path(i) for i in [*items[::12], *new, *(i for i in items if i.name in named)]}
    keep |= {a.path for k, a in enumerate(official) if k % 12 == 0 or is_emotion(a.name)}
    keep |= {a.path for a in GemArtLibrary(cache).arts()[:30]} | {a.path for a in ExtraArtCatalog(URL, cache).arts()[:10]}
    bases = BaseCatalog(cache)
    keep |= {p for p in (bases.icon_path(i) for i in list(bases.items.values())[::120]) if p.exists()}
    return keep, cache


@pytest.fixture(scope="module")
def mini_seed(tmp_path_factory):
    """The same reduced seed data in an ASCII folder and one with accented, Cyrillic, and Japanese characters."""
    base = tmp_path_factory.mktemp("semente")
    plain = base / "plain"
    shutil.copytree(SEED / "models", plain / "models")
    keep, cache = _icons()
    lists = [p for p in cache.rglob("*.json")]
    for source in [*keep, *lists]:
        target = plain / "cache" / source.relative_to(cache)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copytree(ROOT / "data/cache/icons", plain / "cache/icons")
    shutil.copy2(ROOT / "data/cache/catalog.json", plain / "cache/catalog.json")
    shutil.copytree(plain, base / NAME)
    return base


def _grid(data: Path) -> np.ndarray:
    rng = np.random.default_rng(3)
    grid = np.clip(rng.normal(24, 3, (RECT.height, RECT.width, 3)), 0, 255).astype(np.uint8)

    def paste(path, row, col, w=1, h=1):
        (y0, y1), (x0, x1) = (round(row * 52.4), round((row + h) * 52.4)), (round(col * 52.5), round((col + w) * 52.5))
        icon = cv2.resize(read_image(path, cv2.IMREAD_UNCHANGED), (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
        alpha, cell = icon[:, :, 3:] / 255.0, np.full((y1 - y0, x1 - x0, 3), (52, 18, 16), np.float64)  # bluish background
        grid[y0:y1, x0:x1] = (icon[:, :, :3] * alpha + cell * (1 - alpha)).astype(np.uint8)

    cache = data / "cache"
    uniques, coins = UniqueCatalog(URL, cache), {i.id: i for i in LocalCatalog(cache).items()}
    for name, row, col in UNIQUES:
        item = next(i for i in uniques.items.values() if i.name == name)
        paste(uniques.icon_path(item), row, col, int(item.width), int(item.height))
    for item_id, row, col in COINS:
        paste(coins[item_id].icon_path, row, col)
    paste(GemArtLibrary(cache).arts()[5].path, *GEM)
    paste(next(a for a in OfficialMoneyCatalog(cache).arts() if a.kind == "Fragments").path, *OFFICIAL)
    return grid


def _number(x) -> str | None:
    return None if x is None else float(x).hex()


def _read(data: Path, grid: np.ndarray) -> dict:
    """Everything the readers report about the image, with full numeric values (no rounding)."""
    cache = data / "cache"
    catalog, uniques = LocalCatalog(cache), UniqueCatalog(URL, cache)
    extras = ExtraArtCatalog(URL, cache).arts() + GemArtLibrary(cache).arts()
    money = MoneyReader(money_arts(catalog.items(), BaseCatalog(cache), uniques, extras))
    coins, reader = InventoryReader(catalog), UniqueReader(data / "models", uniques, cache, money)
    reader.stop.set()  # the new-uniques thread does not compete with the direct call
    reader.ready_new_arts()
    decided, decide = [], reader._decide
    reader._decide = lambda *a, **k: decided.append(decide(*a, **k)) or decided[-1]
    result, inventory = reader.scan(grid, lambda cells: coins.read_positions(grid, RECT, cells))
    twins = reader.twins
    return {
        "coins": sorted((i.row, i.col, i.item_id, i.quantity, _number(i.confidence)) for i in result.items if i.item_id),
        "pieces": [((f := p.footprint).row, f.col, f.width, f.height, unique, p.names, _number(p.score), p.verdict.name,
                    hit and (hit.art.name, _number(hit.score), _number(hit.other), _number(hit.gem)))
                   for p, unique, hit in decided[-1]],
        "inventory": sorted((k, v.quantity) for k, v in inventory.items()),
        "whole_grid": sorted((i.row, i.col, i.item_id or "", _number(i.confidence)) for i in coins.read(grid, RECT).items),
        "money_arts": len(money.arts), "new_arts": len(reader.art.head.names),
        "templates": sum(reader.art.matcher._template(k) is not None for k in range(len(reader.art.head.names))),
        "liquids": {name: [v.tobytes() for v in refs] for name, refs in reader.liquids.ref.items()},
        "twin_colors": sum(twins._icon_color(row) is not None for row in range(len(money.arts))),
        "variant_thumbs": [None if (v := thumb(a.path)) is None else v.tobytes() for a in money.arts],
        "ensemble": [_number(reader.art.ensemble._ncc(grid[:52, :105], k)) for k in range(0, len(reader.art.ensemble.paths), 9)],
    }


@pytest.fixture(scope="module")
def expected(mini_seed):
    grid = _grid(mini_seed / "plain")
    return grid, _read(mini_seed / "plain", grid)


def test_reference_reads_something_of_each_kind(expected):
    """Without this, two empty readings would count as equal."""
    _, read = expected
    uniques = {names[0] for *_, unique, names, _, _, _ in read["pieces"] if unique}
    assert {"Headhunter", "Temporalis", "Goldrim", "Astramentis"} <= uniques
    assert {"chaos", "divine", "regal"} <= {item for _, _, item, *_ in read["coins"]}
    assert any(key.startswith("exchange:") for key, _ in read["inventory"])
    assert read["money_arts"] > 150 and read["templates"] > 60 and read["liquids"] and read["twin_colors"] > 150
    assert any(float.fromhex(v) > 0 for v in read["ensemble"]) and None not in read["variant_thumbs"]


@pytest.mark.parametrize("how", ["absolute", "relative"])
def test_readers_give_the_same_reading_in_a_folder_with_accents(mini_seed, expected, monkeypatch, how):
    grid, reference = expected
    monkeypatch.chdir(mini_seed)
    data = mini_seed / NAME if how == "absolute" else Path(NAME)
    assert _grid(data).tobytes() == grid.tobytes()
    read = _read(data, grid)
    assert {k: read[k] for k in read if read[k] != reference[k]} == {}
    fixed = list((data / "cache/.cache/uniques/fixed").glob("*.png"))  # the corrected icon was saved in this folder
    assert fixed and all(read_image(p, cv2.IMREAD_UNCHANGED).shape[2] == 4 for p in fixed)


@pytest.mark.parametrize("how", ["absolute", "relative"])
def test_the_other_users_of_images_read_in_a_folder_with_accents(mini_seed, monkeypatch, how):
    """Training on the examples, the labeled crop to upload, and the demo mode icon."""
    from truediv import demo_quality

    monkeypatch.chdir(mini_seed)
    data = mini_seed / NAME if how == "absolute" else Path(NAME)
    plain = mini_seed / "plain"
    icon = lambda base: next(a.path for a in OfficialMoneyCatalog(base / "cache").arts() if a.kind == "Fragments")  # noqa: E731
    refs = [[unique_ml.Reference("x", "monetary", 1, 1, icon(base))] for base in (plain, data)]
    made = [unique_ml.build_samples(r, per_item=2, seed=1)[1] for r in refs]
    assert len(made[0]) == 2 and [a.tobytes() for a in made[0]] == [a.tobytes() for a in made[1]]
    labels = [label_bridge.sample(icon(base), "chaos", 3, "2026-11-25T00:00:00+00:00", RECT.height) for base in (plain, data)]
    assert labels[0] is not None and labels[0] == labels[1]
    engine = next(c for c in vars(demo_quality).values() if isinstance(c, type) and "_unknown_icon" in vars(c))
    icons = []
    for base in (plain, data):
        catalog = LocalCatalog(base / "cache")
        icons.append(engine._unknown_icon(SimpleNamespace(catalog=catalog)))
    assert icons[0] is not None and icons[0].tobytes() == icons[1].tobytes()
