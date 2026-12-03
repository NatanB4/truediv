"""Cada módulo deve importar sem depender de imports anteriores do TrueDiv."""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CHECK_IMPORTS = """
from importlib import import_module
from pathlib import Path
import sys
from traceback import format_exception_only

failures = []
for path in sorted(Path("truediv").glob("*.py")):
    module = "truediv" if path.stem == "__init__" else f"truediv.{path.stem}"
    for name in tuple(sys.modules):
        if name.startswith("truediv"):
            del sys.modules[name]
    try:
        import_module(module)
    except (Exception, SystemExit) as error:
        last_line = format_exception_only(error)[-1].rstrip().splitlines()[-1]
        failures.append(f"{module}: {last_line}")

if failures:
    print("\\n".join(failures), file=sys.stderr)
    sys.exit(1)
"""


def test_modules_import_in_fresh_process():
    result = subprocess.run(
        [sys.executable, "-B", "-c", CHECK_IMPORTS],
        cwd=ROOT,
        capture_output=True,
        text=True,
        # Sem .pyc, a compilação sob carga pode demorar. O teste verifica se os imports funcionam.
        timeout=90,
    )

    assert result.returncode == 0, result.stderr
