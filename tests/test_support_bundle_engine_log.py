"""Relatório de problema (F9): leva o fim do `engine.log` (stderr do motor no app instalado), mascarado, e o estado
dos modelos e da semente, sem nenhum dado sensível a mais."""

from datetime import UTC, datetime
import json

from truediv import support_bundle

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _logs(tmp_path):
    log = tmp_path / "data" / "truediv.log"
    log.parent.mkdir()
    log.write_text("motor ok\n", encoding="utf-8")
    return log, tmp_path / "data" / "capture_log.jsonl"


def test_bundle_includes_the_masked_engine_log_and_its_rotation(tmp_path):
    log, capture = _logs(tmp_path)
    engine_log = tmp_path / "logs" / "engine.log"
    engine_log.parent.mkdir()
    engine_log.with_name("engine.log.1").write_text("2026-11-27 saiu com código 1\n", encoding="utf-8")
    engine_log.write_text(
        'Traceback (most recent call last):\n  File "Z:\\Users\\sample-user\\AppData\\Local\\Programs\\TrueDiv\\x.py"\n'
        "onnxruntime.InvalidProtobuf token=abc123\n2026-11-28 saiu com código 1\n", encoding="utf-8")
    files = support_bundle.build({"app": "0.1.0"}, log, capture, [], NOW, engine_log=engine_log)
    text = files["engine.log"].decode("utf-8")
    assert "InvalidProtobuf" in text and "2026-11-27 saiu com código 1" in text  # o .1 vem antes
    assert text.index("2026-11-27") < text.index("Traceback")
    assert "sample-user" not in text and "abc123" not in text and "Z:\\Users\\<user>" in text
    rows = {row["name"]: row for row in support_bundle.preview(files)}
    assert "engine.log" in rows and "quedas" in rows["engine.log"]["description"]


def test_bundle_without_engine_log_has_no_entry(tmp_path):
    log, capture = _logs(tmp_path)
    assert "engine.log" not in support_bundle.build({}, log, capture, [], NOW, engine_log=tmp_path / "logs" / "engine.log")
    assert "engine.log" not in support_bundle.build({}, log, capture, [], NOW)  # desenvolvimento: sem o arquivo


def test_models_info_has_names_sizes_and_whether_the_unique_reader_is_on(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "unique_head.npz").write_bytes(b"x" * 10)
    (models / "mobilenetv2-features.onnx").write_bytes(b"y" * 3)
    info = support_bundle.models_info(models, unique_reader_on=False)
    assert info == {"unique_reader": False, "files": [{"name": "mobilenetv2-features.onnx", "bytes": 3},
                                                      {"name": "unique_head.npz", "bytes": 10}]}
    assert support_bundle.models_info(tmp_path / "sem-modelos", True) == {"unique_reader": True, "files": []}


def test_seed_info_counts_without_paths_or_hashes(tmp_path):
    state = tmp_path / ".seed-state.json"
    state.write_text(json.dumps({"version": 1, "files": {
        "cache/catalog.json": {"size": 1, "mtime_ns": 1, "sha256": "a" * 64, "owner": "engine", "verified": True},
        "cache/icons/a.png": {"size": 1, "mtime_ns": 1, "sha256": "b" * 64, "owner": "seed", "verified": False},
        "models/head.npz": {"size": 1, "mtime_ns": 1, "sha256": "c" * 64, "owner": "seed", "verified": True}}}),
        encoding="utf-8")
    info = support_bundle.seed_info(state)
    assert {k: info[k] for k in ("files", "unverified", "engine_owned")} == {"files": 3, "unverified": 1, "engine_owned": 1}
    assert "sha256" not in json.dumps(info) and "cache/" not in json.dumps(info)
    assert support_bundle.seed_info(tmp_path / "nao-existe.json") is None
    state.write_text("{lixo", encoding="utf-8")
    assert support_bundle.seed_info(state) is None
