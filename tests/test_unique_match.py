from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from truediv.segmenter import Footprint
from truediv.unique_head import UniqueHead
from truediv.unique_match import ArtMatcher, Calibration, sockets

CAL = replace(Calibration.load(), socket_votes=18, mask_rune_sockets=False)


def _icon(seed, w=2, h=1):
    """Ícone RGBA de w x h células (47 px por célula), com desenho aleatório e borda transparente."""
    rng = np.random.default_rng(seed)
    rgb = cv2.GaussianBlur(rng.integers(0, 255, (h * 47, w * 47, 3), dtype=np.uint8), (5, 5), 0)
    alpha = np.zeros((h * 47, w * 47), np.uint8)
    alpha[3:-3, 3:-3] = 255
    return np.dstack([rgb, alpha])


def _grid_with(icon, f, cal=CAL):
    """Grade 12x5 com o ícone desenhado como o jogo: esticado pela escala, centralizado."""
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    cw, ch = 630 / 12, 262 / 5
    s = cal.pixels_per_cell * cal.scale((f.width, f.height))
    t = cv2.resize(icon, (round(f.width * s), round(f.height * s)), interpolation=cv2.INTER_AREA)
    x0 = round(f.col * cw + (f.width * cw - t.shape[1]) / 2)
    y0 = round(f.row * ch + (f.height * ch - t.shape[0]) / 2)
    a = t[:, :, 3:] / 255
    area = grid[y0:y0 + t.shape[0], x0:x0 + t.shape[1]]
    area[:] = (t[:, :, :3] * a + area * (1 - a)).astype(np.uint8)
    return grid


def _matcher(tmp_path, icons):
    files = []
    for i, icon in enumerate(icons):
        path = tmp_path / f"{i}.png"
        cv2.imwrite(str(path), icon)
        files.append(path)
    return ArtMatcher(files, np.array([(2, 1)] * len(icons)), CAL)


def test_the_right_art_scores_high_and_another_art_low(tmp_path):
    f = Footprint(3, 1, 2, 1)
    right, other = _icon(1), _icon(2)
    matcher = _matcher(tmp_path, [right, other])
    region = matcher.region(_grid_with(right, f), f)
    right_ncc, other_ncc = matcher.ncc(region, 0), matcher.ncc(region, 1)
    assert right_ncc > 0.75 and other_ncc < 0.3  # meia resolução borra o ruído do ícone sintético


def test_missing_icon_cannot_be_compared(tmp_path):
    matcher = ArtMatcher([None], np.array([(2, 1)]), CAL)
    f = Footprint(0, 0, 2, 1)
    assert matcher.ncc(matcher.region(np.zeros((262, 630, 3), np.uint8), f), 0) == -1.0


def test_empty_socket_is_masked():
    region = np.full((60, 60, 3), 120, np.uint8)
    cv2.circle(region, (30, 30), 14, (20, 20, 20), -1)
    cv2.circle(region, (30, 30), 14, (150, 150, 160), 2)
    blocked = sockets(region, votes=10, with_runes=False)
    assert blocked[30, 30] == 1 and blocked[2, 2] == 0


def test_head_round_trip_and_similarity_shape(tmp_path):
    rng = np.random.default_rng(0)
    proxies = rng.normal(size=(3, 8)).astype(np.float32)
    head = UniqueHead(rng.normal(size=(1280, 16)).astype(np.float32), np.zeros(16, np.float32),
                      rng.normal(size=(16, 8)).astype(np.float32), np.zeros(8, np.float32),
                      proxies / np.linalg.norm(proxies, axis=1, keepdims=True), [["A"], ["B", "B2"], ["C"]],
                      np.array(["unique", "base", "unique"]), np.array([(2, 1), (2, 1), (1, 1)]),
                      [".cache/a.png", ".cache/b.png", ".cache/c.png"])
    head.save(tmp_path / "h.npz")
    back = UniqueHead.load(tmp_path / "h.npz")
    sims = back.similarities(rng.normal(size=(4, 1280)).astype(np.float32))
    assert sims.shape == (4, 3) and np.all(np.abs(sims) <= 1.0001)
    assert back.names[1] == ["B", "B2"] and back.icons[2] == ".cache/c.png"


def test_small_items_have_no_socket_mask(tmp_path):
    """Anel redondo não pode ser apagado como se fosse socket (Stone of Lazhwar)."""
    matcher = ArtMatcher([None], np.array([(1, 1)]), replace(CAL, socket_votes=10, mask_rune_sockets=True))
    grid = np.full((262, 630, 3), (45, 16, 10), np.uint8)
    cv2.circle(grid, (26, 26), 14, (20, 20, 20), -1)
    cv2.circle(grid, (26, 26), 14, (150, 150, 160), 2)
    assert not matcher.region(grid, Footprint(0, 0, 1, 1)).blocked.any()
    assert matcher.region(grid, Footprint(0, 0, 2, 2)).blocked.any()


@pytest.mark.parametrize("data", ["seed/data", "data"])
def test_every_art_of_the_shipped_head_has_a_readable_icon(data):
    """Se faltar ícone de alguma arte da cabeça, o NCC dela vira −1 e o único some. Vale para a semente versionada
    (o que um clone e o instalador levam) e para os dados em uso nesta máquina."""
    from truediv.unique_head import HEAD_FILE

    root = Path(__file__).resolve().parents[1] / data
    head_file, cache = root / "models" / HEAD_FILE, root / "cache"
    if data == "data" and not head_file.exists():
        pytest.skip("data/models ainda não existe: o motor copia da semente na primeira abertura")
    head = UniqueHead.load(head_file)
    missing = []
    for names, rel in zip(head.names, head.icons):
        img = cv2.imread(str(cache / rel), cv2.IMREAD_UNCHANGED)
        if img is None or img.ndim != 3 or img.shape[2] != 4:
            missing.append(names[0])
    assert not missing, f"{len(missing)} artes sem ícone RGBA legível: {missing[:10]}"


def _dark_grid():
    rng = np.random.default_rng(0)
    return np.clip(rng.normal(28, 4, (262, 630, 3)), 0, 255).astype(np.uint8)


def test_text_mask_finds_a_line_of_light_text_on_a_dark_box():
    from truediv.unique_match import text_mask

    grid = _dark_grid()
    cv2.rectangle(grid, (100, 90), (260, 106), (16, 14, 12), -1)
    cv2.putText(grid, "Quality: +20%", (104, 102), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (205, 205, 200), 1, cv2.LINE_AA)
    mask = text_mask(grid)
    assert mask[96:101, 110:140].all()  # o miolo da palavra "Quality:" sai do NCC ("+20%" é curta demais)
    assert not mask[150:].any() and not mask[:, 300:].any()  # e nada além dela


def test_text_mask_ignores_stack_numbers_borders_and_socket_rims():
    from truediv.unique_match import text_mask

    grid = _dark_grid()
    cv2.putText(grid, "10", (60, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (230, 230, 230), 1, cv2.LINE_AA)  # pilha
    cv2.line(grid, (200, 60), (300, 60), (60, 90, 220), 2)  # borda de célula selecionada
    for cx in (420, 470):  # aros de dois sockets lado a lado
        cv2.circle(grid, (cx, 150), 18, (10, 10, 10), -1)
        cv2.circle(grid, (cx, 150), 18, (200, 200, 200), 2, cv2.LINE_AA)
    assert not text_mask(grid).any()


def _reference_ncc(matcher, region, k):
    """O NCC mascarado como era antes do cache de pesos (máscara e molde refeitos a cada chamada)."""
    from numpy.lib.stride_tricks import sliding_window_view

    t, alpha = matcher._template(k)
    th, tw = t.shape[:2]
    px = region.pixels
    oy, ox = (px.shape[0] - th) // 2, (px.shape[1] - tw) // 2
    mask = alpha & ~region.blocked[oy:oy + th, ox:ox + tw]
    if mask.sum() < matcher.cal.min_mask_pixels:
        return -1.0
    x = np.ascontiguousarray(sliding_window_view(px, (th, tw, 3))[:, :, 0].reshape(-1, th * tw * 3))
    m3 = np.repeat(mask[:, :, None], 3, axis=2).reshape(-1).astype(np.float32)
    tf = t.reshape(-1)
    tc = m3 * (tf - tf[m3 > 0].mean())
    tc /= np.linalg.norm(tc) + 1e-6
    dot, total, squares = x @ tc, x @ m3, (x * x) @ m3
    return float((dot / (np.sqrt(np.maximum(squares - total * total / m3.sum(), 0)) + 1e-6)).max())


def test_cached_ncc_weights_give_the_same_score_with_and_without_blocked_pixels(tmp_path):
    f = Footprint(3, 1, 2, 1)
    right, other = _icon(1), _icon(2)
    matcher = _matcher(tmp_path, [right, other])
    region = matcher.region(_grid_with(right, f), f)
    assert not region.blocked.any()
    for _ in range(2):  # a 2ª vez sai do cache de pesos sem nada bloqueado
        assert [matcher.ncc(region, k) for k in (0, 1)] == [_reference_ncc(matcher, region, k) for k in (0, 1)]
    assert set(matcher._unblocked) == {0, 1}
    blocked = region.blocked.copy()
    blocked[:, : blocked.shape[1] // 3] = True  # um terço tapado: pesos da máscara desta janela, sem cache
    covered = type(region)(region.pixels, blocked)
    assert matcher.ncc(covered, 0) == _reference_ncc(matcher, covered, 0) != matcher.ncc(region, 0)
    assert matcher.ncc(covered, 1) == _reference_ncc(matcher, covered, 1)  # 2ª arte: janela livre do cache da região
    assert len(covered.free) == 1 and set(matcher._alpha3) == {0, 1}
    blocked[:] = True  # tudo tapado: máscara pequena demais
    assert matcher.ncc(type(region)(region.pixels, blocked), 0) == -1.0
