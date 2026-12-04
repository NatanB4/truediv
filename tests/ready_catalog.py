"""Build templates from the repository catalog once per process. Opening and preparing icons took nearly all the
time in tests that start the real engine. The reader is still the real one and keeps its own cached cells and digits.
Only the templates, which nobody modifies, are shared. A catalog in another folder is always built from its own icons."""

from contextlib import contextmanager
import copy
from pathlib import Path

import numpy as np
import pytest

from truediv.vision import InventoryReader

ROOT = Path(__file__).resolve().parents[1] / "data" / "cache"
_BUILT: dict[tuple, dict] = {}


def _own(value):
    """Copy for another reader. The vectors are shared and read-only, while mutable state belongs to each reader."""
    if isinstance(value, np.ndarray):
        value.setflags(write=False)
        return value
    value = copy.copy(value)
    for name, part in getattr(value, "__dict__", {}).items():
        setattr(value, name, part if isinstance(part, np.ndarray) else copy.copy(part))
    return value


@contextmanager
def ready_catalog():
    real = InventoryReader._load_catalog_templates

    def load(reader):
        items = tuple(reader.catalog.items())
        if not all(ROOT in Path(item.icon_path).parents for item in items):
            return real(reader)
        key = (reader.config, items)
        if key not in _BUILT:
            real(reader)
            _BUILT[key] = {name: value for name, value in vars(reader).items() if name not in ("catalog", "config")}
        vars(reader).update({name: _own(value) for name, value in _BUILT[key].items()})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(InventoryReader, "_load_catalog_templates", load)
        yield
