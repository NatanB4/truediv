"""Moldes do catálogo do repositório montados uma vez por processo: abrir e preparar os ícones era quase todo o tempo dos
testes que abrem o motor de verdade. O leitor continua o de verdade, e o que ele guarda (células e dígitos lidos) é só
dele; só os moldes, que ninguém altera, são os mesmos. Catálogo de outra pasta é montado sempre dos ícones dela."""

from contextlib import contextmanager
import copy
from pathlib import Path

import numpy as np
import pytest

from truediv.vision import InventoryReader

ROOT = Path(__file__).resolve().parents[1] / "data" / "cache"
_BUILT: dict[tuple, dict] = {}


def _own(value):
    """Cópia para outro leitor: os vetores são os mesmos (só leitura); o que pode mudar é de cada um."""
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
