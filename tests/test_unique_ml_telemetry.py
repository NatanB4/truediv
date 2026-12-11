from types import SimpleNamespace
import sys

import pytest

from truediv import unique_ml


@pytest.mark.parametrize("supported", [True, False])
def test_onnx_telemetry_disabled_once_before_any_session(tmp_path, monkeypatch, supported):
    calls = []
    runtime = SimpleNamespace(
        SessionOptions=lambda: SimpleNamespace(add_session_config_entry=lambda *_: None),
        InferenceSession=lambda *_args, **_kwargs: calls.append("session"),
    )
    if supported:
        runtime.disable_telemetry_events = lambda: calls.append("disable")
    monkeypatch.setitem(sys.modules, "onnxruntime", runtime)
    monkeypatch.setattr(unique_ml, "_telemetry_configured", False, raising=False)

    for _ in range(2):
        unique_ml.Embedder(tmp_path / "model.onnx")

    assert calls == (["disable"] if supported else []) + ["session", "session"]
