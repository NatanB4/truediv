from pathlib import Path

from PIL import Image

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"


def test_small_app_icon_keeps_both_pupils_and_nose():
    with (
        Image.open(OVERLAY / "installer/icon.ico") as ico,
        Image.open(OVERLAY / "src/assets/breu-mark-v12.png") as source,
    ):
        frame = ico.ico.getimage((16, 16)).convert("RGBA")
        mark = source.convert("RGBA")

    for source_x, icon_x in ((5, 4), (12, 9)):
        for dx, dy in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):
            assert frame.getpixel((icon_x + dx, 6 + dy)) == mark.getpixel((source_x + dx, 7 + dy))

    for source_x, icon_x in ((8, 6), (9, 7)):
        assert frame.getpixel((icon_x, 8)) == mark.getpixel((source_x, 9))
