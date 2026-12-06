"""The bundled area rules must validate before the log watcher can use them."""

import json
from pathlib import Path

import pytest

from truediv import area_classification


@pytest.mark.parametrize("kind, prefixes", [
    ("hideout", ["Hideout", ""]), ("map", [" "]), ("subarea", []), ("hideout", "Hideout"),
    ("map", None), ("hideout", None), ("subarea", None),
])
def test_loading_rules_rejects_missing_or_invalid_prefixes(monkeypatch, kind, prefixes):
    path = Path(area_classification.__file__).with_name("area_rules.json")
    rules = json.loads(path.read_text(encoding="utf-8"))
    if prefixes is None:
        del rules["prefixes"][kind]
    else:
        rules["prefixes"][kind] = prefixes
    monkeypatch.setattr(Path, "read_text", lambda _, **kwargs: json.dumps(rules))
    with pytest.raises(ValueError, match=kind):
        area_classification._load_rules()
