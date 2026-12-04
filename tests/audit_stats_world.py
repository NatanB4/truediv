import pytest

from history_world import World, freeze
from truediv.engine import Engine


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Real engine with a fixed clock, temporary database and cache, and no network or screen reader."""
    freeze(monkeypatch)
    log = tmp_path / "Client.txt"
    log.touch()
    emitted = []
    engine = Engine(log, tmp_path / "cache", tmp_path / "live", tmp_path / "runs.db", emitted.append, offline=True)
    engine.emitted = emitted
    try:
        yield World(engine)
    finally:
        engine.store.close()
