"""Lista curta e NCC dos recortes de uma grade (UniqueArt), separados de footprint.py (decisão e preço).

Mesmas contas de antes: a classe e as constantes dela só mudaram de arquivo. footprint.py reexporta tudo.
- Lista curta: a cabeça ArcFace (sobre o MobileNetV2) aponta as TOP artes de único do mesmo tamanho do
  recorte; se o melhor NCC ficar abaixo de OPEN_BELOW, abre até WIDE candidatas.
- Evidência por pixel: NCC alinhado do recorte com o ícone de cada candidata (`unique_match`), com sockets,
  líquido de frasco, tooltip e texto mascarados; listas e 2ª evidência do ensemble.
"""

import cv2
import numpy as np

from .dimmed import brighten, grey_art, is_dark, is_dimmed, is_grey
from .pixel_cache import PixelLRU, pixel_key
from .segmenter import COLS, ROWS, Footprint
from .unique_match import TOOLTIP_COVER, ArtMatcher, Calibration, GreyMatcher, padded_crop, text_mask, tooltip_mask
from .unique_ensemble import FUSED_MIN
from .unique_prototypes import extend_head

TOP = 3
WIDE = 6  # cascata: abre até WIDE candidatas quando o melhor NCC < OPEN_BELOW (Doedre's Tenure vem em 5º)
OPEN_BELOW = 0.75
_UNIQUE_MIN = Calibration.load().unique_min  # o mesmo limite de footprint.UNIQUE_MIN (NCC de único)
CASCADE_MIN_CELLS = 1  # a cascata vale para itens com pelo menos esse número de células
# A cascata só abre se a ArcFace não descarta o único: no gabarito, os únicos que passam
# por ela têm margem ~−0,02 e os itens comuns que a disparavam, mediana −0,22.
CASCADE_MARGIN = -0.1
# Portão para item comum: com a ArcFace muito segura de que é item comum (melhor
# arte de único − melhor arte comum < SKIP_MARGIN), o NCC nem roda. No gabarito o
# único real de menor margem tem −0,083; −0,3 pula ~2/3 dos itens comuns.
SKIP_MARGIN = -0.3
RECALL_BLOCKED = 0.01  # fração da região mascarada (sockets) que abre a lista do ensemble
# A lista do ensemble pelos sockets só abre com a mesma regra da cascata (S3/velocidade r4): melhor NCC abaixo de
# OPEN_BELOW e a ArcFace sem descartar o único (margem >= CASCADE_MARGIN). Na amostra de medição (500 aberturas, ~11 NCC cada),
# as 4 que trocaram o vencedor partiam de NCC <= 0,41 e margem >= −0,01; nos nativos, metade das aberturas era
# de único já confirmado (NCC 0,79–0,99) e nenhuma mudou nada.
ENSEMBLE_GATED = True  # liga as duas regras de abertura do ensemble (sockets e cascata) da r4
# Limites dos caches entre capturas (entradas): ~5 KB por característica da CNN.
FEATURE_CACHE_SIZE, SCORED_CACHE_SIZE, FUSED_CACHE_SIZE = 2048, 2048, 1024
# Cascata pelo ensemble sem sockets (em um teste, Dream Fragments vinha em 16º no app, 6º no
# ensemble): com o melhor NCC < OPEN_BELOW, as 6 primeiras do ensemble, exigindo NCC alto.
ENSEMBLE_CASCADE, ENSEMBLE_CASCADE_MIN = 6, 0.78
# A cascata pelo ensemble só abre com margem da ArcFace >= ENSEMBLE_CASCADE_MARGIN (S3/velocidade r4). Na amostra de medição ela
# abria ~5 vezes por captura (6 NCC cada, ~30% do NCC) e acertou uma vez, com margem −0,17; abaixo de −0,2 ficam
# ~1/3 das aberturas nativas.
ENSEMBLE_CASCADE_MARGIN = -0.2
# Tooltip: cobertura entre 2% e 50% da peça e margem >= −0,05;
# o NCC roda com o tooltip mascarado nas 6 do app + 15 do ensemble.
TOOLTIP_MARGIN = -0.05
# Texto por cima na pré-seleção (S3/únicos): o recorte coberto por texto/tooltip vai à CNN também
# com a máscara preenchida pelos vizinhos (inpaint, FILL_RADIUS). Essa vista dá a margem do 2º
# passo do contorno (margin) e pode abrir a regra do tooltip, mas aí só vale arte com NCC alto
# (ENSEMBLE_CASCADE_MIN, a mesma exigência da cascata pelo ensemble); a lista curta, os portões
# SKIP/CASCADE e o ensemble seguem com o recorte cru, e a 2ª evidência fica com a melhor das duas
# vistas. Na amostra de medição, a caixa "ALT Inspect" escondia o Dusk Vigil (margem crua −0,12, preenchida
# +0,06; NCC 0,90). Preencher a 2ª evidência sozinha derrubava únicos muito cobertos (Stone of
# Lazhwar e The Unborn Lich em uma amostra de medição); abrir o tooltip sem NCC alto lia a ponta de um item 3x1
# como Prized Pain (0,70, na amostra de medição). Sem texto na grade (capturas nativas), nada muda.
FILL_RADIUS = 3
# Peça escura e sem cor (_grey_scores). Nas 333 peças esmaecidas, recusadas e sem cor dos conjuntos de
# desenvolvimento (nas amostras de medição; 2026-11-27), o NCC em cinza de TODAS as artes do tamanho deu 4
# únicos de verdade com 0,73–0,85 (The Adorned, Ryslatha's Coil, Maligaro's Virtuosity e Hyrri's Ire, conferidos
# na imagem; a segunda arte fica 0,3 ou mais abaixo) e, no resto, no máximo 0,69 (uma runa esmaecida pelo filtro
# de busca, como Ngamahu's Chosen, a arte que mais aparece nos falsos).
GREY_TOP, GREY_MIN, GREY_LEAD = 4, 0.72, 0.15


class UniqueArt:
    """Lista curta (cabeça ArcFace) + NCC alinhado, para recortes de uma grade."""

    def __init__(self, embedder, head, matcher: ArtMatcher, ensemble=None) -> None:
        self.embedder, self.head, self.matcher = embedder, head, matcher
        self.ensemble = ensemble  # cabeças do ensemble (unique_ensemble): lista ampliada e 2ª evidência
        self.unique = np.asarray(head.kinds) == "unique"
        self.trained = len(head.icons)  # artes do treino; as seguintes são protótipos (unique_prototypes)
        # Por grade: lista curta e NCC de cada retângulo já avaliado (o contorno guiado
        # pela arte e a identificação pedem os mesmos retângulos; a CNN roda uma vez só).
        self._grid = None
        self._ranked: dict[Footprint, list[int]] = {}
        self._first: dict[Footprint, int] = {}  # quantas da lista entram no 1º NCC (TOP + protótipos)
        self._margin: dict[Footprint, float] = {}
        self._ensemble: dict[Footprint, np.ndarray] = {}
        self._filled: dict[Footprint, tuple[np.ndarray, np.ndarray]] = {}  # coberto: (recorte, características)
        self._fill_margin: dict[Footprint, float] = {}  # coberto: margem da vista preenchida
        self._tooltip: np.ndarray | None = None
        self._tooltip_u8: np.ndarray | None = None
        # Entre capturas (pixel_cache): características da CNN, lista do NCC e 2ª evidência,
        # guardadas pela impressão digital exatamente dos pixels de que cada uma depende.
        self._feature_cache = PixelLRU(FEATURE_CACHE_SIZE)
        self._scored_cache = PixelLRU(SCORED_CACHE_SIZE)
        self._fused_cache = PixelLRU(FUSED_CACHE_SIZE)
        self._scored: dict[Footprint, list[tuple[float, int]]] = {}
        self._grey: GreyMatcher | None = None  # ícones em cinza, só para a peça sem cor (_grey_scores)

    def extend(self, protos) -> None:
        """Artes de único sem classe no treino (unique_prototypes), acrescentadas no fim: os
        índices antigos não mudam. Chamar entre capturas, nunca durante uma."""
        start = len(self.head.icons)
        head = extend_head(self.head, protos)
        if protos.arts:
            self.matcher.files = list(self.matcher.files) + [a.path for a in protos.arts]
            self.matcher.sizes = head.sizes
            if self.ensemble is not None and protos.ensemble is not None:
                self.ensemble.extend(protos.ensemble, [a.names[0] for a in protos.arts],
                                     np.array([a.size for a in protos.arts]), [a.path for a in protos.arts],
                                     list(range(start, start + len(protos.arts))))
        self.head, self.unique = head, np.asarray(head.kinds) == "unique"
        self._grid = None
        self._scored_cache.clear()  # as listas dependem das artes conhecidas; as características não
        self._fused_cache.clear()

    def _for(self, grid: np.ndarray) -> None:
        if self._grid is not grid:
            self._grid, self._ranked, self._margin, self._scored, self._first = grid, {}, {}, {}, {}
            self._ensemble, self._tooltip, self._tooltip_u8, self._filled = {}, None, None, {}
            self._fill_margin = {}

    def shortlists(self, grid: np.ndarray, found: list[Footprint], embedder=None) -> list[list[int]]:
        """Para cada retângulo, as artes de único do mesmo tamanho, da mais parecida (até
        WIDE). Os que ainda não foram vistos nesta grade vão juntos numa chamada da CNN
        (`embedder`: outra sessão da CNN, como a de 1 thread do caminho paralelo)."""
        self._for(grid)
        new = list(dict.fromkeys(f for f in found if f not in self._ranked))
        if new:
            crops = [self._crop(grid, f) for f in new]
            filled = {i: self._fill(grid, f, crops[i]) for i, f in enumerate(new)}
            filled = {i: c for i, c in filled.items() if c is not None}
            views = crops + [filled[i] for i in filled]  # recortes crus e, dos cobertos, os preenchidos
            sizes = [(f.width, f.height) for f in new] + [(new[i].width, new[i].height) for i in filled]
            keys = [pixel_key(crop, w, h) for crop, (w, h) in zip(views, sizes)]
            cached = [self._feature_cache.get(key) for key in keys]
            missing = [i for i, value in enumerate(cached) if value is None]
            if missing:
                for i, value in zip(missing, (embedder or self.embedder).embed([views[i] for i in missing])):
                    cached[i] = value
                    self._feature_cache.put(keys[i], value)
            features = np.stack(cached[:len(new)])
            if self.ensemble is not None:
                self._ensemble.update(zip(new, features))  # cabeças do ensemble: só sob demanda (_ens)
            for f, row in zip(new, self.head.similarities(features)):
                ok = self._same_size(f)
                self._ranked[f], self._first[f] = self._rank(row, ok)
                self._margin[f] = self._head_margin(f, row)
            if filled:
                views = np.stack(cached[len(new):])
                for i, view, row in zip(filled, views, self.head.similarities(views)):
                    self._filled[new[i]] = (filled[i], view)
                    self._fill_margin[new[i]] = self._head_margin(new[i], row)
        return [self._ranked[f] for f in found]

    def _same_size(self, f: Footprint) -> np.ndarray:
        return self.unique & (self.head.sizes == (f.width, f.height)).all(axis=1)

    def _head_margin(self, f: Footprint, row: np.ndarray) -> float:
        size = (self.head.sizes == (f.width, f.height)).all(axis=1)
        return float(np.where(size & self.unique, row, -9.0).max() - np.where(size & ~self.unique, row, -9.0).max())

    @staticmethod
    def _crop(grid: np.ndarray, f: Footprint) -> np.ndarray:
        cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
        return grid[round(f.row * ch):round((f.row + f.height) * ch), round(f.col * cw):round((f.col + f.width) * cw)]

    def _fill(self, grid: np.ndarray, f: Footprint, crop: np.ndarray) -> np.ndarray | None:
        """O recorte com o texto e o tooltip por cima preenchidos pelos vizinhos; None sem cobertura."""
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        covered = self._crop(self._tooltip, f)
        if not covered.any():
            return None
        return cv2.inpaint(np.ascontiguousarray(crop), covered.astype(np.uint8), FILL_RADIUS, cv2.INPAINT_TELEA)

    def margin(self, f: Footprint) -> float:
        """Melhor único − melhor comum do mesmo tamanho (cabeça), do retângulo já na lista curta;
        com texto por cima, a da vista preenchida (FILL_RADIUS)."""
        return self._fill_margin.get(f, self._margin[f])

    def occluded(self, grid: np.ndarray, f: Footprint) -> float:
        """Fração do retângulo coberta por texto ou caixa de tooltip (a mesma máscara do NCC)."""
        self._for(grid)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
        return float(self._tooltip[round(f.row * ch):round((f.row + f.height) * ch),
                                   round(f.col * cw):round((f.col + f.width) * cw)].mean())

    def _rank(self, row: np.ndarray, ok: np.ndarray) -> tuple[list[int], int]:
        """Lista curta: as artes do treino na ordem de sempre; um protótipo só ACRESCENTA, no
        corte em que ficaria (TOP ou WIDE), sem tirar nenhuma arte do treino da lista."""
        trained = ok.copy()
        trained[self.trained:] = False
        base = [int(k) for k in np.argsort(-np.where(trained, row, -9.0))[:WIDE] if trained[k]]
        if not ok[self.trained:].any():
            return base, min(TOP, len(base))
        overall = [int(k) for k in np.argsort(-np.where(ok, row, -9.0))[:WIDE] if ok[k]]
        new_top = [k for k in overall[:TOP] if k >= self.trained]
        new_wide = [k for k in overall[TOP:] if k >= self.trained]
        return base[:TOP] + new_top + base[TOP:] + new_wide, min(TOP, len(base)) + len(new_top)

    def best(self, grid: np.ndarray, f: Footprint) -> list[tuple[float, int]]:
        """(NCC, arte) das candidatas avaliadas, do maior para o menor; cascata top→wide."""
        self._for(grid)
        if f not in self._scored:
            key = self._scored_key(grid, f)
            cached = self._scored_cache.get(key)
            if cached is not None:
                self._scored[f] = cached
                return cached
            ranked = self.shortlists(grid, [f])[0]
            scored = []
            if ranked and self._margin[f] >= SKIP_MARGIN:
                region = self.matcher.region(grid, f)
                first = self._first[f]
                scored = sorted(((self.matcher.ncc(region, k), k) for k in ranked[:first]), reverse=True)
                if (scored[0][0] < OPEN_BELOW and len(ranked) > first and f.width * f.height >= CASCADE_MIN_CELLS
                        and self._margin[f] >= CASCADE_MARGIN):
                    scored = sorted(scored + [(self.matcher.ncc(region, k), k) for k in ranked[first:]], reverse=True)
                if self.ensemble is not None:
                    scored = self._ensemble_lists(grid, f, ranked, region, scored)
                scored = self._dimmed_scores(grid, f, scored)
            self._scored[f] = scored
            self._scored_cache.put(key, scored)
        return self._scored[f]

    def confirm_covered(self, grid: np.ndarray, f: Footprint, floor: float, lead: float) -> bool:
        """Hipótese de contorno que a CNN descarta (hypotheses.COVERED_LEAD): NCC de todas as artes da lista curta,
        sem o portão SKIP_MARGIN. Confirma se a melhor passa de `floor` com `lead` sobre a melhor arte de outro
        nome; só então a lista fica valendo para o retângulo (a identificação lê a mesma)."""
        self._for(grid)
        ranked = self.shortlists(grid, [f])[0]
        if not ranked:
            return False
        region = self.matcher.region(grid, f)
        scored = sorted(((self.matcher.ncc(region, k), k) for k in ranked), reverse=True)
        names = set(self.head.names[scored[0][1]])
        rival = max((v for v, k in scored[1:] if not names & set(self.head.names[k])), default=-1.0)
        if scored[0][0] < floor or scored[0][0] - rival < lead:
            return False
        self._scored[f] = scored  # só nesta grade: o cache entre capturas é por pixels e não sabe da hipótese
        return True

    def _dimmed_scores(self, grid: np.ndarray, f: Footprint, scored: list[tuple[float, int]]) -> list[tuple[float, int]]:
        """Peça esmaecida pelo filtro de busca (dimmed.py) que não passa no NCC de único: as mesmas candidatas
        na região com o brilho de volta, vale a melhor nota de cada arte (numa amostra de desenvolvimento: Temporalis 0,65 e
        Hyrri's Ire 0,66 na arte escura). Só nas peças que seriam recusadas: sem custo nas outras."""
        if not scored or scored[0][0] >= _UNIQUE_MIN:
            return scored
        crop = self._crop(grid, f)
        ref, extra, keep = crop, None, None
        if not is_dimmed(crop):
            # Tooltip por cima (amostra de medição: Atziri's Disdain com a caixa ALT/SHIFT em 35% da peça): os pixels claros da
            # caixa escondem que a peça está escura. Mede só a parte fora da máscara de texto e tooltip; aí vale
            # só o NCC em cinza, com a parte coberta fora da conta.
            ref = self._uncovered(grid, f, crop)
            if ref is None or not is_dark(ref):
                return scored
            extra, keep = self._tooltip, ~self._crop(self._tooltip, f)
        pad = self.matcher.cal.pad
        cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
        y0, y1 = max(0, round(f.row * ch) - pad), min(grid.shape[0], round((f.row + f.height) * ch) + pad)
        x0, x1 = max(0, round(f.col * cw) - pad), min(grid.shape[1], round((f.col + f.width) * cw) + pad)
        bright = grid.copy()
        bright[y0:y1, x0:x1] = brighten(grid[y0:y1, x0:x1], ref)
        if extra is None:
            region = self.matcher.region(bright, f)
            best = {k: v for v, k in scored}
            for _, k in scored:
                best[k] = max(best[k], self.matcher.ncc(region, k))
            scored = sorted(((v, k) for k, v in best.items()), reverse=True)
        if scored[0][0] < _UNIQUE_MIN and (is_grey(self._crop(bright, f)) if keep is None else grey_art(crop, keep)):
            scored = self._grey_scores(bright, f, scored, extra)
        return scored

    def _uncovered(self, grid: np.ndarray, f: Footprint, crop: np.ndarray) -> np.ndarray | None:
        """O recorte com a parte coberta por texto ou tooltip trocada pela mediana do resto; None se a cobertura
        fica fora de TOOLTIP_COVER (a mesma faixa da regra do tooltip: sem cobertura, ou coberta demais)."""
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        covered = self._crop(self._tooltip, f)
        if not TOOLTIP_COVER[0] <= float(covered.mean()) <= TOOLTIP_COVER[1]:
            return None
        ref = crop.copy()
        ref[covered] = np.median(crop[~covered], axis=0)
        return ref

    def _grey_scores(self, bright: np.ndarray, f: Footprint, scored: list[tuple[float, int]],
                     extra: np.ndarray | None = None) -> list[tuple[float, int]]:
        """Peça escura e sem cor (dimmed.is_grey) que continua recusada: o jogo desenha a arte em cinza, o NCC em
        cor contra o ícone colorido cai (amostra de medição: The Adorned 0,37 e Ryslatha's Coil 0,61) e a CNN, treinada em cor,
        tira a arte da lista curta (The Adorned em 8º de 100). O NCC contra o ícone em cinza separa sozinho, sem a
        CNN: as GREY_TOP artes do tamanho mais parecidas numa triagem grossa (GreyMatcher.shortlist), e só vale a
        primeira se passa de GREY_MIN com GREY_LEAD de folga sobre a melhor arte de OUTRO nome (a segunda arte do
        mesmo único não é rival: Atziri's Disdain tem duas). `extra`: máscara de tooltip fora da conta."""
        if self._grey is None:
            self._grey = GreyMatcher(self.matcher)
        region = self._grey.region(bright, f, extra)
        grey = sorted(((self._grey.ncc(region, k), k)
                       for k in self._grey.shortlist(region, np.flatnonzero(self._same_size(f)), GREY_TOP)), reverse=True)
        if not grey or grey[0][0] < GREY_MIN:
            return scored
        names = set(self.head.names[grey[0][1]])
        rival = max((v for v, k in grey[1:] if not names & set(self.head.names[k])), default=-1.0)
        if grey[0][0] - rival < GREY_LEAD:
            return scored
        best = {k: v for v, k in scored}
        best[grey[0][1]] = max(best.get(grey[0][1], -1.0), grey[0][0])
        return sorted(((v, k) for k, v in best.items()), reverse=True)

    def _scored_key(self, grid: np.ndarray, f: Footprint) -> bytes:
        """Pixels de que a lista do NCC depende: o recorte com a folga do NCC (sockets e
        bordas vizinhas) e, com o ensemble, a máscara de tooltip nessa mesma área."""
        pad = self.matcher.cal.pad
        tip = None
        if self.ensemble is not None:
            tip = padded_crop(self.occlusion_mask(grid), f, pad)
        return pixel_key(padded_crop(grid, f, pad), tip, f.width, f.height)

    def occlusion_mask(self, grid: np.ndarray) -> np.ndarray:
        """Máscara 0/1 de texto e tooltip, reaproveitada na mesma grade."""
        self._for(grid)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        if self._tooltip_u8 is None:
            self._tooltip_u8 = self._tooltip.astype(np.uint8)
        return self._tooltip_u8

    @staticmethod
    def _occlusion(grid: np.ndarray) -> np.ndarray:
        """O que está por cima dos itens e sai do NCC: caixas de tooltip e linhas de texto."""
        return tooltip_mask(grid) | text_mask(grid)

    def _ensemble_lists(self, grid, f, ranked, region, scored):
        """Regras que usam a lista do ensemble (tooltip, sockets e cascata)."""
        size = (f.width, f.height)
        if self._tooltip is None:
            self._tooltip = self._occlusion(grid)
        if self._tooltip.any():
            cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
            cover = float(self._tooltip[round(f.row * ch):round((f.row + f.height) * ch),
                                        round(f.col * cw):round((f.col + f.width) * cw)].mean())
            raw = self._margin[f] >= TOOLTIP_MARGIN
            if TOOLTIP_COVER[0] <= cover <= TOOLTIP_COVER[1] and (raw or self.margin(f) >= TOOLTIP_MARGIN):
                masked = self.matcher.region(grid, f, self._tooltip)
                cands = list(dict.fromkeys(ranked + self.ensemble.recall_candidates(self._ens(f), size)))
                out = sorted(((self.matcher.ncc(masked, k), k) for k in cands), reverse=True)
                if raw or out[0][0] >= ENSEMBLE_CASCADE_MIN:  # aberta só pela vista preenchida: NCC alto
                    return out
        seen = {k for _, k in scored}
        if region.blocked.mean() > RECALL_BLOCKED:
            if ENSEMBLE_GATED and (scored[0][0] >= OPEN_BELOW or self._margin[f] < CASCADE_MARGIN):
                return scored  # já confirmado, ou a ArcFace descarta o único: a lista não abre
            # sockets/runas cobrem parte da arte: a lista do ensemble acerta mais aqui
            extra = [k for k in self.ensemble.recall_candidates(self._ens(f), size) if k not in seen]
            return sorted(scored + [(self.matcher.ncc(region, k), k) for k in extra], reverse=True)
        if scored[0][0] < OPEN_BELOW and (not ENSEMBLE_GATED or self._margin[f] >= ENSEMBLE_CASCADE_MARGIN):
            extra = [k for k in self.ensemble.recall_candidates(self._ens(f), size, ENSEMBLE_CASCADE) if k not in seen]
            found = [(v, k) for v, k in ((self.matcher.ncc(region, k), k) for k in extra) if v >= ENSEMBLE_CASCADE_MIN]
            return sorted(scored + found, reverse=True)
        return scored

    def fused(self, grid: np.ndarray, f: Footprint) -> float | None:
        """Pontuação fundida do ensemble (segunda evidência); None sem o ensemble."""
        if self.ensemble is None:
            return None
        self.shortlists(grid, [f])
        crop = self._crop(grid, f)
        filled = self._filled.get(f)
        key = pixel_key(crop, None if filled is None else filled[0], f.width, f.height)
        value = self._fused_cache.get(key)
        if value is None:
            value = self.ensemble.fused(self._ens(f), crop, (f.width, f.height))
            if filled is not None:  # texto por cima: vale a melhor das duas vistas
                sims = self.ensemble.similarities(filled[1][None])[0]
                value = max(value, self.ensemble.fused(sims, filled[0], (f.width, f.height)))
            if value <= FUSED_MIN and is_dimmed(crop):
                # Único esmaecido pelo filtro de busca (dimmed.py): a 2ª evidência não reconhecia a arte escura
                # (amostra de medição: Temporalis 2x3; The Everlasting Gaze). A vista clara só é calculada (uma
                # chamada da CNN) quando a escura seria recusada.
                bright = brighten(crop)
                sims = self.ensemble.similarities(self.embedder.embed([bright])[0][None])[0]
                value = max(value, self.ensemble.fused(sims, bright, (f.width, f.height)))
            self._fused_cache.put(key, value)
        return value

    def _ens(self, f: Footprint) -> np.ndarray:
        """Similaridades do ensemble para o retângulo (calculadas na primeira vez que alguém pede)."""
        value = self._ensemble[f]
        if value.shape[-1] != len(self.ensemble.meta):
            value = self._ensemble[f] = self.ensemble.similarities(value[None])[0]
        return value

    def scores(self, grid: np.ndarray, footprints: list[Footprint], also: list[Footprint] = ()) -> list[float]:
        """NCC da melhor arte de único de cada retângulo. `also`: retângulos que serão
        pedidos depois, embutidos na mesma chamada da CNN."""
        self.shortlists(grid, list(footprints) + list(also))
        return [(self.best(grid, f) or [(-1.0, -1)])[0][0] for f in footprints]
