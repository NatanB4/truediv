"""Synthetic environment shared by the day 11 controller and its engine process."""

from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import shutil
import sys
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

import cv2
import numpy as np

from truediv import engine, feed_http, price_client, price_cycle, wire
from truediv.local_catalog import LocalCatalog

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "data" / "cache"
CONTRACT = ROOT / "tests" / "fixtures" / "price_contract"
OLD, NEW = "Forbidden Rites", "Conquerors of Wraeclast"
CASES = ("divine", "exalted", "chaos", "lesser-jewellers-orb", "greater-jewellers-orb")
QUANTITIES = dict(zip(CASES, (1, 12, 1, 1, 1), strict=True))
FRAMES = {1: 0, 2: 1, 3: 0, 4: 1, 5: 2, 6: 3, 7: 4, 8: 4}
DAY = re.compile(r"2026-11-24T12:00:00\+00:00")
HIDEOUT = "HideoutRemidusMonastery_"
PIT = "MapPit"
UNKNOWN = "RehearsalConquerorVault"


def below_normal():
    if os.name == "nt":
        from ctypes import WinDLL, WinError
        from ctypes.wintypes import BOOL, DWORD, HANDLE

        kernel = WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = HANDLE
        kernel.SetPriorityClass.argtypes = [HANDLE, DWORD]
        kernel.SetPriorityClass.restype = BOOL
        if not kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000):
            raise WinError()
    elif os.getpriority(os.PRIO_PROCESS, 0) < 10:
        os.setpriority(os.PRIO_PROCESS, 0, 10)


class PriceServer(ThreadingHTTPServer):
    def __init__(self):
        self.stage = "old"
        self.requests = []
        self.at = datetime.now(UTC).isoformat()
        self.responses = {
            file.stem: json.loads(DAY.sub(self.at, file.read_text(encoding="utf-8")))
            for file in CONTRACT.glob("*.json")
        }
        complete = self.responses["ok"]["body"]
        for item, unit in zip(CASES[-2:], (0.04, 0.4), strict=True):
            item_id = f"exchange:{item}"
            key = json.dumps([item_id, None, False])
            complete["quotes"][key] = {
                "item_id": item_id, "variant": None, "corrupted": False, "value_divine": unit,
                "fetched_at": self.at, "low_divine": unit * 0.95, "high_divine": unit * 1.05,
                "range_source": "ggg_exchange",
            }
        complete["categories"]["Currency"]["quotes"] += 2
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server_port}"

    def response(self, path, league):
        stage = self.stage
        if stage == "unavailable":
            return 503, None, stage
        if path == "/leagues.json":
            listed = {
                "old": [(OLD, self.at)],
                "not_found": [(OLD, self.at)],
                "waiting_for_data": [(NEW, None)],
                "partial": [(NEW, self.at)],
                "ok": [(NEW, self.at)],
            }[stage]
            rows = [{"id": name, "name": name, "fetched_at": at} for name, at in listed]
            return 200, {"schema_version": 1, "leagues": rows}, stage
        if path == "/catalog.json":
            items = {row["item_id"]: {"id": row["item_id"]} for row in self.responses["ok"]["body"]["quotes"].values()}
            return 200, {"schema_version": 1, "items": items}, "catalog"
        if path != "/prices.json":
            return 404, None, "absent"
        if league == OLD and stage in {"old", "not_found"}:
            value = dict(self.responses["ok"]["body"], league=OLD)
            value["quotes"] = {
                key: dict(row, value_divine=row["value_divine"] * 2, low_divine=row["low_divine"] * 2,
                          high_divine=row["high_divine"] * 2)
                for key, row in value["quotes"].items()
            }
            return 200, value, "old"
        if league != NEW or stage == "old":
            stage = "not_found"
        response = self.responses[stage]
        return response["http_status"], response["body"], stage


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler dispatches to this name.
        parsed = urlsplit(self.path)
        league = parse_qs(parsed.query).get("league", [None])[0]
        status, body, version = self.server.response(parsed.path, league)
        etag = f'"{version}"'
        if status == 200 and self.headers.get("If-None-Match") == etag:
            status, body = 304, None
        self.server.requests.append({"path": parsed.path, "league": league, "status": status, "reply": version})
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(raw)


@contextmanager
def price_server():
    with PriceServer() as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def prepare_art(cache):
    catalog_file = ART / "catalog.json"
    if not catalog_file.is_file() or not (ROOT / "data" / "digits" / "1.png").is_file() or not (
        ROOT / "data" / "digits" / "2.png"
    ).is_file():
        return False
    catalog = json.loads(catalog_file.read_bytes())
    copied = set()
    for row in catalog["items"]:
        relative = Path(row["icon_path"])
        if relative.parent != Path("icons") or not re.fullmatch(r"[a-f0-9]{64}\.png", relative.name):
            raise ValueError(f"Unexpected official art path for {row['id']}")
        icon = ART / relative
        if not icon.is_file():
            continue
        target = cache / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(icon, target)
        copied.add(row["id"])
    if not set(CASES) <= copied:
        return False
    (cache / "catalog.json").write_bytes(catalog_file.read_bytes())
    return True


def grid(icons, multiplier):
    """Compose the same visible cells as the synthetic recognition grids, using shipped glyphs."""
    height, width = 262, 630
    rng = np.random.default_rng(11)
    frame = np.clip(22 + rng.normal(0, 1.5, (height, width, 1)), 0, 255).repeat(3, axis=2).astype(np.uint8)
    for row in range(multiplier):
        top, bottom = round(row * height / 5), round((row + 1) * height / 5)
        for col, (item, quantity) in enumerate(QUANTITIES.items()):
            left, right = round(col * width / 12), round((col + 1) * width / 12)
            size = bottom - top, right - left
            back = np.array((50, 22, 17), np.float64) + rng.normal(0, 1.5, (*size, 1))
            icon = cv2.resize(icons[item], size[::-1], interpolation=cv2.INTER_AREA)
            alpha = icon[:, :, 3:] / 255
            cell = (icon[:, :, :3] * alpha + back * (1 - alpha)).astype(np.uint8)
            if quantity > 1:
                stamp_count(cell, str(quantity))
            frame[top:bottom, left:right] = cell
    for col in range(1, 12):
        frame[:, round(col * width / 12)] = 48
    for row in range(1, 5):
        frame[round(row * height / 5)] = 48
    return frame


def stamp_count(cell, count):
    digits = np.zeros_like(cell)
    x, bottom = 5, 16
    for digit in count:
        path = ROOT / "data" / "digits" / f"{digit}.png"
        glyph = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)
        height, width = glyph.shape
        digits[bottom - height:bottom, x:x + width] = np.where(glyph > 0, 255, 0)[:, :, None]
        x += width + 2
    cell[cv2.dilate(digits, np.ones((3, 3), np.uint8)) > 0] = 0
    np.maximum(cell, digits, out=cell)


class Desktop:
    key_ready = False

    def __init__(self, tail, cache):
        self.tail = tail
        items = LocalCatalog(cache).items() if (cache / "catalog.json").exists() else ()
        icons = {item.id: cv2.imdecode(np.fromfile(item.icon_path, np.uint8), cv2.IMREAD_UNCHANGED)
                 for item in items if item.id in CASES}
        self.frames = [grid(icons, n) for n in range(5)] if icons else []

    def focused_window(self, _pid):
        return 1

    def grab_grid(self, _window):
        seed = self.tail.watcher.area[1]
        return self.frames[FRAMES.get(seed, 0)] if self.frames else np.full((262, 630, 3), 65, np.uint8)

    def toggle(self, *_args):
        raise AssertionError("The synthetic desktop must never send input")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


def worker(folder, base):
    below_normal()
    cache = folder / "cache"
    opener = build_opener(ProxyHandler({}), NoRedirect())
    health = engine.Health

    def loopback_url(url):
        parsed = urlsplit(base)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or base != f"http://127.0.0.1:{parsed.port}":
            raise ValueError("Expected an exact loopback server origin")
        if url != base:
            raise ValueError("Unexpected feed origin")
        return url

    def local_open(request, *, timeout):
        parsed = urlsplit(request.full_url)
        loopback_url(f"{parsed.scheme}://{parsed.netloc}")
        return opener.open(request, timeout=timeout)

    def emit(message):
        print(wire.dumps(message), flush=True)

    with (patch.object(price_client, "check_base_url", loopback_url),
          patch.object(feed_http, "urlopen", local_open),
          patch.object(price_client.LeagueIndexClient, "pause", lambda _self: 0.25),
          patch.object(price_cycle, "MANUAL_GAP_SECONDS", 0),
          patch.dict(os.environ, {"TRUEDIV_DEV_RECORDS": "", "TRUEDIV_UI_LANGUAGE": "en"})):
        price = price_client.PriceFeedClient(base, None, cache)
        index = price_client.LeagueIndexClient(base, cache)
        commands = queue.Queue()
        with patch.object(engine, "Health", lambda tail, offline: health(tail, offline, alive=lambda pid: bool(pid))):
            app = engine.Engine(folder / "Client.txt", cache, folder / "captures", folder / "runs.sqlite3", emit,
                                price_feed=price, leagues=index)
        app.commands = commands
        stdin = Thread(target=engine.stdin_reader, args=(commands,), daemon=True)
        stdin.start()
        index.start()
        try:
            app.run(Desktop(app.tail, cache))
        finally:
            index.stop.set()
            app.store.close()
            stdin.join(timeout=2)

if __name__ == "__main__":
    worker(Path(sys.argv[1]), sys.argv[2])
