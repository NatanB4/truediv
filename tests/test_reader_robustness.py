"""Reader resilience: missing digit templates (B2), unexpected cell error, and corrupted models (R4, R8, and F2 of
the 28/11 reviews). The files are really corrupt (truncated or empty bytes), with no test double."""
import io
import json
import shutil
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from test_engine_capture import _Desktop, map_and_back
from test_vision import FakeCatalog, _draw_shipped_stack, _make_fake_icons, _render_inventory

from truediv.contracts import GridRect, PriceSnapshot, SnapshotResult
from truediv.engine import Engine
from truediv.engine_capture import signature
from truediv.digits import DEFAULT_EXEMPLARS
from truediv.dimmed import is_dimmed
from truediv.covered_read import compose
from truediv.engine_reading import ALL_CELLS, CELL_READ_FAILED, GRID_READ_FAILED, UNIQUE_READ_FAILED, ReadingMixin
from truediv.loot_diff import inventory_from
from truediv.read_quality import Quality
from truediv.unique_catalog import UniqueCatalog
from truediv.unique_head import HEAD_FILE, UniqueHead
from truediv.unknown_cells import unknown_cells
from truediv.vision import InventoryReader, VisionConfig

RECT = GridRect(left=0, top=0, width=630, height=262)


def _box(row: int, col: int) -> tuple[slice, slice]:
    xs = [round(i * RECT.width / RECT.cols) for i in range(RECT.cols + 1)]
    ys = [round(i * RECT.height / RECT.rows) for i in range(RECT.rows + 1)]
    return slice(ys[row], ys[row + 1]), slice(xs[col], xs[col + 1])


def _dim(img: np.ndarray) -> np.ndarray:
    """Search filter dimming (same adjustment as tests/test_dimmed.py)."""
    return np.clip(img.astype(np.float32) * [0.17, 0.22, 0.25] + [20.0, 2.5, 3.0], 0, 255).astype(np.uint8)


def _inventory(tmp_path: Path, stack: str = "12"):
    items, icons, _ = _make_fake_icons(tmp_path / "icons")
    img = _render_inventory(RECT, {(0, 0): (icons["divine"], None), (1, 2): (icons["chaos"], None),
                                   (3, 7): (icons["vaal"], None), (4, 11): (icons["exalted"], None)},
                            img_wh=(RECT.width, RECT.height))
    _draw_shipped_stack(img[_box(1, 2)], stack)  # glyphs from the templates themselves: readable with or without kNN
    _draw_shipped_stack(img[_box(4, 11)], "3")
    img[_box(3, 7)] = _dim(img[_box(3, 7)])  # one dimmed item: goes through dimmed_stack
    assert is_dimmed(img[_box(3, 7)])
    return FakeCatalog(items), img


@pytest.mark.parametrize("digits", ["disabled", "empty", "missing-zero"])
def test_incomplete_digit_templates_leave_quantities_pending(tmp_path, digits):
    catalog, img = _inventory(tmp_path, "20")
    folder = None if digits == "disabled" else tmp_path / "digits"
    if folder is not None:
        folder.mkdir()
    if digits == "missing-zero":
        shipped = Path(VisionConfig().digits_dir)
        for digit in "123456789":
            shutil.copyfile(shipped / f"{digit}.png", folder / f"{digit}.png")
    reader = InventoryReader(catalog, VisionConfig(digits_dir=folder))
    result = reader.read(img, RECT)
    expected = {(0, 0): "divine", (1, 2): "chaos", (3, 7): "vaal", (4, 11): "exalted"}
    assert {(i.row, i.col): (i.pending_item_id, i.quantity) for i in result.items} == {
        slot: (item_id, None) for slot, item_id in expected.items()
    }
    assert result.total_divine == result.total_exalted == 0 and inventory_from(result) == {}
    assert {(c.row, c.col): (c.pending_item_id, c.name, c.quantity) for c in unknown_cells(img, result)} == {
        slot: (item_id, catalog.get(item_id).name, None) for slot, item_id in expected.items()
    }
    for slot in expected:
        assert reader.read_quantity(img[_box(*slot)]) is None  # includes the dimmed cell
    assert not reader.cell_errors


def test_complete_digit_templates_keep_unit_and_twenty_stacks(tmp_path):
    catalog, img = _inventory(tmp_path, "20")
    reader = InventoryReader(catalog)
    result = reader.read_positions(img, RECT, [(0, 0), (1, 2)])
    assert [(item.item_id, item.quantity) for item in result.items] == [("divine", 1), ("chaos", 20)]
    assert result.total_divine == pytest.approx(1.4)
    assert unknown_cells(img, result) == []
    assert [reader.read_quantity(img[_box(*slot)]) for slot in [(0, 0), (1, 2)]] == [1, 20]


def test_unexpected_error_in_one_cell_leaves_only_that_cell_unread(tmp_path, monkeypatch):
    catalog, img = _inventory(tmp_path)
    reader = InventoryReader(catalog, VisionConfig())
    original = reader._read_occupied_cell
    broken = img[_box(1, 2)]

    def read(cell, multicell):
        if cell.shape == broken.shape and np.array_equal(cell, broken):
            raise IndexError("célula com defeito")
        return original(cell, multicell)

    monkeypatch.setattr(reader, "_read_occupied_cell", read)
    result = reader.read(img, RECT)
    found = {(i.row, i.col): i.item_id for i in result.items}
    assert found == {(0, 0): "divine", (1, 2): None, (3, 7): "vaal", (4, 11): "exalted"}
    assert result.unrecognized_cells == 1
    error = reader.cell_errors.popleft()
    assert error.startswith("Célula (1, 2) não lida: IndexError.") and "Traceback" in error
    # by position: failure is not cached across captures (the next one retries)
    monkeypatch.setattr(reader, "_read_occupied_cell", original)
    again = reader.read_positions(img, RECT, [(1, 2)])
    assert [(i.item_id, i.quantity) for i in again.items] == [("chaos", 12)]


def _corrupt(path: Path, kind: str) -> None:
    if kind == "truncated":
        data = path.read_bytes()
        path.write_bytes(data[: len(data) // 2])
    else:
        path.write_bytes(b"")


@pytest.mark.parametrize("kind", ["truncated", "empty"])
def test_corrupted_digit_exemplars_turn_off_only_the_knn(tmp_path, kind):
    if not DEFAULT_EXEMPLARS.is_file():
        pytest.skip("data/digits/exemplars.npz ausente")
    copy = tmp_path / "exemplars.npz"
    copy.write_bytes(DEFAULT_EXEMPLARS.read_bytes())
    _corrupt(copy, kind)
    catalog, img = _inventory(tmp_path)
    reader = InventoryReader(catalog, VisionConfig(digit_exemplars=copy))  # previously: BadZipFile/EOFError on startup
    assert reader._digit_knn is None
    found = {(i.row, i.col): (i.item_id, i.quantity) for i in reader.read(img, RECT).items}
    assert found[(1, 2)] == ("chaos", 12)


class Host(ReadingMixin):
    """Minimum Engine functionality used by the reading code."""

    def __init__(self, catalog, reader=None, unique_reader=None):
        self.catalog, self.reader, self.unique_reader = catalog, reader, unique_reader
        self.extra_arts = self.gems = None
        self.payloads = SimpleNamespace()
        self.logs: list[tuple[str, bool]] = []

    def log(self, message: str, *, show: bool = True) -> None:
        self.logs.append((message, show))


def _models(tmp_path: Path, broken: str) -> Path:
    """Model folder with one corrupt file: the .npz head (truncated, empty, or zeroed at full size as after an interrupted
    copy), or the ONNX file (truncated)."""
    models = tmp_path / "models"
    models.mkdir()
    buffer = io.BytesIO()
    UniqueHead(np.zeros((1280, 4), np.float32), np.zeros(4, np.float32), np.zeros((4, 4), np.float32),
               np.zeros(4, np.float32), np.zeros((1, 4), np.float32), [["X"]], np.array(["unique"]),
               np.array([[1, 1]]), ["x.png"]).save(buffer)
    head = buffer.getvalue()
    onnx = (Path(__file__).resolve().parents[1] / "seed/data/models/mobilenetv2-features.onnx").read_bytes()[:200_000]
    (models / HEAD_FILE).write_bytes({"head_truncated": head[: len(head) // 2], "head_empty": b"",
                                      "head_zeros": bytes(len(head))}.get(broken, head))
    (models / "mobilenetv2-features.onnx").write_bytes(onnx)
    return models


@pytest.mark.parametrize("broken, error", [("head_truncated", "BadZipFile"), ("head_empty", "EOFError"),
                                           ("head_zeros", "ValueError"), ("onnx", "InvalidProtobuf")])
def test_corrupted_unique_model_turns_off_only_the_unique_reader(tmp_path, broken, error):
    # previously, only FileNotFoundError, OSError, and ValueError were caught, silently; others crashed the engine
    # on startup in a loop (F2)
    host = Host(FakeCatalog([]))
    uniques = UniqueCatalog("https://example.com", tmp_path)
    assert host._unique_reader(uniques, _models(tmp_path, broken), None, tmp_path) is None
    assert host.unique_reader_error == error
    logged, shown = host.logs[-1]
    assert logged.startswith(f"Reconhecimento de únicos desligado: {error}.") and "Traceback" in logged and not shown
    host._warn_reader_off()  # when the engine loop starts: warn the player
    message, shown = host.logs[-1]
    assert shown and error not in message and "Tábuas, Pedras-guia" in message and "moedas do catálogo continuam" in message
    assert "Reabra o TrueDiv" in message


@pytest.mark.parametrize("broken_model", [True, False])
def test_corrupted_model_at_startup_does_not_confirm_a_currency_only_return(tmp_path, monkeypatch, broken_model):
    cache = tmp_path / "cache"
    coins, icons, unknown = _make_fake_icons(cache / "icons")
    league = "Synthetic League"
    (cache / "catalog.json").write_text(json.dumps({
        "snapshot": asdict(PriceSnapshot(league, datetime.now(UTC).isoformat(), 100.0, "fake")),
        "items": [dict(asdict(item), icon_path=f"icons/{item.id}.png") for item in coins],
    }), encoding="utf-8")
    models = tmp_path / "models" if broken_model else None
    if models is not None:
        models.mkdir()
        (models / HEAD_FILE).write_bytes(b"")
        (models / "mobilenetv2-features.onnx").touch()
    log = tmp_path / "Client.txt"
    log.touch()
    emitted = []
    engine = Engine(log, cache, tmp_path / "captures", tmp_path / "test.db", emitted.append,
                    uniques=UniqueCatalog("https://example.com", cache), models=models, offline=True,
                    env_league=league)
    engine.desktop = _Desktop()
    try:
        assert engine.unique_reader_error == ("EOFError" if broken_model else None)
        assert engine.catalog_problem is None
        before = _render_inventory(RECT, {}, img_wh=(RECT.width, RECT.height))
        after = _render_inventory(RECT, {(0, 0): (icons["divine"], None), (1, 2): (unknown, None)},
                                  img_wh=(RECT.width, RECT.height))
        engine._passive_read(before, signature(before), 100.0)
        map_and_back(engine, monkeypatch, 1, after)

        capture = [msg["capture"] for msg in emitted if msg["type"] == "state"][-1]
        assert (capture["items"], capture["uncertain"]) == (1, 1)
        if broken_model:
            assert (capture["phase"], capture["reason"], capture["return_pending"]) == ("pending", "unique_reader_off", True)
            assert engine.tracker.runs[-1].loot == {}
            assert not any(msg["type"] == "loot_revelation" for msg in emitted)
        else:
            assert (capture["phase"], capture["return_pending"], capture["gained"]) == ("done", False, 1)
        assert engine.store.db.execute("SELECT loot_divine FROM runs").fetchall() == [(0.0 if broken_model else 1.0,)]
    finally:
        engine.store.close()


class _BrokenUniques:
    last_recognized_cells = frozenset()

    def __init__(self, error: Exception) -> None:
        self.error = error

    def scan(self, frame, read_positions, quantity):
        raise type(self.error)(*self.error.args)  # a new error on each read, as in the engine


@pytest.mark.parametrize("error", [KeyError("margem"), ValueError("pilha")])
def test_unique_reader_failure_falls_back_to_coins_and_leaves_the_read_partial(tmp_path, error):
    catalog, img = _inventory(tmp_path)
    host = Host(catalog, InventoryReader(catalog, VisionConfig()), _BrokenUniques(error))
    result, extras, _ = host._read_grid(img)
    assert {i.item_id for i in result.items} == {"divine", "chaos", "vaal", "exalted"} and extras == {}
    quality = host._assess(img, result)
    # without uniques, a currency-only read cannot become a complete baseline (R7)
    assert quality.quality is Quality.PARTIAL and UNIQUE_READ_FAILED in quality.reason
    # even reading under the mouse cannot complete it with pieces from the previous read
    assert quality.unreadable == ALL_CELLS and compose([], [], frozenset({(0, 0)}), quality.unreadable) is None
    # log type and stack for ValueError too (it could be a code bug, like B2), once per stack
    stacks = [text for text, _ in host.logs if "Traceback" in text]
    assert len(stacks) == 1 and stacks[0].startswith(f"Leitura de únicos falhou: {type(error).__name__}.")
    host._read_grid(img)
    assert len([text for text, _ in host.logs if "Traceback" in text]) == 1
    assert host.logs[-1][0].endswith("(mesma pilha de antes)")


def test_grid_and_cell_errors_never_escape_the_read(tmp_path, monkeypatch):
    catalog, img = _inventory(tmp_path)
    reader = InventoryReader(catalog, VisionConfig())
    host = Host(catalog, reader)
    monkeypatch.setattr(reader, "_read_occupied_cell", lambda cell, multicell: 1 / 0)
    result, _, _ = host._read_grid(img)
    assert result.unrecognized_cells == 4
    quality = host._assess(img, result)
    assert quality.quality is Quality.PARTIAL and CELL_READ_FAILED in quality.reason
    assert any("ZeroDivisionError" in text and "Traceback" in text for text, _ in host.logs)
    def broken_grid(frame, rect):
        raise cv2.error("grade")

    monkeypatch.setattr(reader, "read", broken_grid)
    result, _, _ = host._read_grid(img)
    assert result == SnapshotResult()
    assert GRID_READ_FAILED in host._assess(img, result).reason
    # error-free read goes back to being judged only by assess
    monkeypatch.undo()
    result, _, _ = host._read_grid(img)
    assert host._assess(img, result).quality is Quality.COMPLETE
