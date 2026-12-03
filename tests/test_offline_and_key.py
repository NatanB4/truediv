"""L9 (modo sem rede com o leitor inteiro), L1 (tecla do inventário só com confirmação) e state.health."""

from datetime import datetime, timezone
import json

import pytest

from truediv import engine as engine_module
from truediv import engine_feeds
from truediv import windows_capture as wc
from truediv.engine_health import Health
from truediv.log_watcher import ClientTail
from truediv.price_client import DEFAULT_URL, PriceFeedClient
from truediv.unique_catalog import UniqueCatalog, UniqueItem

NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)


def _prices():
    quotes = {"a": {"item_id": "exchange:chaos", "value_divine": 0.07, "fetched_at": NOW.isoformat()}}
    return {"schema_version": 1, "league": "Runes of Aldur", "source": "poe.ninja", "fetched_at": NOW.isoformat(),
            "exalted_per_divine": 400.0, "quotes": quotes}


def _seed_cache(cache):
    client = PriceFeedClient(DEFAULT_URL, "Runes of Aldur", cache)
    client.path.parent.mkdir(parents=True, exist_ok=True)
    client.path.write_text(json.dumps({"payload": _prices(), "etag": None}), encoding="utf-8")
    uniques = UniqueCatalog(DEFAULT_URL, cache)
    uniques.items = {"u": UniqueItem("u", "Lioneye's Glare", "Bow", "Bow", 2, 4, "https://example.com/u.png")}
    uniques._save()


def test_offline_keeps_cached_catalogs_and_prices_without_network(tmp_path, monkeypatch):
    _seed_cache(tmp_path)

    def no_network(*_args, **_kwargs):
        raise AssertionError("o modo sem rede não pode abrir conexão")

    monkeypatch.setattr("urllib.request.urlopen", no_network)
    feeds = engine_feeds.Feeds("off", tmp_path)
    assert feeds.offline
    assert feeds.price_feed is None and feeds.community is None and feeds.exchange is None
    assert set(feeds.uniques.items) == {"u"}  # o leitor de únicos continua montado com o cache
    assert feeds.extras is not None
    # As cotações em cache são as da liga em uso (W7): o motor aponta o leitor do cache para ela.
    assert feeds.price_cache.cached() is None  # sem liga, nenhum snapshot serve
    feeds.price_cache.set_league("Runes of Aldur")
    assert feeds.price_cache.cached()["quotes"]["a"]["value_divine"] == 0.07
    feeds.price_cache.set_league("Forbidden Rites")
    assert feeds.price_cache.cached() is None  # o cache de outra liga não é reaproveitado
    assert feeds.leagues.cached() is None  # lista de ligas: só a que estiver em cache


def test_online_feeds_are_unchanged(tmp_path):
    feeds = engine_feeds.Feeds(DEFAULT_URL, tmp_path)
    assert not feeds.offline and feeds.price_feed is feeds.price_cache and feeds.price_feed.league is None


# ---- L1: tecla do inventário ----

def test_allowed_keys_never_include_esc_enter_or_modifiers():
    vks = set(wc.INVENTORY_KEYS.values())
    assert not vks & {0x1B, 0x0D, 0x20, 0x09, 0x10, 0x11, 0x12, 0x5B, 0x5C}
    assert wc.inventory_vk("i") == 0x49 and wc.inventory_vk("F2") == 0x71
    for bad in ("Esc", "Escape", "Enter", "Return", "", "II", None, 7):
        assert wc.inventory_vk(bad) is None


class _Api:
    def __init__(self, pressed=()):
        self.pressed, self.sent = set(pressed), []

    def GetAsyncKeyState(self, key):  # noqa: N802 - nome da API do Windows
        return -0x8000 if key in self.pressed else 0

    def MapVirtualKeyW(self, vk, _kind):  # noqa: N802
        return vk + 0x100

    def SendInput(self, count, events, _size):  # noqa: N802
        items = [events[i] for i in range(count)] if count > 1 else [events._obj]
        self.sent += [(e.data.keyboard.vk, e.data.keyboard.flags) for e in items]
        return count


def _desktop(api):
    desktop = object.__new__(wc.WindowsInventory)
    desktop.api, desktop.vk, desktop.scan = api, None, 0
    desktop.focused_window = lambda pid: 99
    return desktop


def test_no_key_is_sent_before_the_player_confirms():
    api = _Api()
    desktop = _desktop(api)
    assert desktop.toggle(1, 99) is False and api.sent == []


def test_confirmed_key_is_the_one_sent():
    api = _Api()
    desktop = _desktop(api)
    assert desktop.set_key("k")
    assert desktop.toggle(1, 99) is True
    assert api.sent == [(0x4B, 0), (0x4B, wc._KEYUP)] and desktop.scan == 0x4B + 0x100
    assert desktop.set_key("Enter") is False and desktop.toggle(1, 99) is False  # nunca Enter


def test_key_not_sent_with_modifier_or_key_held():
    for held in (0x11, 0x4B):
        api = _Api(pressed={held})
        desktop = _desktop(api)
        desktop.set_key("K")
        assert desktop.toggle(1, 99) is False and api.sent == []


# ---- state.health ----

def test_health_reports_log_game_and_key(tmp_path):
    path = tmp_path / "Client.txt"
    tail = ClientTail(path)
    asked = []
    health = Health(tail, offline=True, alive=lambda pid: asked.append(pid) or False, clock=lambda: 0.0)
    data = health.payload()
    assert data["log"]["status"] == "missing" and not data["log"]["ok"]
    assert data["game"] == {"pid": None, "running": False}
    assert data["inventory_key"] == {"key": None, "confirmed": False} and data["offline"]
    path.write_text("2026/11/23 05:08:09 1 2c [DEBUG Client 777] [SCENE] Set Source [x]\n", encoding="utf-8")
    tail.poll()
    health.inventory_key = "I"
    data = health.payload()
    assert data["log"]["ok"] and data["game"]["pid"] == 777 and data["inventory_key"]["confirmed"]
    health.payload()
    assert asked == [None, 777]  # consulta ao sistema só quando o PID muda (ou a cada 5 s)


class _Store:
    def __init__(self):
        self.values = {}

    def set_setting(self, key, value):
        self.values[key] = value


@pytest.mark.parametrize(("key", "confirmed", "saved"), [("i", True, "I"), ("i", False, None), (None, True, None)])
def test_inventory_key_command_requires_confirmation(key, confirmed, saved):
    eng = object.__new__(engine_module.Engine)
    eng.store, eng.health = _Store(), Health.__new__(Health)
    applied, emitted = [], []
    eng._desktop = type("D", (), {"set_key": lambda self, name: applied.append(name)})()
    eng.emit, eng.log, eng.publish = emitted.append, lambda *a, **k: None, lambda **k: None
    eng.set_inventory_key(key, confirmed)
    assert eng.store.values == {"inventory_key": saved} and applied == [saved]


def test_inventory_key_command_rejects_esc():
    eng = object.__new__(engine_module.Engine)
    eng.store, eng.health = _Store(), Health.__new__(Health)
    emitted = []
    eng.emit = emitted.append
    eng.set_inventory_key("Esc", True)
    assert eng.store.values == {} and emitted[0]["type"] == "error"
