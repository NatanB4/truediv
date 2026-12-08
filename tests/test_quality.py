"""Profit confidence (F1): per-map badge, unrecognized cells, labels, and manually chosen baseline."""

from datetime import datetime, timedelta, timezone

import cv2
import numpy as np
import pytest

from truediv.confidence import combine, confidence
from truediv.contracts import DetectedItem, SnapshotResult
from truediv.engine_quality import QualityMixin
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.payloads import Payloads
from truediv.quality_store import QualityStore
from truediv.runs import RunTracker, Stack
from truediv.store import RunStore
from truediv.unknown_cells import RecentUnknowns, new_in_map, unknown_cells
from truediv.vision import _grid_edges
from tests.test_costs import FakeCatalog

T0 = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
HIDEOUT = "HideoutRemidusMonastery_"
FRAG = "ancient-crisis-fragment"


def item(total, unit=1.0, low=None, high=None, mid=None):
    return {"total": total, "unit": unit, "low": low, "high": high, "mid": mid}


# Badge
def test_firm_map_has_full_share():
    result = confidence([item(2.0), item(1.0, low=0.95, high=1.05, mid=1.0)])
    assert result["level"] == "firm" and result["firm_share"] == 1.0 and result["reasons"] == []


def test_unpriced_and_wide_range_make_it_approximate():
    result = confidence([item(3.0), item(1.0, low=0.5, high=1.5, mid=1.0), item(0.0, unit=0.0)])
    assert result["level"] == "approx"
    assert result["firm_share"] == pytest.approx(0.75)
    assert {r["code"]: r["count"] for r in result["reasons"]} == {"unpriced": 1, "wide_range": 1}


@pytest.mark.parametrize("flags, level", [
    ({"missing": 1}, "unknown"), ({"pending": 2}, "unknown"), ({"stale": 1}, "approx"), ({"dismissed": 1}, "approx"),
])
def test_base_and_cells_change_the_level(flags, level):
    assert confidence([item(1.0)], **flags)["level"] == level


def test_session_combines_values_and_worst_level():
    firm = confidence([item(3.0)])
    unknown = confidence([item(1.0, unit=0.0)], pending=1)
    total = combine([firm, unknown])
    assert total["level"] == "unknown" and total["maps"] == {"firm": 1, "approx": 0, "unknown": 1}
    assert total["firm_share"] == pytest.approx(0.75)


def test_seal_uses_what_was_recorded_with_each_stack_and_no_quote_is_not_zero():
    """W7: the loot line carries the reason already determined from saved provenance (truediv/quotes.py)."""
    from truediv.quotes import describe, stamped

    at = "2026-11-27T12:00:00+00:00"
    firm = describe(stamped(10, 0.1, "ninja", at, 400.0, low=0.095, high=0.105))
    wide = describe(stamped(1, 1.0, "ninja", at, 400.0, low=0.5, high=1.5))
    free = describe(stamped(4, 0.0, "ninja", at, 400.0))  # quoted at 0: firm price, not missing
    missing = describe(stamped(3, None, "none", None, 400.0))  # unpriced: excluded from the sum, counted in the badge
    result = confidence([firm, wide, free, missing])
    assert result["level"] == "approx" and result["loot_divine"] == pytest.approx(2.0)
    assert {r["code"]: r["count"] for r in result["reasons"]} == {"unpriced": 1, "wide_range": 1}
    assert confidence([firm, free])["level"] == "firm"
    old = confidence([firm, describe(Stack(2, 0.0))])  # old stack with 0
    assert old["level"] == "approx" and old["reasons"] == [{"code": "unpriced", "count": 1}]


def test_unconfirmed_league_makes_the_profit_an_estimate():
    result = confidence([item(2.0)], league_unconfirmed=True)
    assert result["level"] == "approx" and result["reasons"] == [{"code": "league_unconfirmed", "count": 1}]
    assert combine([result, confidence([item(1.0)])])["reasons"] == [{"code": "league_unconfirmed", "count": 1}]


# Unrecognized cells
def _frame(color_cells: dict[tuple[int, int], int]) -> np.ndarray:
    frame = np.full((262, 630, 3), 30, np.uint8)
    ys, xs = _grid_edges(0, frame.shape[0], 5), _grid_edges(0, frame.shape[1], 12)
    for (row, col), seed in color_cells.items():
        rng = np.random.default_rng(seed)
        tile = rng.integers(0, 255, (20, 20, 3), dtype=np.uint8)
        y0, y1 = ys[row:row + 2]
        x0, x1 = xs[col:col + 2]
        frame[y0:y1, x0:x1] = cv2.resize(tile, (x1 - x0, y1 - y0))
    return frame


def _result(cells: list[tuple[int, int]]) -> SnapshotResult:
    return SnapshotResult(items=[DetectedItem(r, c, None, None, 1, 0.3, 0, 0, 0) for r, c in cells])


def test_unknown_cell_already_in_base_is_not_new_even_if_moved():
    base = unknown_cells(_frame({(0, 0): 1}), _result([(0, 0)]))
    after = unknown_cells(_frame({(2, 5): 1, (1, 1): 2}), _result([(2, 5), (1, 1)]))
    assert [(c.row, c.col) for c in new_in_map(after, base)] == [(1, 1)]


def test_empty_looking_cell_is_never_listed():
    assert unknown_cells(_frame({}), _result([(0, 0)])) == []


def test_unknown_cells_skips_cells_already_recognized_by_extra_reader(tmp_path):
    cells = unknown_cells(_frame({(0, 0): 1, (1, 3): 9}), _result([(0, 0), (1, 3)]), skip=frozenset({(0, 0)}))
    assert [(c.row, c.col) for c in cells] == [(1, 3)]

    engine = FakeEngine(tmp_path)
    engine.read({}, _frame({}), [])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    at = T0 + timedelta(minutes=5)
    inv = {"waystone:Waystone (Tier 14)": Stack(1, 0.02)}
    read_id = engine._record_read(_frame({(0, 0): 1}), _result([(0, 0)]), inv, "volta", at, skip=frozenset({(0, 0)}))
    engine.tracker.snapshot(inv, at, ref=read_id)
    engine._after_read(read_id)
    run = engine.tracker.runs[-1]
    assert engine.send("run_check", **_key(run))["cells"] == []
    assert engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]["level"] != "unknown"


# Engine: label, discard, and chosen baseline
class FakeEngine(QualityMixin):
    def __init__(self, tmp_path):
        self.store = RunStore(tmp_path / "truediv.db")
        self.quality = QualityStore(self.store.db)
        self.recent_unknowns = RecentUnknowns()
        self.crops = tmp_path / "cells"
        self.catalog = FakeCatalog()
        self.payloads = Payloads(self.catalog)
        self.tracker = RunTracker()
        self.session_id = 1
        self.label_upload_on = False
        self.emitted = []
        self.community = type("C", (), {"pricing": type("P", (), {"reprice": staticmethod(lambda inv: inv)})()})()
        self.stats = type("S", (), {"invalidate": staticmethod(lambda: None)})()

    def log(self, message, *, show=True):
        pass

    def emit(self, message):
        self.emitted.append(message)

    def publish(self, *, force=False):
        pass

    def read(self, inventory, frame=None, cells=(), at=T0):
        frame = frame if frame is not None else _frame({})
        read_id = self._record_read(frame, _result(list(cells)), inventory, "passiva", at)
        self.tracker.snapshot(inventory, at, ref=read_id)
        self._after_read(read_id)
        for run in self.tracker.runs:
            self.store.save(run, self.session_id)
        return read_id

    def go(self, area, seed, at):
        self.tracker.feed(AreaGenerated(at, area, seed))
        self.tracker.feed(AreaLoaded(at, area, seed))

    def send(self, cmd, **message):
        self._quality_command(cmd, message)
        return self.emitted[-1] if self.emitted else None


def _key(run):
    return {"started_at": run.started_at.isoformat(), "seed": run.seed}


def test_stack_pending_requires_an_explicit_quantity_in_review(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=5)
    engine.go(HIDEOUT, 1, at)
    item = DetectedItem(1, 3, None, "Exalted Orb", None, 0.95, None, None, None)
    result = SnapshotResult(items=[item], unrecognized_cells=1)
    ref = engine._record_read(_frame({(1, 3): 9}), result, {}, "volta", at)
    engine.tracker.snapshot({}, at, ref=ref)
    engine._after_read(ref)

    run = engine.tracker.runs[-1]
    cell, = engine.send("run_check", **_key(run))["cells"]
    assert cell["status"] == "pending" and cell["quantity"] is None and run.loot == {}
    assert engine.send("cell_label", id=cell["id"], item_id="exalted", quantity=None)["type"] == "error"
    assert engine.send("cell_label", id=cell["id"], item_id="exalted", quantity=4)["type"] == "notice"
    assert run.loot["exalted"].quantity == 4


def test_labeling_an_unknown_cell_adds_it_to_the_map_and_undo_takes_it_back(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.read({"exalted": Stack(10, 0.002)}, _frame({(0, 0): 1}), [(0, 0)])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({"exalted": Stack(10, 0.002)}, _frame({(0, 0): 1, (1, 3): 9}), [(0, 0), (1, 3)],
                at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    check = engine.send("run_check", **_key(run))
    assert [c["status"] for c in check["cells"]] == ["pending"], "só a célula nova do mapa fica à vista"
    assert engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]["level"] == "unknown"
    cell = check["cells"][0]["id"]
    notice = engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
    assert run.loot == {FRAG: Stack(2, 0.8)}
    assert notice["undo"] == {"cmd": "cell_restore", "id": cell}
    assert engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]["level"] == "firm"
    engine.send("cell_restore", id=cell)
    assert run.loot == {}


def test_dismissed_cell_leaves_the_map_approximate(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.read({}, _frame({}), [])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    cell = engine.send("run_check", **_key(run))["cells"][0]["id"]
    engine.send("cell_dismiss", id=cell, confirm=True)
    result = engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]
    assert result["level"] == "approx" and result["reasons"] == [{"code": "dismissed", "count": 1}]


def test_choosing_a_base_for_a_map_without_base_recomputes_its_loot(tmp_path):
    engine = FakeEngine(tmp_path)
    earlier = engine.quality.add_read(T0 - timedelta(hours=1), "passiva", engine.session_id, {"exalted": Stack(10, 0.002)})
    engine.go("MapIceCave", 7, T0)  # the tracker had no baseline on entry; a read from the same session is saved
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({"exalted": Stack(16, 0.002)}, at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    assert run.missing_segments == 1 and run.loot == {}
    check = engine.send("run_check", **_key(run))
    entry = check["entries"][0]
    assert entry["kind"] == "none" and [c["read_id"] for c in entry["candidates"]] == [earlier]
    notice = engine.send("run_base_set", **_key(run), entry=1, read_id=earlier)
    assert run.loot == {"exalted": Stack(6, 0.002)} and run.missing_segments == 0
    assert engine._with_quality(engine.payloads.run(run, 0, True))["confidence"]["manual_base"] is True
    engine.send(notice["undo"]["cmd"], **{k: v for k, v in notice["undo"].items() if k != "cmd"})
    assert run.loot == {} and run.missing_segments == 1


def test_base_of_a_closed_map_is_changed_in_the_database(tmp_path):
    engine = FakeEngine(tmp_path)
    earlier = engine.quality.add_read(T0 - timedelta(hours=1), "passiva", engine.session_id, {"exalted": Stack(10, 0.002)})
    engine.read({"exalted": Stack(14, 0.002)}, at=T0 - timedelta(minutes=1))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({"exalted": Stack(16, 0.002)}, at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    key = _key(run)
    engine.tracker = RunTracker()  # the run left the tracker (another session)
    engine.send("run_base_set", **key, entry=1, read_id=earlier)
    loot, missing, stale = engine.quality.run_state((key["started_at"], key["seed"]))
    assert loot == {"exalted": Stack(6, 0.002)} and missing == 0


def test_base_choice_and_label_on_a_closed_map_keep_the_recorded_quotes(tmp_path):
    """W7: correcting a closed map preserves existing provenance and includes new provenance."""
    import json

    from truediv.quotes import stamped

    at = "2026-11-27T12:00:00+00:00"
    exalted = lambda quantity, unit=0.002: stamped(quantity, unit, "ninja", at, 400.0)  # noqa: E731
    engine = FakeEngine(tmp_path)
    engine.community.pricing.reprice = lambda inv: {
        key: stamped(stack.quantity, stack.value_divine_unit, "ninja", at, 400.0) for key, stack in inv.items()}
    earlier = engine.quality.add_read(T0 - timedelta(hours=1), "passiva", engine.session_id, {"exalted": exalted(10)})
    engine.read({"exalted": exalted(14)}, at=T0 - timedelta(minutes=1))
    engine.go("MapIceCave", 7, T0)
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({"exalted": exalted(16, 0.003)}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
    run = engine.tracker.runs[-1]
    key = _key(run)
    assert run.loot == {"exalted": exalted(2, 0.003)}
    cell = engine.send("run_check", **key)["cells"][0]["id"]
    engine.tracker = RunTracker()  # the map left the tracker (another session): corrections go straight to the database

    engine.send("run_base_set", **key, entry=1, read_id=earlier)  # the read return remains the one at 0.003
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
    loot, _missing, _stale = engine.quality.run_state((key["started_at"], key["seed"]))
    assert loot == {"exalted": exalted(6, 0.003), FRAG: stamped(2, 0.8, "ninja", at, 400.0)}
    saved = engine.store.db.execute("SELECT loot_json, quotes_json FROM runs").fetchone()
    assert json.loads(saved[0]) == {"exalted": [6, 0.003], FRAG: [2, 0.8]}  # the old format stays unchanged
    assert {k: (v[0]["q"], v[0]["u"], v[0]["s"]) for k, v in json.loads(saved[1]).items()} == {
        "exalted": (6, 0.003, "ninja"), FRAG: (2, 0.8, "ninja")}
    record = engine.store.history()[0]
    rows = {row["id"]: row for row in engine.payloads.record(record)["loot"]}
    assert rows["exalted"]["quotes"][0]["quoted_at"] == at and rows[FRAG]["recorded"] is True


def test_invalid_label_is_a_clear_error(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.send("cell_label", id=999, item_id=FRAG, quantity=1)
    assert engine.emitted[-1] == {
        "type": "error",
        "code": "engine.quality.cell_missing", "params": {},
        "message": "Essa célula não está mais à vista."
    }


# Optional upload of the labeled crop
class _Uploader:
    def __init__(self):
        self.sent = []

    def submit(self, sample):
        self.sent.append(sample)


def _labeled_map(engine):
    engine.read({}, _frame({}), [])
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
    engine.read({}, _frame({(1, 3): 9}), [(1, 3)], at=T0 + timedelta(minutes=5))
    return engine.send("run_check", **_key(engine.tracker.runs[-1]))["cells"][0]["id"]


@pytest.mark.parametrize("consent, sent", [(False, 0), (True, 1)])
def test_labeled_crop_is_sent_only_with_consent(tmp_path, monkeypatch, consent, sent):
    from truediv import label_bridge
    engine = FakeEngine(tmp_path)
    engine.label_uploader, engine.label_upload_on = _Uploader(), consent
    engine.catalog.snapshot = lambda: type("S", (), {"fetched_at": "2026-11-26T00:00:00Z"})()
    monkeypatch.setattr(label_bridge, "sample", lambda *args: ("sample", args[1], args[2]))
    cell = _labeled_map(engine)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=1)
    assert len(engine.label_uploader.sent) == sent


def test_consent_switch_is_saved(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.send("label_upload_set", on=True)
    assert engine.store.setting("label_upload") == "on" and engine.label_upload_on is True
    engine.send("label_upload_set", on=False)
    assert engine.store.setting("label_upload") is None and engine.label_upload_on is False


def test_resolution_comes_from_the_grid_height():
    from truediv import label_bridge
    from truediv.layout import grid_rect_for
    if label_bridge.label_format is None:
        pytest.skip("cliente de envio não instalado nesta versão")
    assert label_bridge.resolution_for(grid_rect_for(1920, 1080).height) == "1920x1080"
    assert label_bridge.resolution_for(grid_rect_for(2560, 1440).height) == "2560x1440"


def test_label_goes_through_the_real_uploader_with_a_fake_transport(tmp_path):
    """Real client (queue, thread, contract validation) and fake transport: nothing leaves the machine."""
    import time
    from truediv import label_bridge, label_upload
    from truediv.layout import grid_rect_for
    rect = grid_rect_for(1920, 1080)
    frame = np.full((rect.height, rect.width, 3), 30, np.uint8)
    h, w = rect.height // 5, rect.width // 12
    frame[h:2 * h, 3 * w:4 * w] = np.random.default_rng(5).integers(0, 255, (h, w, 3), dtype=np.uint8)
    posts = []
    engine = FakeEngine(tmp_path)
    engine.label_upload_on = True
    engine.label_uploader = label_upload.LabelUploader(
        "https://example.invalid", "00000000-0000-4000-8000-000000000000",
        enabled=lambda: engine.label_upload_on, post=lambda url, body: posts.append((url, body)) or (201, {}),
        sleep=lambda seconds: False)
    try:
        engine.read({}, np.full_like(frame, 30), [])
        engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
        engine.go(HIDEOUT, 1, T0 + timedelta(minutes=5))
        engine.read({}, frame, [(1, 3)], at=T0 + timedelta(minutes=5))
        cell = engine.send("run_check", **_key(engine.tracker.runs[-1]))["cells"][0]["id"]
        engine.send("cell_label", id=cell, item_id=FRAG, quantity=2)
        deadline = time.monotonic() + 5
        while not posts and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        engine.label_uploader.close()
    assert len(posts) == 1
    url, body = posts[0]
    assert url == "https://example.invalid/labels"
    assert body["item_id"] == FRAG and body["quantity"] == 2 and body["source"] == label_bridge.SOURCE
    assert body["resolution"] == "1920x1080" and body["catalog_version"] == "2026-11-24"
    assert len(body["pixels_b64"]) == 16384


def test_without_consent_the_real_uploader_sends_nothing(tmp_path):
    from truediv import label_upload
    posts = []
    engine = FakeEngine(tmp_path)
    engine.label_uploader = label_upload.LabelUploader(
        "https://example.invalid", "00000000-0000-4000-8000-000000000000",
        enabled=lambda: engine.label_upload_on, post=lambda url, body: posts.append(body) or (201, {}))
    cell = _labeled_map(engine)
    engine.send("cell_label", id=cell, item_id=FRAG, quantity=1)
    engine.label_uploader.close()
    assert posts == []
