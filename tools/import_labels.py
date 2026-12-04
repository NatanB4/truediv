"""Import the JSONL exported by the server (/labels/export) into local quarantine.

Usage (isolated, with neither user site-packages nor the current directory on the path):
    python -I tools/import_labels.py export.jsonl [--out data/labels_inbox]

Each line is validated again (strict schema, exact pixel size, and SHA-256 of the ID). The PNG is
generated here by trusted local code from the raw pixels; nothing external is run,
decompressed, or opened by a decoder. Filename = validated SHA-256 ID, never text from the server."""

import argparse
import json
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # with `-I` the script directory is not added automatically

from truediv.label_format import HEX64, MAX_BODY_BYTES, SIDE, InvalidLabel, check_label, label_id  # noqa: E402

NEWLINE = bytes([10])
DEFAULT_OUT =ROOT / "data" / "labels_inbox"
RECORD_FIELDS = frozenset({"id", "item_id", "quantity", "catalog_version", "resolution", "source", "pixels_b64"})


def encode_png(pixels: bytes) -> bytes:
    """Handwritten 8-bit RGB PNG (zlib + CRC): no Pillow, and no decoder processing external data."""
    rows = b"".join(b"\0" + pixels[y * SIDE * 3:(y + 1) * SIDE * 3] for y in range(SIDE))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", SIDE, SIDE, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def check_record(line: bytes) -> tuple[str, dict, bytes]:
    if len(line) > MAX_BODY_BYTES or line.count(b"{") != 1 or b"[" in line:
        raise InvalidLabel("linha")
    try:
        data = json.loads(line)
    except (ValueError, RecursionError) as error:
        raise InvalidLabel("json") from error
    if not isinstance(data, dict) or set(data) != RECORD_FIELDS:
        raise InvalidLabel("campos")
    key = data["id"]
    if not isinstance(key, str) or not HEX64.match(key):
        raise InvalidLabel("id")
    label, pixels = check_label({k: v for k, v in data.items() if k != "id"})
    if label_id(label, pixels) != key:
        raise InvalidLabel("sha256 não confere")
    return key, label, pixels


def _lines(handle):
    """File lines; a line longer than the limit becomes a marker without being read in full."""
    while True:
        line = handle.readline(MAX_BODY_BYTES + 2)
        if not line:
            return
        if len(line) > MAX_BODY_BYTES + 1 and not line.endswith(NEWLINE):
            while line and not line.endswith(NEWLINE):
                line = handle.readline(65536)
            yield b"x" * (MAX_BODY_BYTES + 1)
        else:
            yield line


def import_file(source: Path, out: Path) -> tuple[int, int, int]:
    """Return (written, duplicates, rejected)."""
    out.mkdir(parents=True, exist_ok=True)
    saved = repeated = rejected = 0
    with source.open("rb") as handle:
        for number, line in enumerate(_lines(handle), start=1):
            if not line.strip():
                continue
            try:
                key, label, pixels = check_record(line.strip())
            except InvalidLabel as error:
                rejected += 1
                print(f"linha {number}: rejeitada ({error})", file=sys.stderr)
                continue
            png = out / f"{key}.png"
            if png.exists():
                repeated += 1
                continue
            (out / f"{key}.json").write_text(json.dumps(label, sort_keys=True), encoding="utf-8")
            png.write_bytes(encode_png(pixels))
            saved += 1
    return saved, repeated, rejected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    saved, repeated, rejected = import_file(args.source, args.out)
    print(f"gravados={saved} repetidos={repeated} rejeitados={rejected} pasta={args.out}")
    return 1 if rejected else 0


if __name__ == "__main__":
    raise SystemExit(main())
