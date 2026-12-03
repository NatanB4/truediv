import json
from pathlib import Path
import runpy

import pytest


@pytest.mark.parametrize(("manifest", "version"), [
    (None, "unknown"),
    ("{", "unknown"),
    ("[]", "unknown"),
    (json.dumps({"version": "2.3.4\r\nInvalid: value"}), "unknown"),
    (json.dumps({"version": "2.3.4-rc.1+build.7"}), "2.3.4-rc.1+build.7"),
])
def test_user_agent_reads_the_manifest_beside_the_bundled_code(tmp_path, manifest, version):
    module = tmp_path / "truediv" / "app_version.py"
    module.parent.mkdir()
    source = Path(__file__).resolve().parents[1] / "truediv" / module.name
    module.write_bytes(source.read_bytes())
    if manifest is not None:
        package = tmp_path / "overlay" / "package.json"
        package.parent.mkdir()
        package.write_text(manifest, encoding="utf-8")

    assert runpy.run_path(str(module))["USER_AGENT"].split()[0] == f"TrueDiv/{version}"
