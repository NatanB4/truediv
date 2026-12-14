"""Check catalog PNG dimensions without opening an image decoder."""

ICON_MAX_PX = 1024
_PNG = b"\x89PNG\r\n\x1a\n"


def png_dimensions(raw: bytes | None) -> tuple[int, int]:
    if raw is None or len(raw) < 24 or not raw.startswith(_PNG) or raw[8:16] != b"\0\0\0\rIHDR":
        raise ValueError("PNG sem cabeçalho IHDR")
    width = int.from_bytes(raw[16:20], "big")
    height = int.from_bytes(raw[20:24], "big")
    if not (1 <= width <= ICON_MAX_PX and 1 <= height <= ICON_MAX_PX):
        raise ValueError("PNG com dimensões fora do limite")
    return width, height
