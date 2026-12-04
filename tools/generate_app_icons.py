"""Generate the TrueDiv icons with `python tools/generate_app_icons.py`."""

from pathlib import Path

from PIL import Image

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def render_small_icon(mark: Image.Image) -> Image.Image:
    # Remove six rows and six columns from the 22 px artwork, preserving the eyes and nose.
    columns = [x for x in range(mark.width) if x not in {1, 7, 10, 15, 18, 21}]
    rows = [y for y in range(mark.height) if y not in {5, 10, 12, 14, 16, 18}]
    icon = Image.new("RGBA", (16, 16))
    icon.putdata([mark.getpixel((x, y)) for y in rows for x in columns])
    return icon


def render_icon(mark: Image.Image, size: int) -> Image.Image:
    if size == 16:
        return render_small_icon(mark)

    # Each pixel takes up a whole block and the transparent margin fills out the requested size.
    width = size // mark.width * mark.width
    art = mark.resize((width, width), Image.Resampling.NEAREST)
    margin = (size - width) // 2
    icon = Image.new("RGBA", (size, size))
    icon.paste(art, (margin, margin))
    return icon


def main() -> None:
    with Image.open(OVERLAY / "src/assets/breu-mark-v12.png") as source:
        mark = source.convert("RGBA")

    output = OVERLAY / "installer"
    frames = [render_icon(mark, size) for size in ICO_SIZES]
    frames[-1].save(output / "icon.ico", sizes=[frame.size for frame in frames], append_images=frames[:-1])
    render_icon(mark, 512).save(output / "icon.png")


if __name__ == "__main__":
    main()
