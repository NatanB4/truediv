"""Segmentação dos dígitos no canto da célula."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterator

import cv2
import numpy as np

from truediv.stack_tint import MAX_TINT_SPREAD, MAX_WARM_TINT, warm_tint

# Faixa do topo da célula que nunca tem número: nas leituras certas dos conjuntos de desenvolvimento
# (2000+ células de pilha), o topo do número fica em >= 0,038 da altura da célula (2 px em 52) e nunca
# encosta na borda. Texto de fora (tooltip ou nome do item da linha de cima) desce até ~0,058 (3 linhas
# em 52 px; Scroll of Wisdom "40" lido 4 na amostra de medição, com o 0 grudado no texto). Corte em 0,06.
TOP_OVERLAY_FRAC = 0.06
MIN_HEIGHT_RATIO = 0.76  # glifo depois do primeiro (_same_number)
MIN_WIDTH_RATIO = 0.15  # largura / altura do glifo (_same_number)

if TYPE_CHECKING:
    from truediv.vision import VisionConfig


class CornerPlanes:
    """Cinza e saturação do canto de uma célula, calculados uma vez e recortados em cada tentativa de corte
    do _read_stack (antes, cada tentativa refazia os dois no seu recorte). Por pixel: o recorte do canto
    inteiro é igual ao cálculo no recorte menor, então o resultado é o mesmo."""

    def __init__(self, cell_bgr: np.ndarray) -> None:
        self.cell = cell_bgr
        self.gray = self.sat = None

    def get(self, roi_h: int, roi_w: int) -> tuple[np.ndarray, np.ndarray]:
        if self.gray is None or roi_h > self.gray.shape[0] or roi_w > self.gray.shape[1]:
            ch, cw = self.cell.shape[:2]  # de uma vez o maior canto que as tentativas pedem (até 0,5 x 0,95)
            h, w = max(roi_h, round(ch * 0.5)), max(roi_w, round(cw * 0.95))
            corner = np.ascontiguousarray(self.cell[:h, :w])
            self.gray = cv2.cvtColor(corner, cv2.COLOR_BGR2GRAY)
            self.sat = corner.max(axis=2).astype(np.int16) - corner.min(axis=2).astype(np.int16)
        return self.gray[:roi_h, :roi_w], self.sat[:roi_h, :roi_w]


def _digit_slices(
    comp_mask: np.ndarray,
    n_parts: int,
) -> list[tuple[slice, slice]]:
    """Divide um componente em exatamente n_parts pedaços nos N-1 vales mais profundos."""
    if n_parts <= 1:
        return [(slice(None), slice(None))]
    _, cw = comp_mask.shape
    if cw < n_parts:
        return []

    col_counts = comp_mask.sum(axis=0).astype(np.int32)
    targets = [round(i * cw / n_parts) for i in range(1, n_parts)]
    min_sep = max(1, cw // (n_parts * 2))

    candidates = sorted(
        range(min_sep, cw - min_sep + 1),
        key=lambda c: (int(col_counts[c]), min(abs(c - t) for t in targets)),
    )
    chosen: list[int] = []
    for c in candidates:
        if all(abs(c - prev) >= min_sep for prev in chosen):
            chosen.append(c)
            if len(chosen) == n_parts - 1:
                break

    cuts = sorted(chosen) if len(chosen) == n_parts - 1 else targets
    splits = [0, *cuts, cw]
    parts = []
    for s0, s1 in zip(splits, splits[1:]):
        ys, xs = np.nonzero(comp_mask[:, s0:s1])
        if len(ys) > 0:
            rows = slice(int(ys.min()), int(ys.max()) + 1)
            cols = slice(s0 + int(xs.min()), s0 + int(xs.max()) + 1)
            parts.append((rows, cols))
        else:
            parts.append((slice(None), slice(s0, s1)))
    return parts


def _split_into_n_parts(comp_gray: np.ndarray, comp_mask: np.ndarray, n_parts: int) -> list[np.ndarray]:
    return [comp_gray[patch] for patch in _digit_slices(comp_mask, n_parts)]


@dataclass(frozen=True, slots=True)
class Glyph:
    x: int
    y: int
    pixels: np.ndarray
    mask: np.ndarray
    tint: float = 0.0  # média de (R - B) do componente (stack_tint.py)

    @property
    def right(self) -> int:
        return self.x + self.pixels.shape[1]

    @property
    def bottom(self) -> int:
        return self.y + self.pixels.shape[0]


def _split_wide_component(
    glyph: Glyph,
    min_h: int,
    ref_digit_width: float | None = None,
    ref_digit_height: float | None = None,
) -> list[Glyph]:
    """Divide componentes largos (dígitos encostados) usando a largura média dos templates."""
    ch, cw = glyph.pixels.shape
    if ref_digit_width is not None and ref_digit_width > 0:
        scale = (ch / ref_digit_height) if (ref_digit_height and ref_digit_height > 0) else 1.0
        ref_w = ref_digit_width * scale
    else:
        ref_w = ch * 0.72

    if cw <= ref_w * 1.50:
        return [glyph]
    if cw > ref_w * 5.2:
        return []

    n_parts = max(2, min(5, round(cw / max(1.0, ref_w))))
    parts = []
    for ys, xs in _digit_slices(glyph.mask, n_parts):
        pixels = glyph.pixels[ys, xs]
        if pixels.shape[0] >= min_h and pixels.shape[1] >= 2:
            x, y = glyph.x + (xs.start or 0), glyph.y + (ys.start or 0)
            parts.append(Glyph(x, y, pixels, glyph.mask[ys, xs]))
    return parts


def _cut_top_overlay(binary: np.ndarray, labels: np.ndarray, cell_h: int) -> tuple[int, np.ndarray, np.ndarray]:
    """Tira, dos componentes que tocam a borda de cima, a faixa do topo (TOP_OVERLAY_FRAC) e rotula de novo.
    O número nunca toca a borda: o que toca é texto de fora, e o dígito grudado nele se solta."""
    cut = max(1, round(cell_h * TOP_OVERLAY_FRAC))
    touching = np.zeros(int(labels.max()) + 1, bool)  # tabela por rótulo: mais barata que np.isin (~15 µs)
    touching[labels[0]] = True
    touching[0] = False
    binary[:cut][touching[labels[:cut]]] = 0
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    return num_labels, labels, stats


def _same_number(glyph: Glyph, first: Glyph) -> bool:
    """O glifo alinhado depois do primeiro pertence ao mesmo número? Nas 991 leituras certas de 2+ dígitos
    dos conjuntos de desenvolvimento (amostras de medição):
    - cor: (R - B) a -15,2..+10,5 do primeiro (arte do Tul's Catalyst lida como "1": -45) -> MAX_TINT_SPREAD;
    - altura: >= 0,818 da do primeiro (traço da arte depois de um "1" na amostra de medição: 0,70) -> corte 0,76;
    - largura: "1" certo com largura >= 0,167 da altura (haste da arte do Tul's Catalyst: 0,13) -> corte 0,15."""
    h, w = glyph.pixels.shape
    return (
        abs(glyph.tint - first.tint) < MAX_TINT_SPREAD
        and h >= MIN_HEIGHT_RATIO * first.pixels.shape[0]
        and w >= MIN_WIDTH_RATIO * h
    )


def _extract_glyphs(
    cell_bgr: np.ndarray,
    config: VisionConfig,
    *,
    threshold: int | None = None,
    height_fraction: float | None = None,
    width_fraction: float | None = None,
    planes: CornerPlanes | None = None,
) -> tuple[list[Glyph], int, tuple[int, int]]:
    """Retorna os componentes alinhados, a altura mínima e as dimensões do recorte.
    `planes`: cinza e saturação do canto já calculados para esta célula (CornerPlanes)."""
    h, w = cell_bgr.shape[:2]
    default_roi_h = max(4, round(h * config.stack_roi_height_frac))
    roi_h = default_roi_h if height_fraction is None else max(4, round(h * height_fraction))
    roi_w = max(4, round(w * (config.stack_roi_width_frac if width_fraction is None else width_fraction)))
    if planes is None:
        roi_bgr = np.ascontiguousarray(cell_bgr[:roi_h, :roi_w])
        roi_gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        roi_sat = roi_bgr.max(axis=2).astype(np.int16) - roi_bgr.min(axis=2).astype(np.int16)
    else:
        roi_gray, roi_sat = planes.get(roi_h, roi_w)
    cutoff = config.digit_threshold if threshold is None else threshold
    binary = ((roi_gray >= cutoff) & (roi_sat <= config.digit_max_saturation)).astype(np.uint8) * 255

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if labels[0].any():  # texto de fora grudado no número pela borda de cima (_cut_top_overlay)
        num_labels, labels, stats = _cut_top_overlay(binary, labels, h)
    min_h = max(4, round(default_roi_h * config.digit_min_height_frac))
    max_h = max(min_h, round(roi_h * config.digit_max_height_frac))

    roi_shape = roi_gray.shape
    raw_blobs = []
    for idx in range(1, num_labels):
        x, y, cw, ch, area = (int(v) for v in stats[idx])
        if y > round(h * 0.22) or not (min_h <= ch <= max_h) or cw < max(2, round(ch * 0.15)):
            continue
        if area < max(4, round(cw * ch * 0.15)):
            continue
        comp_mask = labels[y : y + ch, x : x + cw] == idx
        tint = warm_tint(cell_bgr, x, y, comp_mask)
        if tint >= MAX_WARM_TINT:  # reflexo dourado da arte, não número branco
            continue
        comp_gray = np.where(comp_mask, roi_gray[y : y + ch, x : x + cw], 0)
        raw_blobs.append(Glyph(x, y, comp_gray, comp_mask, tint))

    if not raw_blobs:
        return [], min_h, roi_shape
    raw_blobs.sort(key=lambda glyph: glyph.x)
    first = raw_blobs[0]
    if first.x > round(w * 0.20):
        return [], min_h, roi_shape
    # O stack avança a partir do canto e compartilha a mesma linha de base.
    # Reflexos isolados no ícone podem passar pelo limiar de branco.
    tolerance = max(2, round(h * 0.045))
    max_gap = max(3, round(w * 0.09))
    right = first.x
    aligned = []
    for glyph in raw_blobs:
        if glyph.x - right > max_gap:
            break
        if abs(glyph.y - first.y) <= tolerance and abs(glyph.bottom - first.bottom) <= tolerance:
            if glyph is not first and not _same_number(glyph, first):  # cor ou forma de arte, não de dígito
                continue
            aligned.append(glyph)
            right = glyph.right
    return aligned, min_h, roi_shape


def _extract_digit_components(
    cell_bgr: np.ndarray,
    config: VisionConfig,
    ref_digit_width: float | None = None,
    ref_digit_height: float | None = None,
    *,
    threshold: int | None = None,
    height_fraction: float | None = None,
) -> list[np.ndarray]:
    """Extrai dígitos da esquerda à direita dividindo componentes largos na leitura."""
    blobs, min_h, _ = _extract_glyphs(cell_bgr, config, threshold=threshold, height_fraction=height_fraction)
    digits: list[np.ndarray] = []
    for blob in blobs:
        parts = _split_wide_component(blob, min_h, ref_digit_width, ref_digit_height)
        if not parts:
            return []
        digits.extend(part.pixels for part in parts)
    return digits


def _join_arcs(left: Glyph, right: Glyph) -> Glyph | None:
    height = max(left.bottom, right.bottom) - min(left.y, right.y)
    gap = right.x - left.right
    width = right.right - left.x
    if (
        not 0 <= gap <= min(2, round(height * 0.18))
        or max(left.pixels.shape[1], right.pixels.shape[1]) > height * 0.46
        or abs(left.y - right.y) > 1
        or abs(left.bottom - right.bottom) > 1
        or not 0.50 <= width / height <= 0.95
    ):
        return None
    y = min(left.y, right.y)
    pixels = np.zeros((height, width), np.uint8)
    for arc in (left, right):
        pixels[arc.y - y : arc.bottom - y, arc.x - left.x : arc.right - left.x] = arc.pixels
    return Glyph(left.x, y, pixels, pixels > 0)


def digit_candidates(
    cell: np.ndarray,
    config: VisionConfig,
    ref_width: float | None,
    ref_height: float | None,
    threshold: int,
    height_fraction: float,
    planes: CornerPlanes | None = None,
) -> Iterator[tuple[list[Glyph], float]]:
    """Gera segmentações e penaliza cortes pelo recorte ou pelo divisor."""
    blobs, min_h, (roi_h, roi_w) = _extract_glyphs(
        cell, config, threshold=threshold, height_fraction=height_fraction, planes=planes,
    )
    # Contadores longos podem cruzar a largura padrão do canto.
    if blobs and blobs[-1].right == roi_w and roi_w < round(cell.shape[1] * 0.90):
        blobs, min_h, (roi_h, roi_w) = _extract_glyphs(
            cell, config, threshold=threshold, height_fraction=height_fraction, width_fraction=0.90, planes=planes,
        )
    parts = [_split_wide_component(blob, min_h, ref_width, ref_height) for blob in blobs]
    if not parts or not all(parts):
        return
    split = [glyph for group in parts for glyph in group]
    edge_penalty = 0.13 * sum(glyph.bottom == roi_h or glyph.right == roi_w for glyph in blobs)
    can_keep_whole = len(split) > len(blobs) and all(blob.pixels.shape[1] <= blob.pixels.shape[0] for blob in blobs)
    yield split, edge_penalty + (0.10 if can_keep_whole else 0.0)

    # Um zero largo pode cruzar o limite do divisor mesmo com as duas metades conectadas.
    if can_keep_whole:
        yield blobs, edge_penalty
    for i, (left, right) in enumerate(zip(blobs, blobs[1:])):
        arc = _join_arcs(left, right)
        if arc is not None:
            before = [glyph for group in parts[:i] for glyph in group]
            after = [glyph for group in parts[i + 2 :] for glyph in group]
            yield [*before, arc, *after], edge_penalty


