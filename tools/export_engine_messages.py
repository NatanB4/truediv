"""Exporta o catálogo do motor para o i18n do overlay."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
output = ROOT / "overlay/src/i18n/engine-codes.json"

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from truediv.atomic_file import write_atomic  # noqa: E402
from truediv.messages import MESSAGES, parameters  # noqa: E402


def render() -> str:
    rows = []
    for code in sorted(MESSAGES):
        params = json.dumps(parameters(code), ensure_ascii=False)
        portuguese = json.dumps(MESSAGES[code], ensure_ascii=False)
        rows.append(f'  "{code}": {{\n    "params": {params},\n    "pt-BR": {portuguese}\n  }}')
    return "{\n" + ",\n".join(rows) + "\n}\n"


def main() -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(output, render().encode("utf-8"))


if __name__ == "__main__":
    main()
