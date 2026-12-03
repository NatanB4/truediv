"""Importa o JSONL exportado do servidor (/labels/export) para a quarentena local.

Uso (isolado, sem site-packages do usuário nem diretório atual no path):
    python -I tools/import_labels.py export.jsonl [--out data/labels_inbox]

Cada linha é validada de novo (esquema estrito, tamanho exato dos pixels e sha256 do id). O PNG é
gerado aqui, por código local e confiável, a partir dos pixels crus; nada de fora é executado,
descompactado ou aberto por decoder. Nome de arquivo = id sha256 validado, nunca texto do servidor."""

import argparse
import json
from pathlib import Path
import struct
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # com `-I` o diretório do script não entra sozinho

from truediv.label_format import HEX64, MAX_BODY_BYTES, SIDE, InvalidLabel, check_label, label_id  # noqa: E402

NEWLINE = bytes([10])
DEFAULT_OUT =ROOT / "data" / "labels_inbox"
RECORD_FIELDS = frozenset({"id", "item_id", "quantity", "catalog_version", "resolution", "source", "pixels_b64"})


def encode_png(pixels: bytes) -> bytes:
    """PNG RGB 8 bits escrito à mão (zlib + CRC): sem Pillow, sem decoder sobre dado externo."""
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
    """Linhas do arquivo; uma linha maior que o limite vira um marcador, sem carregá-la inteira."""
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
    """Devolve (gravados, repetidos, rejeitados)."""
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
