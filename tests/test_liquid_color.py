"""Líquido de emoção trocado pela cor (truediv/liquid_color.py)."""
import cv2
import numpy as np

from truediv.liquid_color import LiquidColor
from truediv.money_reader import SCALE, Art, MoneyReader, cell_region

YELLOW, RED, PINK = (40, 200, 230), (40, 40, 220), (180, 90, 230)  # BGR


def _bottle(bgr):
    """Frasco: fundo transparente, vidro cinza em cima e líquido colorido embaixo (mesma forma para todos)."""
    img = np.zeros((47, 47, 4), np.uint8)
    cv2.circle(img, (23, 27), 16, (*bgr, 255), -1)
    cv2.rectangle(img, (17, 4), (29, 14), (120, 120, 120, 255), -1)
    return img


def _reader(tmp_path):
    arts = []
    for i, (name, color) in enumerate([("Liquid Paranoia", YELLOW), ("Diluted Liquid Ire", RED),
                                       ("Diluted Liquid Guilt", PINK), ("Potent Liquid Contempt", RED),
                                       ("Liquid Verisium", RED)]):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), _bottle(color))
        arts.append(Art(name, True, "Liquid", path, f"id-{i}"))
    return LiquidColor(MoneyReader(arts))


def _region(color, row=3, col=0):
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    size = round(47 * SCALE)
    icon = cv2.resize(_bottle(color), (size, size), interpolation=cv2.INTER_AREA)
    alpha = icon[:, :, 3:] / 255.0
    cw, ch = 630 / 12, 262 / 5
    y0, x0 = round(row * ch + (ch - size) / 2), round(col * cw + (cw - size) / 2)
    patch = grid[y0:y0 + size, x0:x0 + size]
    grid[y0:y0 + size, x0:x0 + size] = (icon[:, :, :3] * alpha + patch * (1 - alpha)).astype(np.uint8)
    return cell_region(grid, row, col)


def test_red_liquid_read_as_paranoia_becomes_diluted_ire_of_the_same_class(tmp_path):
    liquids = _reader(tmp_path)
    hit = liquids.confirm(_region(RED), "Liquid Paranoia")
    assert hit is not None and hit.art.name == "Diluted Liquid Ire"  # nunca Potent (outra classe)
    assert liquids.confirm(_region(PINK), "Liquid Paranoia").art.name == "Diluted Liquid Guilt"


def test_matching_color_keeps_the_catalog_reading(tmp_path):
    liquids = _reader(tmp_path)
    assert liquids.confirm(_region(YELLOW), "Liquid Paranoia") is None
    assert liquids.confirm(_region(RED), "Diluted Liquid Ire") is None


def test_verisium_is_not_an_emotion_and_is_never_touched(tmp_path):
    liquids = _reader(tmp_path)
    assert "Liquid Verisium" not in liquids.ref
    assert liquids.confirm(_region(YELLOW), "Liquid Verisium") is None
