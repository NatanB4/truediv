from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from test_money_reader import _grid_with, _icon
from test_split_pieces import _scan

from truediv import base_catalog
from truediv.base_catalog import SOURCE, BaseCatalog, BaseItem
from truediv.engine_reading import ReadingMixin
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.money_catalog import OfficialMoneyCatalog
from truediv.money_reader import MoneyReader, money_arts
from truediv.read_quality import Quality, assess
from truediv.runs import RunTracker
from truediv.segmenter import Footprint

COINS = [
    BaseItem(f"Metadata/Items/AssassinCoins/AssassinCoin{i}", "Prospero's Coin", "AssassinCoin", 1, 1,
             f"{SOURCE}/Art/2DItems/Jewels/ShadowProsperosCoin{i}.png", "item")
    for i in (1, 2)
]
BARYA = BaseItem("Barya", "Djinn Barya", "SanctumKey", 1, 1, f"{SOURCE}/Art/2DItems/Maps/SyntheticBarya.png")
RING = BaseItem("Ring", "Gold Ring", "Ring", 1, 1, f"{SOURCE}/Art/2DItems/Rings/SyntheticRing.png", "item")
ITEMS = [*COINS, BARYA, RING]


@pytest.mark.parametrize("item", ITEMS, ids=["coin1", "coin2", "barya", "ring"])
def test_single_item_on_return_is_complete_and_only_barya_is_loot(tmp_path, monkeypatch, item):
    bases = BaseCatalog(tmp_path)
    bases.icons.mkdir(parents=True)
    bases.path.write_text(json.dumps({"items": [asdict(base) for base in ITEMS]}), encoding="utf-8")
    icons = {base: _icon(17 + i) for i, base in enumerate(ITEMS)}
    for base, icon in icons.items():
        assert cv2.imwrite(str(bases.icon_path(base)), icon)

    money = MoneyReader(money_arts([], BaseCatalog(tmp_path), official=[]))
    frame = _grid_with(icons[item], 1, 3)
    frame[np.all(frame == (45, 16, 10), axis=2)] = (18, 18, 18)
    result, loot, _, reader = _scan(monkeypatch, [], {}, frame, footprint=Footprint(3, 1, 1, 1), money_reader=money)
    quality = assess(frame, result, reader.last_other_pieces, values=reader.last_value_pieces)
    assert quality.quality is Quality.COMPLETE
    assert list(loot) == (["money:Djinn Barya"] if item == BARYA else [])

    tracker = RunTracker()
    at = datetime(2026, 11, 25, tzinfo=UTC)
    tracker.snapshot({}, at)
    tracker.feed(AreaGenerated(at, "MapPit", 44))
    tracker.feed(AreaLoaded(at, "MapPit", 44))
    at += timedelta(minutes=5)
    tracker.feed(AreaGenerated(at, "HideoutRemidusMonastery_", 1))
    tracker.feed(AreaLoaded(at, "HideoutRemidusMonastery_", 1))
    tracker.snapshot(loot, at, complete=quality.complete)
    assert tracker.runs[-1].missing_segments == 0
    assert list(tracker.runs[-1].loot) == list(loot)


def test_installed_catalog_fetches_only_the_two_missing_base_icons(tmp_path, monkeypatch):
    engine = ReadingMixin()
    engine._init_money_art()
    engine.unique_reader = SimpleNamespace(catalog=None)
    engine.extra_arts = engine.gems = None
    engine.catalog = SimpleNamespace(items=list)
    urls = []

    def fetch(url, *_args, **_kwargs):
        urls.append(url)
        return cv2.imencode(".png", _icon(len(urls)))[1].tobytes(), None

    monkeypatch.setattr(base_catalog, "get_bytes", fetch)
    official = OfficialMoneyCatalog(tmp_path)
    monkeypatch.setattr(official, "sync", lambda: 0)
    sync = engine._sync_money_art(official, tmp_path)
    assert sync() == 2
    assert urls == [coin.icon_url for coin in COINS]
    reader = engine._money_updates.get_nowait().reader
    assert len(reader.arts) == 2
    assert {(art.name, art.money, art.kind) for art in reader.arts} == {
        ("Prospero's Coin", False, "AssassinCoin"),
    }
    assert sync() == 0
    assert len(urls) == 2 and engine._money_updates.empty()
