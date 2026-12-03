"""Desempate entre ícones gêmeos do catálogo (truediv/currency_twins.py)."""

import cv2
import numpy as np

from truediv.currency_twins import TwinResolver
from truediv.vision import InventoryReader

BACKGROUND = np.array([29, 1, 1], np.float32)


def _icon(detail: str | None = None, corner: bool = False) -> np.ndarray:
    """Ícone RGBA 64x64: disco texturizado; `detail` acrescenta um glifo colorido no miolo."""
    rng = np.random.default_rng(3)
    rgba = np.zeros((64, 64, 4), np.uint8)
    cv2.circle(rgba, (32, 34), 26, (120, 110, 100, 255), -1)
    noise = rng.integers(0, 60, (64, 64, 3), dtype=np.uint8)
    rgba[:, :, :3] = np.where(rgba[:, :, 3:] > 0, rgba[:, :, :3] + noise, 0)
    if detail == "bar":
        cv2.line(rgba, (20, 30), (44, 46), (40, 120, 255, 255), 4)
    elif detail == "cross":
        cv2.line(rgba, (20, 46), (44, 30), (40, 120, 255, 255), 4)
    if corner:  # só no canto da pilha (superior esquerdo)
        rgba[2:16, 2:24] = (255, 255, 255, 255)
    return rgba


def _cell(rgba: np.ndarray, size: int = 52) -> np.ndarray:
    small = cv2.resize(rgba, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32)
    alpha = small[:, :, 3:] / 255
    bgr = small[:, :, 2::-1] * alpha + BACKGROUND * (1 - alpha)
    return np.clip(bgr, 0, 255).astype(np.uint8)


def test_detail_picks_the_twin_that_matches_the_cell() -> None:
    twins = TwinResolver([_icon("bar"), _icon("cross")], BACKGROUND)
    assert twins.resolve(_cell(_icon("cross")), [0, 1]) == 1
    assert twins.resolve(_cell(_icon("bar")), [0, 1]) == 0
    assert twins.resolve(_cell(_icon("bar")), [1, 0]) == 0


def test_text_corners_are_ignored() -> None:
    # Ícones que só diferem no canto da pilha são a mesma arte: o desempate não troca.
    twins = TwinResolver([_icon("bar"), _icon("bar", corner=True)], BACKGROUND)
    assert twins.resolve(_cell(_icon("bar", corner=True)), [0, 1]) == 0
    assert twins.resolve(_cell(_icon("bar")), [1, 0]) == 1


class _EmptyCatalog:
    def items(self):
        return []


def test_twins_never_create_a_reading_in_a_rejected_cell() -> None:
    reader = InventoryReader(_EmptyCatalog())

    def rejected(cell, multicell):
        return None, 0.5, 1, [0, 1]  # havia gêmeos perto, mas a célula não foi aceita

    def resolve(cell, ranked):
        raise AssertionError("o desempate não pode rodar numa célula rejeitada")

    reader._accept_cell = rejected
    reader._twins.resolve = resolve
    assert reader._read_occupied_cell(np.zeros((52, 52, 3), np.uint8), False) == (None, 0.5, 1)


def _rune(name: str):
    from pathlib import Path

    from truediv.contracts import CatalogItem

    return CatalogItem(name.lower(), name, "Runes", Path(f"{name}.png"), 0.0, 0.0)


def _reader_with(linear_pick: int, similarity: dict[tuple[int, int], float]) -> InventoryReader:
    """Leitor com o casamento simulado: silhueta escolhe o 0 (0,86, sem pilha); o linear escolhe `linear_pick`."""
    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind"), _rune("Omen")]

    def match(cell, linear=False, dimmed_tier=False):
        if linear:
            return reader._tmpl_items[linear_pick], 0.95, []
        return reader._tmpl_items[0], 0.86, [0, 1, 2]

    reader._match_ranked = match
    reader._read_stack = lambda cell, **kw: (1, False, 0.0) if kw.get("scored") else (1, False)
    reader._icon_details.silhouette_similarity = lambda a, b: similarity.get((a, b), 0.0)
    reader._twins.resolve = lambda cell, ranked: ranked[0]
    return reader


def test_disagreeing_only_between_true_twins_still_accepts_the_cell() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    reader = _reader_with(1, {(0, 1): 0.99, (0, 2): 0.80})
    assert reader._read_occupied_cell(cell, False)[0].name == "Body"


def test_disagreeing_with_a_merely_similar_icon_rejects_the_cell() -> None:
    # Silhueta abaixo de 0,95 (essência × omen) não é gêmeo: a discordância continua rejeitando.
    cell = np.full((52, 52, 3), 200, np.uint8)
    reader = _reader_with(2, {(0, 1): 0.99, (0, 2): 0.80})
    assert reader._read_occupied_cell(cell, False)[0] is None


def test_twin_ranking_belongs_to_the_cell_even_with_two_threads_reading_at_once() -> None:
    """O leitor de moedas roda em duas threads (UniqueReader._read_coins_split). A lista de gêmeos de cada célula
    não pode vir da outra: a barreira força as duas threads a casar antes de qualquer uma desempatar (a ordem que
    trocava as listas quando elas ficavam guardadas no leitor)."""
    import threading

    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind"), _rune("Soul"), _rune("Omen")]
    ranked_of = {10: [0, 1], 200: [2, 3]}  # célula escura (10): Body x Mind; clara (200): Soul x Omen
    barrier = threading.Barrier(2, timeout=5)

    def match(cell, linear=False, dimmed_tier=False):
        ranked = ranked_of[int(cell[0, 0, 0])]
        reader._twin_ranked = ranked  # o que o leitor antigo guardava na instância
        barrier.wait()  # as duas threads casam antes de qualquer uma desempatar
        return reader._tmpl_items[ranked[0]], 0.97, ranked

    seen = {}

    def resolve(cell, ranked):
        seen[int(cell[0, 0, 0])] = list(ranked)
        return ranked[0]

    reader._match_ranked = match
    reader._match_cell = lambda cell, linear=False, dimmed_tier=False: match(cell, linear, dimmed_tier)[:2]
    reader._read_stack = lambda cell, **kw: (5, True, 0.9) if kw.get("scored") else (5, True)  # pilha lida: sem o 2º casamento (linear)
    reader._twins.resolve = resolve
    cells = [np.full((52, 52, 3), v, np.uint8) for v in ranked_of]
    out = [None, None]
    threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, reader._read_occupied_cell(cells[i], False)))
               for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert seen == ranked_of  # cada célula desempatou com os próprios gêmeos
    assert [o[0].name for o in out] == ["Body", "Soul"]


def _reader_with_weak_one(weak: float, wide: bool, narrowed: float) -> tuple[InventoryReader, list]:
    """Item reconhecido (0,97, sem depender da pilha); a leitura normal da pilha dá "1" com a nota `weak`; a
    leitura da fonte larga daria 4 com a nota `narrowed`; `wide`: há glifo largo no canto?"""
    reader = InventoryReader(_EmptyCatalog())
    reader._tmpl_items = [_rune("Body"), _rune("Mind")]
    reader._match_ranked = lambda cell, linear=False, dimmed_tier=False: (reader._tmpl_items[0], 0.97, [0, 1])
    reader._twins.resolve = lambda cell, ranked: ranked[0]
    calls = []

    def read_stack(cell, **kw):
        quantity, score = 1, weak
        if kw.get("narrow"):
            calls.append(kw)
            quantity, score = 4, narrowed
        confirmed = score > kw.get("min_score", 0.0)
        return (quantity, confirmed, score) if kw.get("scored") else (quantity, confirmed)

    reader._read_stack = read_stack
    reader._has_wide_glyph = lambda cell: wide
    return reader, calls


def test_weak_one_on_a_recognised_item_becomes_the_wide_font_number() -> None:
    """Fonte larga: o "4" da fonte larga saía 1 porque a haste era lida sozinha (0,586,
    abaixo do piso do número fantasma). Com o item já decidido, o "1" fraco tenta a leitura da fonte larga."""
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=True, narrowed=0.82)
    item, _, quantity = reader._read_occupied_cell(cell, False)
    assert item.name == "Body" and quantity == 4
    assert len(calls) == 1 and calls[0]["min_score"] == floor  # a leitura estreitada usa o mesmo piso


def test_weak_one_without_a_wide_glyph_stays_pending_without_retry() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=False, narrowed=0.82)
    assert reader._read_occupied_cell(cell, False)[2] is None and calls == []  # o filtro barato nem deixa reler


def test_narrowed_reading_below_the_phantom_floor_stays_pending() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor - 0.01, wide=True, narrowed=floor - 0.01)
    item, _, quantity = reader._read_occupied_cell(cell, False)
    assert item.name == "Body" and quantity is None and len(calls) == 1  # releu, mas a nota não passa do piso


def test_confident_one_never_tries_the_wide_font() -> None:
    cell = np.full((52, 52, 3), 200, np.uint8)
    floor = InventoryReader(_EmptyCatalog()).config.quantity_min_score
    reader, calls = _reader_with_weak_one(floor + 0.01, wide=True, narrowed=0.95)
    assert reader._read_occupied_cell(cell, False)[2] == 1 and calls == []  # "1" de verdade: fica como está
