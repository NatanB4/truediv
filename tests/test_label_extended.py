"""L17: a conferência rotula também o que só o leitor integrado conhece (únicos e monetários extras)."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from truediv.contracts import WAYSTONE_LEVEL_PENDING, DetectedItem, SnapshotResult
from truediv.money_reader import Art, MoneyHit, MoneyReader
from truediv.footprint import Piece
from truediv.payloads import Payloads
from truediv.runs import Stack
from truediv.segmenter import Footprint
from truediv.unique_money import MoneyCells
from tests.test_quality import HIDEOUT, T0, FakeEngine, _frame, _key


class FakeUniques:
    """UniqueCatalog mínimo: itens por id e o caminho do ícone (que não existe no teste)."""

    def __init__(self, names):
        self.items = {f"id-{i}": SimpleNamespace(name=name) for i, name in enumerate(names)}

    def icon_path(self, item):
        return Path("nao-existe") / f"{item.name}.png"


class Reader(MoneyCells):
    """O mixin dos monetários do UniqueReader, sem modelo: só o que a conferência usa."""

    def __init__(self, arts, unique_names, unique_prices, money_prices):
        self.catalog = FakeUniques(unique_names)
        self.money = SimpleNamespace(arts=arts)
        self.prices = SimpleNamespace(by_name=unique_prices)
        self.money_prices = SimpleNamespace(value=lambda art: money_prices.get(art.name, 0.0),
                                            quote=lambda art: money_prices.get(art.name))
        self._money_arts = {}


ARTS = [
    Art("Chaos Orb", True, "Currency", Path("chaos.png"), "chaos"),  # do catálogo de moedas: fica de fora
    Art("Breach Precursor Tablet", True, "Tablet", Path("t.png")),
    Art("Waystone (Tier 15)", True, "Waystone", Path("w.png")),
    Art("Gold Ring", False, "Ring", Path("r.png")),  # não monetário: nunca é rótulo
]


def _reader():
    return Reader(ARTS, ["Headhunter", "Astramentis", "Headhunter"], {"Headhunter": 42.0},
                  {"Breach Precursor Tablet": 0.12})


def test_reader_lists_uniques_and_extra_money_but_not_base_currency():
    rows = {key: (name, category, value, stack) for key, name, category, _icon, value, stack in _reader().label_items()}
    assert rows == {  # sem cotação: None ("sem cotação" na tela), não 0
        "unique:Headhunter": ("Headhunter", "Uniques", 42.0, False),
        "unique:Astramentis": ("Astramentis", "Uniques", None, False),
        "tablet:Breach Precursor Tablet": ("Breach Precursor Tablet", "Tablets", 0.12, False),
        "waystone:Waystone (Tier 15)": ("Waystone (Tier 15)", "Waystones", None, False),
    }


def test_label_item_resolves_known_keys_and_describe_works_without_a_read():
    reader = _reader()
    assert reader.label_item("unique:Headhunter") == ("Headhunter", 42.0, False)
    assert reader.label_item("unique:Mageblood") is None  # fora do catálogo de únicos
    assert reader.label_item("chaos") is None  # moeda do app: rotula pelo catálogo de moedas
    assert reader.label_item("money:Gold Ring") is None
    # Depois de reabrir o app (nada lido ainda), o histórico com o rótulo ainda mostra nome e categoria.
    fresh = _reader()
    assert fresh.describe("tablet:Breach Precursor Tablet") == ("Breach Precursor Tablet", "Tablets", None)
    assert fresh.describe("chaos") is None


def test_label_catalog_merges_extras_once():
    payloads = Payloads(SimpleNamespace(items=lambda: [], get=lambda key: None))
    assert payloads.catalog_items() == [] and payloads.catalog_items(label=True) == []
    payloads.label_items = _reader().label_items
    rows = payloads.catalog_items(label=True)
    assert [row["name"] for row in rows] == ["Astramentis", "Breach Precursor Tablet", "Headhunter", "Waystone (Tier 15)"]
    assert payloads.catalog_items() == []  # o catálogo das estratégias continua só o de moedas
    assert {row["name"]: row["stackable"] for row in rows}["Headhunter"] is False


def _map_with_unknown(engine):
    engine.read({}, _frame({}), [])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    return run, engine.send("run_check", **_key(run))["cells"][0]["id"]


def test_cell_label_accepts_a_unique_from_the_integrated_reader_and_undo_works(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.unique_reader = _reader()
    engine.payloads.describe = engine.unique_reader.describe
    run, cell = _map_with_unknown(engine)
    notice = engine.send("cell_label", id=cell, item_id="unique:Headhunter", quantity=1)
    assert notice["message"] == "Headhunter ×1 entrou no loot deste mapa."
    assert run.loot == {"unique:Headhunter": Stack(1, 42.0)}
    label = engine.send("run_check", **_key(run))["cells"][0]["label"]
    assert label["name"] == "Headhunter" and label["total"] == 42.0
    engine.send("cell_restore", id=cell)
    assert run.loot == {}


def test_non_stackable_label_is_always_one(tmp_path):
    """A pilha 3 do recorte não pode virar 3 × Headhunter: único, tábua e waystone não empilham."""
    engine = FakeEngine(tmp_path)
    engine.unique_reader = _reader()
    run, cell = _map_with_unknown(engine)
    engine.send("cell_label", id=cell, item_id="unique:Headhunter", quantity=3)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.quality.item_not_stackable", "params": {"name": "Headhunter"},
        "message": "Headhunter não empilha: a quantidade é 1."
    }
    assert run.loot == {}
    engine.send("cell_label", id=cell, item_id="tablet:Breach Precursor Tablet", quantity=2)
    assert engine.emitted[-1]["type"] == "error" and run.loot == {}


def test_cell_label_rejects_keys_outside_both_catalogs(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.unique_reader = _reader()
    run, cell = _map_with_unknown(engine)
    engine.send("cell_label", id=cell, item_id="unique:Mageblood", quantity=1)
    assert engine.emitted[-1]["type"] == "error" and run.loot == {}
    engine.unique_reader = None  # sem leitor integrado (modelos ausentes): só o catálogo de moedas
    engine.send("cell_label", id=cell, item_id="unique:Headhunter", quantity=1)
    assert engine.emitted[-1]["type"] == "error" and run.loot == {}


@pytest.mark.parametrize("quote", [None, 0.05])
def test_waystone_level_is_confirmed_with_its_own_quote(tmp_path, quote):
    engine = FakeEngine(tmp_path)
    name = "Waystone (Tier 3)"
    key = f"waystone:{name}"
    arts = [*ARTS, Art(name, True, "Waystone", tmp_path / "w.png")]
    engine.unique_reader = reader = Reader(arts, ["Headhunter"], {}, {name: quote} if quote is not None else {})
    engine.payloads.describe = reader.describe
    reader.money.is_money_hit = lambda hit: MoneyReader.is_money_hit(reader.money, hit)
    piece = Piece(Footprint(3, 1, 1, 1), (), -1.0)
    hit = MoneyHit(Art(WAYSTONE_LEVEL_PENDING, True, "Waystone", tmp_path / "w.png"), 0.98, 0.2)
    inventory = reader._inventory([(piece, False, hit)])
    assert inventory == {}  # sem pilha, sem preço e fora do total
    assert reader.last_pending_items == (DetectedItem(1, 3, None, WAYSTONE_LEVEL_PENDING, 1, 0.98, None, None, None),)

    engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=5)
    engine.go(HIDEOUT, 1, at)
    result = SnapshotResult(items=list(reader.last_pending_items))
    ref = engine._record_read(_frame({(1, 3): 9}), result, inventory, "volta", at)
    engine.tracker.snapshot(inventory, at, ref=ref)
    engine._after_read(ref)
    run = engine.tracker.runs[-1]
    check = lambda: engine.send("run_check", **_key(run))["cells"][0]  # noqa: E731
    pending = check()
    cell = pending["id"]
    assert (pending["name"], pending["unit"], pending["waystone"], pending["status"]) == (
        WAYSTONE_LEVEL_PENDING, None, True, "pending")
    assert engine.send("cell_dismiss", id=cell, confirm=1)["type"] == "error"
    assert engine.send("cell_label", id=cell, item_id="unique:Headhunter", quantity=1)["type"] == "error"
    assert engine.send("cell_label", id=cell, item_id=key, quantity=2)["type"] == "error"
    assert run.loot == {} and check()["status"] == "pending"

    request_id = "7a2a8451-8fc2-4698-914b-15760bfc96e0"
    reply = engine.send("cell_label", id=cell, item_id=key, quantity=1, cell_request_id=request_id)
    assert reply["cell_request_id"] == request_id and reply["type"] == "notice"
    assert engine.quality.cell(cell)["label_unit"] == quote
    assert check()["label"]["unit"] == quote and run.loot[key].value == (quote or 0.0)
    assert engine.send("cell_label", id=cell, item_id=key, quantity=1)["type"] == "error"
    assert run.loot[key].quantity == 1
    engine.send("cell_restore", id=cell)
    assert run.loot == {} and check()["status"] == "pending"
    assert engine.send("cell_dismiss", id=cell, confirm=True)["type"] == "notice"
    assert check()["status"] == "dismissed"
    engine.send("cell_restore", id=cell)
    assert check()["status"] == "pending"

@pytest.mark.parametrize("quantity", [0, 100_001, True, float("inf"), float("nan"), 1.5])
def test_label_rejects_invalid_quantities_with_the_exposed_range(tmp_path, quantity):
    engine = FakeEngine(tmp_path)
    run, cell = _map_with_unknown(engine)
    request_id = "7a2a8451-8fc2-4698-914b-15760bfc96e0"
    reply = engine.send("cell_label", id=cell, item_id="exalted", quantity=quantity, cell_request_id=request_id)
    assert reply == {
        "type": "error",
        "code": "engine.quality.quantity_invalid", "params": {"maximum": 100000},
        "message": "A quantidade precisa ser um número inteiro entre 1 e 100000.",
        "cell_request_id": request_id,
    }
    check = engine.send("run_check", **_key(run))
    assert check["max_label_quantity"] == 100_000
    assert check["cells"][0]["status"] == "pending"
    assert run.loot == {}


def test_label_catalog_excludes_unnamed_arts_and_catalog_items_without_identity(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.unique_reader = Reader([Art("", True, "Currency", Path("blank.png"))], [" ", ""], {}, {})
    engine.payloads.label_items = engine.unique_reader.label_items
    engine.catalog._items[""] = replace(engine.catalog.get("exalted"), id="")
    engine.catalog._items["blank"] = replace(engine.catalog.get("exalted"), id="blank", name="")

    assert engine.unique_reader.label_items() == []
    assert {row["id"] for row in engine.payloads.catalog_items(label=True)} == {"exalted", "ancient-crisis-fragment"}

    run, cell = _map_with_unknown(engine)
    for key in ("", "money:", "unique:", "blank"):
        reply = engine.send("cell_label", id=cell, item_id=key, quantity=2)
        assert reply["type"] == "error"
    assert run.loot == {}
