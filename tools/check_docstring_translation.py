"""Compare the Python ASTs of changed truediv modules with HEAD."""

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCSTRING_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def without_docstrings(source: bytes, filename: str) -> str:
    tree = ast.parse(source, filename=filename, type_comments=True)
    owners = [node for node in ast.walk(tree) if isinstance(node, DOCSTRING_OWNERS)]
    for owner in owners:
        if ast.get_docstring(owner, clean=False) is not None:
            del owner.body[0]
    return ast.dump(tree)


def main() -> int:
    changed = git("diff", "--name-only", "--no-renames", "-z", "HEAD", "--", "truediv/")
    paths = [path for path in changed.decode("utf-8").split("\0") if path.endswith(".py")]
    differences = 0
    for path in paths:
        before = git("show", f"HEAD:{path}")
        after = (ROOT / path).read_bytes()
        if without_docstrings(before, path) != without_docstrings(after, path):
            print(f"AST differs: {path}")
            differences += 1
    print(f"{len(paths)} Python files checked, {differences} AST differences")
    return int(differences != 0)


if __name__ == "__main__":
    raise SystemExit(main())
