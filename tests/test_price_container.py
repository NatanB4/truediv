import json
from pathlib import Path

from test_price_feed import request
from truediv.price_server import application

ROOT = Path(__file__).resolve().parents[1]


def test_price_image_declares_non_root_user():
    instructions = [line.split() for line in (ROOT / "Dockerfile").read_text().splitlines() if line.strip()]
    users = [words[1] for words in instructions if words[0] == "USER"]
    assert users and users[-1].split(":")[0] not in {"0", "root"}


def test_railway_healthcheck_uses_public_health_route(tmp_path):
    config = json.loads((ROOT / "railway.json").read_text())
    path = config.get("deploy", {}).get("healthcheckPath")
    assert path == "/health"
    app = application(tmp_path, collector_alive=lambda: True)
    assert request(app, path)[0] == "200 OK"
    assert request(app, "/status.json")[0] == "200 OK"
