from datetime import timedelta

import pytest

from tests.test_quality import FRAG, HIDEOUT, T0, FakeEngine, _key
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.costs import CostLine, RunCost
from truediv.quotes import Stack, combined, stamped


def test_history_warning_details_use_saved_quotes_and_named_rows(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.payloads.describe = {
        UNIDENTIFIED_UNIQUE_KEY: ("Unconfirmed unique", "Uniques", None),
        "chaos": ("Chaos Orb", "Currency", None),
    }.get
    engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=5)
    engine.go(HIDEOUT, 1, at)
    engine.read({
        "exalted": stamped(3, 1, "ninja", low=0.5, high=1.5),
        FRAG: combined(stamped(3, 0.5, "ninja"), stamped(2, None, "none")),
        UNIDENTIFIED_UNIQUE_KEY: stamped(2, None, "none"),
        "chaos": stamped(1, None, "none"),
    }, at=at)
    run = engine.tracker.runs[-1]
    run.cost = RunCost("custom", [
        CostLine("Trial key", 2, 0, "trial-key", unpriced=True),
        CostLine("Free entry", 1, 0),
    ])
    engine.store.save(run, engine.session_id)
    stored = engine.store.history()[0]

    payload = engine._with_quality(engine.payloads.record(stored))
    reasons = {reason["code"]: reason for reason in payload["confidence"]["reasons"]}
    wide, = reasons["wide_range"]["items"]
    assert reasons["wide_range"]["count"] == 1
    assert wide == {"id": "exalted", "name": "Exalted Orb", "quantity": 3, "low": 0.5, "high": 1.5}
    fragment, = (row for row in reasons["unpriced"]["items"] if row["id"] == FRAG)
    assert fragment == {"id": FRAG, "name": engine.catalog.get(FRAG).name, "quantity": 2}
    assert reasons["unnamed_unique"]["count"] == 2
    assert reasons["unnamed_unique"]["items"] == [{"id": UNIDENTIFIED_UNIQUE_KEY, "name": "Unconfirmed unique", "quantity": 2}]
    assert reasons["cost_unpriced"]["items"] == [{"id": "trial-key", "name": "Trial key", "quantity": 2}]
    assert {row["id"] for row in reasons["mostly_unpriced"]["items"]} == {"chaos", UNIDENTIFIED_UNIQUE_KEY}
    assert engine.store.history()[0] == stored


def test_legacy_warning_stays_count_only_when_a_name_is_unavailable(tmp_path):
    engine = FakeEngine(tmp_path)
    engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=5)
    engine.go(HIDEOUT, 1, at)
    engine.read({"item-missing-from-catalog": Stack(2, 0)}, at=at)

    payload = engine._with_quality(engine.payloads.record(engine.store.history()[0]))
    reasons = [reason for reason in payload["confidence"]["reasons"] if "unpriced" in reason["code"]]
    assert reasons == [
        {"code": "mostly_unpriced", "count": 1},
        {"code": "unpriced", "count": 1},
    ]


@pytest.mark.parametrize("named", [False, True])
def test_cost_warning_stays_count_only_when_a_catalog_name_is_missing(tmp_path, named):
    engine = FakeEngine(tmp_path)
    engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    at = T0 + timedelta(minutes=5)
    engine.go(HIDEOUT, 1, at)
    engine.read({}, at=at)
    run = engine.tracker.runs[-1]
    missing = "item-missing-from-catalog"
    lines = [CostLine(missing, 1, 0, missing, unpriced=True)]
    if named:
        lines.append(CostLine("Trial key", 2, 0, "trial-key", unpriced=True))
    run.cost = RunCost("custom", lines)
    engine.store.save(run, engine.session_id)

    payload = engine._with_quality(engine.payloads.record(engine.store.history()[0]))
    warning, = (reason for reason in payload["confidence"]["reasons"] if reason["code"] == "cost_unpriced")
    assert warning == {"code": "cost_unpriced", "count": len(lines)}


def test_run_check_names_only_cells_with_known_identity(tmp_path):
    engine = FakeEngine(tmp_path)
    read = engine.read({})
    engine.go("MapIceCave", 7, T0 + timedelta(minutes=1))
    key = _key(engine.tracker.runs[-1])
    engine.quality.add_unknowns(
        read, (key["started_at"], key["seed"]), 1, [(0, 0, 0, ""), (0, 1, 0, "")],
        suggestions=[("exalted", "Exalted Orb"), (None, None)],
    )
    check = engine.send("run_check", **key)
    assert check["warning_items"] == {"unknown_cells": [{"id": "exalted", "name": "Exalted Orb"}]}

    engine.send("cell_dismiss", id=check["cells"][0]["id"], confirm=True)
    assert engine.send("run_check", **key)["warning_items"] == {"dismissed": [{"id": "exalted", "name": "Exalted Orb"}]}
