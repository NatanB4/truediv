import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from test_price_feed import request
from truediv.price_server import application

ROOT = Path(__file__).resolve().parents[1]


def test_price_image_starts_with_the_base_images_default_user():
    instructions = [line.split() for line in (ROOT / "Dockerfile").read_text().splitlines() if line.strip()]
    users = [words[1] for words in instructions if words[0] == "USER"]
    assert users == []


def test_railway_healthcheck_uses_public_health_route(tmp_path):
    config = json.loads((ROOT / "railway.json").read_text())
    path = config.get("deploy", {}).get("healthcheckPath")
    assert path == "/health"
    app = application(tmp_path, collector_alive=lambda: True)
    assert request(app, path)[0] == "200 OK"
    assert request(app, "/status.json")[0] == "200 OK"


@pytest.fixture
def run_entrypoint(tmp_path):
    sh = shutil.which("sh")
    if sh is None:
        pytest.skip("sh is required to exercise the container entrypoint")
    (tmp_path / "volume").mkdir()
    (tmp_path / "volume" / "blocked").write_text("regular file", encoding="utf-8")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for command, script in {
        "id": 'printf "%s\\n" "$TEST_UID"',
        "mkdir": 'printf "mkdir %s\\n" "$*" >> commands\n[ "$TEST_UID" = 0 ] || [ -d "$3" ]',
        "chown": 'printf "chown %s\\n" "$*" >> commands',
        "setpriv": 'printf "setpriv %s\\n" "$*" >> commands',
    }.items():
        path = stubs / command
        path.write_text("#!/bin/sh\n" + script + "\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)

    # Let sh build PATH from its own working directory and use that same PATH for the entrypoint.
    stub_path = 'PATH="$PWD/bin:$PATH"; export PATH\n'
    probe = stub_path + '''
for name in id mkdir chown setpriv; do
    [ "$(command -v "$name")" = "$PWD/bin/$name" ] || exit 1
done
[ "$(TEST_UID=truediv-stub id -u)" = truediv-stub ]
'''
    result = subprocess.run([sh, "-c", probe], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    if result.returncode:
        pytest.skip(f"{sh} cannot resolve and execute the entrypoint command stubs from a shell-local PATH")

    def run(directory, uid):
        env = {
            **os.environ,
            "RAILWAY_VOLUME_MOUNT_PATH": "volume", "TRUEDIV_DATA_DIR": directory,
            "TEST_UID": str(uid),
        }
        script = (ROOT / "truediv" / "price_container.sh").as_posix()
        result = subprocess.run([sh, "-c", stub_path + '. "$0"', script, "sh", "-c", "printf 'started\\n'"],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=10)
        log = tmp_path / "commands"
        return result, log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    return run


@pytest.mark.parametrize(("directory", "scoped_path"), [
    ("", "/volume"),
    ("volume/subdirectory", "/volume/subdirectory"),
    ("volume/subdirectory/..", "/volume"),
    ("volume/../outside", None),
    ("volume-other", None),
])
def test_root_entrypoint_only_changes_volume_ownership_before_dropping_privileges(run_entrypoint, directory, scoped_path):
    result, commands = run_entrypoint(directory, uid=0)
    assert result.returncode == 0, result.stderr
    if scoped_path:
        mkdir, chown, setpriv = commands
        assert mkdir.startswith("mkdir -p -- ") and mkdir.endswith(scoped_path)
        assert chown == f"chown -hR -- truediv:truediv {mkdir.removeprefix('mkdir -p -- ')}"
    else:
        setpriv, = commands
    assert setpriv.startswith("setpriv --reuid=truediv --regid=truediv --init-groups --no-new-privs -- sh -c ")


def test_non_root_entrypoint_fails_before_starting_server_if_directory_is_unwritable(run_entrypoint):
    result, commands = run_entrypoint("volume/blocked/prices", uid=10001)
    assert result.returncode != 0
    assert result.stdout == ""
    assert result.stderr.count("\n") == 1 and "Price data directory is not writable" in result.stderr
    assert "RAILWAY_RUN_UID" not in result.stderr
    assert all(line.startswith("mkdir ") for line in commands)


def test_non_root_entrypoint_starts_server_in_writable_volume(run_entrypoint):
    result, commands = run_entrypoint("volume", uid=10001)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "started\n"
    assert all(line.startswith("mkdir ") for line in commands)
