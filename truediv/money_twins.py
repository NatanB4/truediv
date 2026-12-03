"""Gêmeo de fora do catálogo de moedas: a leitura do catálogo só cede quando o MoneyReader confirma.

O leitor de moedas (vision.py) só conhece o catálogo do poe.ninja. Um item de fora com a mesma
silhueta e outra cor (Omen of Corruption vermelho x Omen of Dextral Annulment roxo; Omen of Secret
Compartments x Omen of the Hunt; runas e essências com outro glifo/cor que o catálogo não tem)
sai lido com confiança como o gêmeo do catálogo.

O MoneyReader seleciona candidatas fora do catálogo de moedas pela similaridade em cinza. Entre
runas, a triagem também admite contornos alfa semelhantes quando as artes são da mesma família
ou atingem um piso menor em cinza. O NCC fino em cor compara a leitura e as candidatas com os
cantos de número mascarados. A troca exige o piso monetário e uma vantagem na correlação (LEAD).

Gêmeo só de cor (essências do mesmo tier: a mesma arte com outro tom): o NCC fino do certo vence por pouco
(0,018–0,048) e ficava abaixo de LEAD. Com folga menor (COLOR_LEAD), o gêmeo ainda troca se a cor da célula
(a*, b* dos pixels saturados, a mesma medida do liquid_color) está perto do ícone dele e longe do ícone lido.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .dimmed import brighten, is_dimmed
from .image_file import read_image
from .liquid_color import SIZE, saturated_color
from .money_reader import MONEY_MIN, PAD, Art, MoneyHit, MoneyReader, cell_region
from .money_variants import base_name
from .pixel_cache import pixel_key

_MISSING = object()  # a confirmação pode ser None (fica a leitura do catálogo): o cache guarda os dois

# Escolhidos na grade 0,6–0,85 x 0,00–0,12 em uma amostra de medição (rótulos congelados): com LEAD 0,03 uma leitura
# certa trocava; com 0,05, nenhuma (12 de 19 erros do catálogo corrigidos). Medida em
# A avaliação compara a leitura normal com a versão sem máscara nos cantos.
TWIN_MIN = 0.80  # similaridade das miniaturas 32x32 (cinza ou, entre runas, alfa)
# Nos 10.080 pares de runas entre os dois catálogos, 0,65 é o primeiro corte em passos de 0,01
# que reduz à metade as inclusões só pelo alfa (1.308 para 638) ao preservar as 45 da mesma família.
RUNE_GRAY_MIN = 0.65
LEAD = 0.05  # folga do NCC fino do gêmeo sobre o NCC da leitura do catálogo
# Folga menor quando a cor confirma. Calibrada nas 630 leituras do catálogo com gêmeo de fora dos conjuntos
# rotulados nas amostras de medição (2026-11-27): entre 0,015 e 0,05 de folga ficam 12 células, todas
# essências, com a cor a 1,3–4,3 do gêmeo e a 11,7–16,9 da leitura (9 erradas pelo rótulo; nas outras 3 a troca
# contraria o rótulo e fica para adjudicação). A leitura certa de maior folga fora delas tem 0,002. O LEAD de 0,05
# vinha de uma dessas 3 (na amostra de medição, rotulada como Flames). A regra só vale entre essências e em célula não esmaecida
# (_is_essence). Nos 439 inventários da paridade ela troca células que a calibração não viu, entre elas 4 Perfect
# Essence of Electricity que viram the Mind.
COLOR_LEAD = 0.015
COLOR_NEAR, COLOR_GAP = 6.0, 6.0  # distância máxima da cor ao gêmeo e folga mínima sobre a distância à leitura


def _is_essence(name: str) -> bool:
    """A regra de cor só vale entre essências (revisão do leitor, 2026-11-27). Líquidos de emoção ficam com o
    liquid_color (a cor separa mal Contempt de Ferocity). Célula esmaecida também fica de fora: a cor da célula
    clareada não é confiável (Greater Essence of Enhancement esmaecida,
    passava no teste de cor para Battle)."""
    return "Essence of" in name


def _rune_outlines(
    arts: list[Art], indices: list[int], cached: dict[Path, np.ndarray],
) -> tuple[list[int], np.ndarray, np.ndarray]:
    """Posições, contornos e nomes-base das runas na lista de artes comparadas."""
    positions, outlines, families = [], [], []
    for position, index in enumerate(indices):
        art = arts[index]
        if art.kind == "Runes":
            positions.append(position)
            outlines.append(cached[art.path])
            families.append(base_name(art.name.removeprefix("Lesser ")))
    return positions, np.array(outlines, dtype=np.float32), np.array(families)


class OutsideTwins:
    def __init__(self, reader: MoneyReader, catalog_names: set[str] | None = None) -> None:
        """`catalog_names`: nomes do catálogo de moedas do app. Sem ele, saem das artes do leitor:
        id sem ':' é do catálogo do app (money_arts; o mesmo critério do UniqueReader.describe)."""
        self.reader = reader
        if catalog_names is None:
            catalog_names = {a.name for a in reader.arts if a.money and a.item_id and ":" not in a.item_id}
        self.rows: dict[str, list[int]] = {}  # nome -> linhas do MoneyReader (artes monetárias)
        for k, a in enumerate(reader.arts):
            if a.money:
                self.rows.setdefault(a.name, []).append(k)
        self.outside: dict[str, list[str]] = {}
        self._colors: dict[int, np.ndarray | None] = {}  # linha do MoneyReader -> cor do ícone (sob demanda)
        self._corner = np.ones((SIZE, SIZE), bool)
        self._corner[:18, :20] = False  # pilha (o mesmo canto do liquid_color)
        twins = reader.twins
        if twins is None or not len(twins.arts):
            return
        inside = [i for i, a in enumerate(twins.arts) if a.name in catalog_names and a.name in self.rows]
        out = [j for j, a in enumerate(twins.arts) if a.name not in catalog_names and a.name in self.rows]
        if not inside or not out:
            return
        gray = twins.thumbs[inside] @ twins.thumbs[out].T
        similar = gray >= TWIN_MIN
        rune_in, outlines_in, families_in = _rune_outlines(twins.arts, inside, reader.rune_outlines)
        rune_out, outlines_out, families_out = _rune_outlines(twins.arts, out, reader.rune_outlines)
        if rune_in and rune_out:
            pairs = np.ix_(rune_in, rune_out)
            alpha = outlines_in @ outlines_out.T
            same_family = families_in[:, None] == families_out
            similar[pairs] |= (alpha >= TWIN_MIN) & (same_family | (gray[pairs] >= RUNE_GRAY_MIN))
        for row, i in zip(similar, inside):  # um nome pode ter várias artes: vale qualquer par
            x = twins.arts[i].name
            ys = {twins.arts[out[j]].name for j in np.flatnonzero(row)}
            if ys:
                self.outside[x] = sorted(set(self.outside.get(x, [])) | ys)

    def confirm(self, region: np.ndarray, name: str) -> MoneyHit | None:
        """Leitura do MoneyReader que substitui a do catálogo (`name`) na célula, ou None (fica a do catálogo).
        `region`: cell_region da grade de referência."""
        ys = self.outside.get(name)
        if not ys:
            return None
        cell = region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD]
        dimmed = is_dimmed(cell)
        if dimmed:  # cor da célula esmaecida pelo filtro de busca (dimmed.py): compara a clara
            region = brighten(region, cell)
        mine = self.rows[name]
        theirs = [r for y in ys for r in self.rows[y]]
        ncc = self.reader.fine_scores(region, mine + theirs)  # uma conta só para a leitura e os gêmeos
        own, best = float(ncc[:len(mine)].max()), int(np.argmax(ncc[len(mine):]))
        score = float(ncc[len(mine) + best])
        art: Art = self.reader.arts[theirs[best]]
        if score < MONEY_MIN:
            return None
        if score < own + LEAD:
            # Folga pequena: só essência por essência, em célula não esmaecida, e com a cor confirmando.
            by_color = not dimmed and score >= own + COLOR_LEAD and _is_essence(name) and _is_essence(art.name)
            if not by_color or not self._color_confirms(region, mine, self.rows[art.name]):
                return None
        # O concorrente aqui é a moeda já reconhecida. A folga sobre ela foi validada acima.
        return MoneyHit(art, score, -1.0)

    def _icon_color(self, row: int) -> np.ndarray | None:
        if row not in self._colors:
            img = read_image(self.reader.arts[row].path, cv2.IMREAD_UNCHANGED)
            color = None
            if img is not None and img.ndim == 3 and img.shape[2] == 4:
                img = cv2.resize(img, (SIZE, SIZE), interpolation=cv2.INTER_AREA)
                color = saturated_color(np.ascontiguousarray(img[:, :, :3]), img[:, :, 3] > 160)
            self._colors[row] = color
        return self._colors[row]

    def _color_confirms(self, region: np.ndarray, mine: list[int], twin: list[int]) -> bool:
        """A cor da célula está perto do ícone do gêmeo e longe do ícone da leitura (COLOR_NEAR, COLOR_GAP)."""
        cell = cv2.resize(region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD], (SIZE, SIZE),
                          interpolation=cv2.INTER_AREA)
        color = saturated_color(cell, self._corner)
        if color is None:
            return False

        def distance(rows: list[int]) -> float | None:
            found = [float(np.linalg.norm(color - c)) for c in map(self._icon_color, rows) if c is not None]
            return min(found) if found else None

        near, far = distance(twin), distance(mine)
        return near is not None and far is not None and near <= COLOR_NEAR and far - near >= COLOR_GAP

    def confirm_many(self, grid: np.ndarray, items, cache=None) -> dict[tuple[int, int], MoneyHit]:
        """Leituras do catálogo com arte identificada que o MoneyReader troca pelo
        gêmeo de fora, por (linha, coluna). `grid`: grade de referência; `cache`: PixelLRU entre capturas."""
        out = {}
        for item in items:
            if not item.art_read or item.name not in self.outside:
                continue
            region = cell_region(grid, item.row, item.col)
            key = pixel_key(region, "gêmeo", item.name) if cache is not None else None
            hit = cache.get(key, _MISSING) if cache is not None else _MISSING
            if hit is _MISSING:
                hit = self.confirm(region, item.name)
                if cache is not None:
                    cache.put(key, hit)
            if hit is not None:
                out[(item.row, item.col)] = hit
        return out
