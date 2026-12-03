"""Os moldes prontos dos testes (ready_catalog) não mudam o leitor: só deixam de montar de novo o que já está montado."""

from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ready_catalog import ROOT, ready_catalog
from synthetic_grids import grids
import test_engine_resilience
import test_late_read
import test_reopen_same_map
from truediv import vision
from truediv.catalog import LocalCatalog
from truediv.contracts import GridRect
from truediv.vision import InventoryReader

OPENERS = {"late_read": test_late_read.open_engine, "resilience": test_engine_resilience._engine,
           "reopen": test_reopen_same_map._engine}


@pytest.fixture
def opened(monkeypatch):
    """Os ícones abertos do disco, um por um (os moldes dos dígitos não são do catálogo)."""
    seen, real = [], vision.Image.open
    monkeypatch.setattr(vision.Image, "open", lambda path, *args: (seen.append(path) if "digits" not in str(path) else None, real(path, *args))[1])
    return seen


def parts(value, name=""):
    """Tudo o que um leitor guarda, aberto até os vetores e os valores simples."""
    if isinstance(value, np.ndarray):
        yield name, (value.dtype.str, value.shape, value.tobytes())
    elif isinstance(value, dict):
        for key in value:
            yield from parts(value[key], f"{name}[{key}]")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from parts(item, f"{name}[{index}]")
    elif type(value).__name__ in ("TwinResolver", "IconDetails", "InventoryReader"):
        skip = ("catalog", "_digit_lock", "_digit_knn", "_cell_cache", "_digit_memo", "cell_errors")
        for key in sorted(vars(value).keys() - set(skip)):
            yield from parts(vars(value)[key], f"{name}.{key}")
    else:
        yield name, repr(sorted(value) if isinstance(value, set) else value)


def ready():
    with ready_catalog():
        return InventoryReader(LocalCatalog(ROOT))


@pytest.mark.parametrize("opener", OPENERS.values(), ids=OPENERS)
def test_engine_of_the_tests_opens_no_icon_after_the_first(tmp_path, opened, opener):
    for name in "ab":
        (tmp_path / name).mkdir()
        engine = opener(tmp_path / name)
        assert type(engine.reader) is InventoryReader and len(engine.reader._tmpl_items) > 100
        engine.store.close()
        if name == "a":
            opened.clear()
    assert opened == []


def test_ready_reader_has_all_that_one_built_from_the_icons_has():
    ready()
    built, reader = dict(parts(InventoryReader(LocalCatalog(ROOT)))), dict(parts(ready()))
    assert built.keys() == reader.keys() and [key for key in built if built[key] != reader[key]] == []


def test_ready_reader_reads_a_grid_like_one_built_from_the_icons():
    ready()
    frame, expected = grids(1)[0]
    rect = GridRect(0, 0, frame.shape[1], frame.shape[0])
    found = [[(i.row, i.col, i.item_id, i.quantity, i.confidence) for i in reader.read(frame, rect).items]
             for reader in (InventoryReader(LocalCatalog(ROOT)), ready())]
    assert found[0] == found[1] and len(found[0]) >= len(expected) > 0


def test_what_one_reader_keeps_does_not_reach_the_next():
    first, second = ready(), ready()
    for name in ("_cell_cache", "_digit_memo", "_digit_lock", "cell_errors", "_tier_candidates", "_tmpl_items", "_twins"):
        assert vars(first)[name] is not vars(second)[name], name
    assert first._twins._pairs is not second._twins._pairs
    first._tmpl_items.clear()
    first._tier_candidates.clear()
    first._twins._pairs[0, 1] = None
    assert second._tmpl_items and second._tier_candidates and not second._twins._pairs
    assert ready()._tmpl_items and ready()._tier_candidates and not ready()._twins._pairs
    shared = [name for name, value in vars(first).items() if isinstance(value, np.ndarray) and value is vars(second)[name]]
    assert "_tmpl_vectors" in shared and not any(vars(first)[name].flags.writeable for name in shared)


def test_catalog_of_another_folder_is_built_from_its_icons_every_time(tmp_path, opened):
    icon = tmp_path / "a.png"
    item = next(iter(LocalCatalog(ROOT).items()))
    catalog = SimpleNamespace(items=lambda: [replace(item, icon_path=icon)])
    vectors = []
    for color in (40, 200):
        art = np.zeros((64, 64, 4), np.uint8)
        art[8:40, 8 + color // 8:56] = (color, 255 - color, 90, 255)
        cv2.imwrite(str(icon), art)
        with ready_catalog():
            vectors.append(InventoryReader(catalog)._tmpl_vectors)
    assert len(opened) == 2 and not np.array_equal(*vectors)


def test_other_prices_or_fewer_items_are_not_the_catalog_already_built():
    items = list(LocalCatalog(ROOT).items())
    dear = replace(items[0], value_divine=items[0].value_divine + 7)
    with ready_catalog():
        few = InventoryReader(SimpleNamespace(items=lambda: items[:5]))
        assert {item.id for item in few._tmpl_items} <= {item.id for item in items[:5]}
        InventoryReader(SimpleNamespace(items=lambda: items))
        priced = InventoryReader(SimpleNamespace(items=lambda: [dear, *items[1:]]))
    assert dear in priced._tmpl_items and items[0] not in priced._tmpl_items
