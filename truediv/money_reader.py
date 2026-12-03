"""Leitor monetário ampliado (determinístico, sem ML), em cascata depois do leitor de moedas.

Lê só as células 1x1 que o leitor de moedas do app não reconheceu e que não viraram
único: tábuas, waystones (por tier) e os demais monetários 1x1 do RePoE PoE 2.
Na medição com o gabarito nativo: monetárias 69/69, 0 falsos (equipamento,
dúvidas, gemas e únicos), 12–16 ms por célula (tools/unique_experiment/exp_money/).

Cada célula é comparada por NCC com dois grupos de artes:
  monetário = catálogo do app + monetários 1x1 do RePoE (waystones, tábuas, ...)
  outro     = equipamento 1x1 (anéis, amuletos, frascos utilitários, jewels) e únicos 1x1
É monetária se passa o piso de NCC e tem folga sobre a melhor arte do outro grupo.
Dois estágios: triagem em 24x24 contra o catálogo inteiro (uma multiplicação de
matrizes, NCC mascarado pela alfa do ícone, com desfoque antes de reduzir) e NCC
alinhado em resolução cheia (±2 px) nas melhores. Os cantos com
número (pilha; usos da tábua / tier) ficam fora da comparação.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .cell_cover import KEY_SCORE_MAX, flat_cell, overlay_only, tinted_cell
from .contracts import WAYSTONE_LEVEL_PENDING
from .image_file import read_image
from .money_mask import FLAT_SPREAD, visible_scores
from .money_variants import SAME_ART, TwinTieBreaker, VariantResolver, outline_thumb_rgba, thumb_rgba
from . import quote_age
from .quote_age import AgedPrices
from .roman import read_level
from .unique_match import TOOLTIP_COVER
from .dimmed import DIM_COARSE_MIN, brighten, is_dimmed, numeral
from .segmenter import COLS, ROWS

SCALE = 1.076  # 1x1: px de arte por célula / 47 px do ícone (medido nas capturas nativas)
COARSE = 24
BLUR = 2.5  # sigma (px nativos) do desfoque antes da triagem: a arte pode vir ~2 px fora do centro
PAD = 2  # px nativos de folga em volta da célula (deslocamento de ±2 px)
TOP = 8  # candidatas da triagem que vão para o NCC fino (mais 6 de cada grupo)
MONEY_MIN = 0.6
# Folga contra equipamento: falsos até 0,074 no desenvolvimento e acertos a partir
# de 0,23 no catálogo renderizado.
MONEY_EQUIPMENT_LEAD = 0.10
WAYSTONE = re.compile(r"^Waystone \(Tier (\d+)\)$")
GEM_VETO, GEM_VETO_MARGIN = 0.80, 0.05  # gema real: 0,89–0,93; único/moeda real com gema: <= 0,67
TWIN_MAIN_TIE = 0.005  # empate do NCC principal entre gêmeos (ver _main_tie)
WAYSTONE_TIE = 0.05
WAYSTONE_MIN = 0.45  # segunda chance com arte do próprio tier e a mesma folga contra equipamento
POE1_CLASSES = {"AtlasUpgradeItem", "Incubator", "DelveSocketableCurrency", "DelveStackableSocketableCurrency",
                "IncursionItem", "UniqueFragment", "GiftBox", "Microtransaction", "UncutSupportGem_OLD"}
POE1_ART = ("/Currency/Delve/", "/Currency/Strongholds/", "/Currency/Vial")  # fósseis/ressonadores, Atlas, vials


def _poe1_legacy(base) -> bool:
    """Item do PoE 1 que o RePoE do PoE 2 ainda lista: classe legada ou arte de pasta do PoE 1."""
    url = str(getattr(base, "icon_url", ""))
    return base.item_class in POE1_CLASSES or any(part in url for part in POE1_ART)


EQUIPMENT_CLASSES = {"Ring", "Amulet", "UtilityFlask", "Jewel"}
# Classes do RePoE que nunca vão para o inventário de um jogador do PoE 2 atual.
SKIP_CLASSES = {"HeistContract", "HeistBlueprint", "HeistEquipmentReward", "PinnacleKey_OLD",
                "UncutSkillGem_OLD", "UncutReservationGem_OLD", "ArchnemesisMod", "DivinationCard",
                "IncursionArm", "IncursionLeg", "InstanceLocalItem", "MemoryLine"}


@dataclass(frozen=True)
class Art:
    name: str
    money: bool  # False: equipamento, único ou gema (só servem para não confundir)
    kind: str  # Currency, Tablet, Waystone, Ring, Unique...
    path: Path
    item_id: str | None = None  # id do catálogo do app, quando houver


@dataclass(frozen=True)
class MoneyHit:
    art: Art
    score: float  # NCC da melhor arte monetária
    other: float  # NCC da melhor arte não monetária
    gem: float = -1.0  # NCC da melhor gema (veto de gema no teste de único)
    tier_checked: bool = False  # numeral corroborado pelo NCC da arte da waystone local

    @property
    def passes_art_floor(self) -> bool:
        return self.score > MONEY_MIN or (self.tier_checked and self.score >= WAYSTONE_MIN)

    @property
    def level_pending(self) -> bool:
        return self.art.name == WAYSTONE_LEVEL_PENDING


def money_arts(currency_items, bases=None, uniques=None, extra: list[Art] = (), official: list[Art] | None = None) -> list[Art]:
    """Catálogo do leitor: UM ícone por nome monetário, o oficial do trade (money_catalog)
    quando existe; moedas do app, artes extras do feed, 1x1 do RePoE e únicos 1x1 completam.

    `official=None` lê o cache oficial ao lado do cache das bases (sem cache: lista vazia,
    e o catálogo fica como antes). Gemas que têm versão monetária oficial (Lineage, Uncut)
    não entram como gema não monetária: nunca vetam a si mesmas."""
    if official is None:
        official = _cached_official(bases)
    if not any(a.kind == "Gem" for a in extra):
        # gemas de habilidade/suporte/meta como NÃO monetárias (concorrentes): o engine já as
        # passa em `extra`; os outros chamadores (medidas, ferramentas) ganham o mesmo catálogo
        extra = list(extra) + _cached_gems(bases)
    arts = [Art(i.name, True, i.category, i.icon_path, i.id) for i in currency_items if i.icon_path.exists()]
    arts += list(extra)
    if bases is not None:
        for b in list(bases.items.values()):
            if (b.width, b.height) != (1, 1) or b.item_class in SKIP_CLASSES:
                continue
            path = bases.icon_path(b)
            if not path.exists():
                continue
            if b.item_class in EQUIPMENT_CLASSES:
                arts.append(Art(b.name, False, b.item_class, path))
            elif not b.is_equipment and not _poe1_legacy(b):
                # o RePoE do PoE 2 ainda traz itens do PoE 1 (watchstones, voidstones, fósseis,
                # Vial of the Ritual...): só serviam de alvo para falso (prova cega: Cobalt
                # Watchstone em célula vazia)
                kind = {"Map": "Waystone", "TowerAugmentation": "Tablet"}.get(b.item_class, b.item_class)
                arts.append(Art(b.name, True, kind, path))
    if uniques is not None:
        for u in list(uniques.items.values()):
            path = uniques.icon_path(u)
            if (u.width, u.height) == (1, 1) and path.exists():
                arts.append(Art(u.name, False, "Unique", path))
    if official:
        ids = {a.name: a.item_id for a in arts if a.money and a.item_id}
        names = {a.name for a in official}
        stems = {a.name.split(":")[0] for a in official if ":" in a.name}  # "Zarokh's Reliquary Key: X"
        # monetário com o mesmo nome do oficial = o mesmo item: a deduplicação visual abaixo
        # tira a mesma arte e mantém uma arte OUTRA (waystone novo); gema não monetária com
        # nome oficial sai (Lineage nunca veta a si mesma)
        arts = [Art(a.name, True, a.kind, a.path, ids.get(a.name) or a.item_id) for a in official] + [
            a for a in arts if a.name not in stems and not (not a.money and a.name in names)]
    arts = [a for a in arts if not a.name.startswith("[DNT")]
    repeated = {k for k, n in Counter((a.name, a.money) for a in arts).items() if n > 1}
    kept: dict[tuple[str, bool], list[np.ndarray]] = {}
    out = []
    for a in arts:
        key = (a.name, a.money)
        if key not in repeated:
            out.append(a)
            continue
        # mesmo nome em várias fontes: fica a primeira (oficial) e as artes OUTRAS do mesmo
        # item (ex.: waystone de arte antiga e nova); a mesma arte repetida sai
        img = _rgba(a.path)
        t = thumb_rgba(img) if img is not None else None
        if t is None or any(float(t @ k) >= SAME_ART for k in kept.get(key, [])):
            continue
        kept.setdefault(key, []).append(t)
        out.append(a)
    return out


def _cached_gems(bases) -> list[Art]:
    directory = getattr(bases, "directory", None)
    if directory is None:
        return []
    from .gem_arts import GemArtLibrary  # import tardio: gem_arts importa Art daqui

    return GemArtLibrary(Path(directory).parent.parent).arts()


def _cached_official(bases) -> list[Art]:
    directory = getattr(bases, "directory", None)
    if directory is None:
        return []
    from .money_catalog import OfficialMoneyCatalog  # import tardio: money_catalog importa Art daqui

    return OfficialMoneyCatalog(Path(directory).parent.parent).arts()


def exchange_id(name: str) -> str:
    """Id de troca do poe.ninja a partir do nome ("Vaal Siphoner" → "exchange:vaal-siphoner")."""
    return "exchange:" + re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


class MoneyPrices:
    """Cotações do feed por id (menor entre variantes, como as raridades das tábuas; corrompidos ficam de fora).
    `value` (para somar) só usa as que valem na hora da consulta (`quote_age`); `tie` (para desempatar a leitura)
    é a conta congelada na troca do snapshot: as que valiam naquele momento."""

    def __init__(self, payload: dict, names: dict[str, str] | None = None, now: datetime | None = None,
                 moment: Callable[[], datetime | None] | None = None) -> None:
        """`names`: id → nome do catálogo extra; agrega também por nome (raridades de
        uma tábua com ids diferentes ficam com o menor preço do tipo)."""
        names = names or {}
        self._ids, self._names = AgedPrices(now, moment), AgedPrices(now, moment)
        for row in payload.get("quotes", {}).values():
            item_id = row.get("item_id")
            if not isinstance(item_id, str) or row.get("corrupted"):
                continue
            self._ids.add(item_id, row.get("value_divine"), row.get("fetched_at"))
            if item_id in names:
                self._names.add(names[item_id], row.get("value_divine"), row.get("fetched_at"))
        cutoff = (now or quote_age.now()) - quote_age.MAX_QUOTE_AGE
        self._tie_ids, self._tie_names = self._ids.since(cutoff), self._names.since(cutoff)

    def value(self, art: Art) -> float:
        """Cotação da arte: pelo nome no catálogo extra, pelo id ou pelo nome no poe.ninja; 0 se não houver."""
        return self.quote(art) or 0.0

    def quote(self, art: Art) -> float | None:
        return self._find(art, self._names.valid, self._ids.valid)

    def tie(self, art: Art) -> float | None:
        """Valor para desempatar na leitura, congelado na troca do snapshot; None se não havia."""
        return self._find(art, self._tie_names.get, self._tie_ids.get)

    @staticmethod
    def _find(art: Art, by_name, by_id) -> float | None:
        found = by_name(art.name)
        if found is None and art.item_id:
            found = by_id(art.item_id)
        if found is None:
            found = by_id(exchange_id(art.name))
        return found


def corner_mask(h: int, w: int) -> np.ndarray:
    """True = pixel usado. Fora: canto superior esquerdo (pilha) e inferior direito (usos/tier)."""
    m = np.ones((h, w), bool)
    m[: round(h * 0.38), : round(w * 0.42)] = False
    m[round(h * 0.62):, round(w * 0.55):] = False
    return m


def _rgba(path: Path) -> np.ndarray | None:
    img = read_image(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
    return img


def _ncc(dot: np.ndarray, total: np.ndarray, squares: np.ndarray, n: np.ndarray) -> np.ndarray:
    """NCC fino de cada janela x modelo, máximo sobre as janelas. Janela sem variância (célula
    lisa, vazia) dá 0: antes a divisão por ~1e-6 explodia (NCC 48) e qualquer arte passava."""
    spread = np.sqrt(np.maximum(squares - total * total / n, 0))
    ncc = np.where(spread > FLAT_SPREAD, dot / np.maximum(spread, 1e-6), 0.0)
    return ncc.max(axis=0)


def cell_region(grid: np.ndarray, row: int, col: int) -> np.ndarray:
    cw, ch = grid.shape[1] / COLS, grid.shape[0] / ROWS
    big = cv2.copyMakeBorder(grid, PAD, PAD, PAD, PAD, cv2.BORDER_REPLICATE)
    y0, x0 = round(row * ch), round(col * cw)
    return big[y0:y0 + round(ch) + 2 * PAD, x0:x0 + round(cw) + 2 * PAD]


class MoneyReader:
    def __init__(self, arts: list[Art], cell: float = 52.5, refine: bool = True) -> None:
        self.size = round(47 * SCALE * cell / 52.5)
        self.arts, fine_t, fine_m, weights, centred, norms = [], [], [], [], [], []
        self.rune_outlines: dict[Path, np.ndarray] = {}
        thumbs: dict[str, np.ndarray] = {}
        cm = corner_mask(COARSE, COARSE)
        fine_mask = corner_mask(self.size, self.size)
        for a in arts:
            rgba = _rgba(a.path)
            if rgba is None:
                continue
            if a.money:
                thumbs.setdefault(a.name, thumb_rgba(rgba))
                if refine and a.kind == "Runes" and a.path not in self.rune_outlines:
                    self.rune_outlines[a.path] = outline_thumb_rgba(rgba)
            resized = cv2.resize(rgba, (self.size, self.size), interpolation=cv2.INTER_AREA)
            t = resized.astype(np.float32)
            # NCC fino: modelo inteiro achatado, centrado e normalizado dentro da máscara
            m3 = np.repeat(((t[:, :, 3] > 160) & fine_mask)[:, :, None], 3, axis=2).ravel()
            tv = t[:, :, :3].ravel()
            tc = np.where(m3, tv - tv[m3].mean() if m3.any() else 0.0, 0.0).astype(np.float32)
            fine_t.append(tc / (np.linalg.norm(tc) + 1e-6))
            fine_m.append(m3)
            # triagem: NCC mascarado pela alfa do próprio ícone (o fundo não conta), em 24x24
            soft = cv2.GaussianBlur(resized, (0, 0), BLUR)
            small = cv2.resize(soft, (COARSE, COARSE), interpolation=cv2.INTER_AREA).astype(np.float32)
            w = ((small[:, :, 3] > 128) & cm)[:, :, None].repeat(3, axis=2).ravel().astype(np.float32)
            x = small[:, :, :3].ravel()
            tc = w * (x - (w * x).sum() / max(w.sum(), 1.0))
            weights.append(w)
            centred.append(tc)
            norms.append(np.linalg.norm(tc) + 1e-6)
            self.arts.append(a)
        width, fine = COARSE * COARSE * 3, self.size * self.size * 3
        self.w = np.stack(weights) if weights else np.zeros((0, width), np.float32)
        self.tc = np.stack(centred) if centred else np.zeros((0, width), np.float32)
        self.tnorm = np.array(norms)
        self.n = np.maximum(self.w.sum(axis=1), 1.0)
        self.fine_t = np.stack(fine_t) if fine_t else np.zeros((0, fine), np.float32)
        self.fine_m = np.stack(fine_m) if fine_m else np.zeros((0, fine), bool)
        self.fine_n = self.fine_m.sum(axis=1)
        self.is_money = np.array([a.money for a in self.arts], bool)
        self.is_gem = np.array([a.kind == "Gem" for a in self.arts], bool)
        self._gem_rows = np.flatnonzero(self.is_gem)
        self._money_by_name: dict[str, list[int]] = {}
        for k, a in enumerate(self.arts):
            if a.money:
                self._money_by_name.setdefault(a.name, []).append(k)
        money = [a for a in self.arts if a.money]
        self.by_name = {a.name: a for a in reversed(money)}  # a primeira (oficial) vence
        self.variants = VariantResolver([(a.name, a.path) for a in money], thumbs) if refine else None
        self.twins = TwinTieBreaker(money, thumbs) if refine else None
        self.waystone_idx: dict[int, list[int]] = {}
        for k, a in enumerate(self.arts):
            m = WAYSTONE.match(a.name) if a.money else None
            if m:
                self.waystone_idx.setdefault(int(m.group(1)), []).append(k)

    def _coarse(self, inners: list[np.ndarray]) -> np.ndarray:
        """NCC mascarado em 24x24 de cada célula contra o catálogo inteiro (multiplicações de matrizes)."""
        x = np.stack([cv2.resize(cv2.GaussianBlur(i, (0, 0), BLUR), (COARSE, COARSE), interpolation=cv2.INTER_AREA)
                      .astype(np.float32).ravel() for i in inners])
        sx, sxx = x @ self.w.T, (x * x) @ self.w.T
        var = np.maximum(sxx - sx * sx / self.n, 1e-6)
        return (x @ self.tc.T) / (self.tnorm * np.sqrt(var))

    def read_many(self, regions: list[np.ndarray]) -> list[MoneyHit | None]:
        """Várias células de uma vez (cell_region de cada). Célula esmaecida pelo filtro de busca
        (dimmed.py): lida também com o brilho de volta, e a segunda leitura vale quando acha monetário que
        a primeira não achou, o mesmo item com o romano à vista, ou nota maior. Célula lisa (sem arte) não é
        comparada, e a leitura monetária fraca de uma célula vazia com uma tecla de tooltip por cima não vale
        (cell_cover.py): saem None."""
        cells = [r[PAD:r.shape[0] - PAD, PAD:r.shape[1] - PAD] for r in regions]
        art = [i for i, cell in enumerate(cells) if not flat_cell(cell)]
        out: list[MoneyHit | None] = [None] * len(regions)
        for i, hit in zip(art, self._read_regions([regions[i] for i in art])):
            out[i] = hit
        family = self.variants.family if self.variants else {}
        dim = [i for i in art
               if (not self.is_money_hit(out[i]) or out[i].level_pending or out[i].art.name in family) and is_dimmed(cells[i])]
        if dim:
            bright = [brighten(regions[i], cells[i]) for i in dim]
            s = self.size
            coarse = self._coarse([b[(b.shape[0] - s) // 2:(b.shape[0] - s) // 2 + s,
                                     (b.shape[1] - s) // 2:(b.shape[1] - s) // 2 + s] for b in bright])
            # célula escura sem esmaecimento (pedaço de equipamento, item escuro) quase nunca parece um
            # monetário na triagem: o NCC fino (~3 ms por célula) só roda nas que parecem (dimmed.py)
            keep = [k for k, row in enumerate(coarse) if row[self.is_money].max() >= DIM_COARSE_MIN]
            hits = self._read_regions([bright[k] for k in keep], coarse[keep]) if keep else []
            for k, hit in zip(keep, hits):
                out[dim[k]] = self._prefer_bright(out[dim[k]], hit)
            for i in dim:  # o romano vale também sem o NCC fino da célula clara (triagem baixa)
                out[i] = self._numeral_dimmed(out[i], cells[i])
        for i in art:
            hit = out[i]
            if (hit is not None and hit.passes_art_floor and hit.other < hit.score < KEY_SCORE_MAX
                    and overlay_only(cells[i])):
                out[i] = None
        return out

    def _numeral_dimmed(self, hit: MoneyHit | None, cell: np.ndarray) -> MoneyHit | None:
        """Membro da família pelo romano da célula esmaecida com o brilho de volta (branco neutro)."""
        if not self.is_money_hit(hit) or not self.variants or hit.art.name not in self.variants.family:
            return hit
        members = self.variants.family[hit.art.name]
        name = members.get(numeral(cell, read_level, lambda c: read_level(c, dimmed=True))) or self.variants.resolve(hit.art.name, brighten(cell))
        art = self.by_name.get(name, hit.art)
        return MoneyHit(art, hit.score, hit.other, hit.gem) if art is not hit.art else hit

    def _prefer_bright(self, first: MoneyHit | None, bright: MoneyHit | None) -> MoneyHit | None:
        if not self.is_money_hit(bright):
            return first
        if self.is_money_hit(first) and first.art.kind == bright.art.kind == "Waystone":
            if first.level_pending != bright.level_pending:
                return bright if first.level_pending else first
        if not self.is_money_hit(first) or bright.score > first.score:
            return bright
        family = self.variants.family.get(first.art.name, {}) if self.variants else {}
        return bright if bright.art.name in family.values() else first

    def _read_regions(self, regions: list[np.ndarray], coarse: np.ndarray | None = None) -> list[MoneyHit | None]:
        """NCC fino nas candidatas da triagem: produto = X·t, soma = X·m, quadrados = (X∘X)·m,
        ncc = produto / desvio. `coarse`: a triagem já calculada (uma linha por região)."""
        if not regions or not self.is_money.any():
            return [None] * len(regions)
        s = self.size
        inners = [r[(r.shape[0] - s) // 2:(r.shape[0] - s) // 2 + s, (r.shape[1] - s) // 2:(r.shape[1] - s) // 2 + s]
                  for r in regions]
        out = []
        for region, c in zip(regions, self._coarse(inners) if coarse is None else coarse):
            cand = list(np.argsort(-c)[:TOP])
            cand += list(np.argsort(-np.where(self.is_money, c, -9))[:6])  # os dois grupos sempre chegam ao NCC fino
            cand += list(np.argsort(-np.where(~self.is_money, c, -9))[:6])
            if self.is_gem.any():  # as gemas mais parecidas sempre chegam ao NCC fino (veto de gema)
                cand += list(np.argsort(-np.where(self.is_gem, c, -9))[:4])
            ks = np.array(list(dict.fromkeys(int(k) for k in cand)))
            windows = sliding_window_view(region.astype(np.float32), (s, s, 3))[:, :, 0].reshape(-1, s * s * 3)
            m = self.fine_m[ks].T.astype(np.float32)
            dot, total, squares = windows @ self.fine_t[ks].T, windows @ m, (windows * windows) @ m
            ncc = _ncc(dot, total, squares, self.fine_n[ks])
            scores = dict(zip(ks.tolist(), ncc.tolist()))
            money = max((v, k) for k, v in scores.items() if self.is_money[k])
            other = max((v for k, v in scores.items() if not self.is_money[k]), default=-1.0)
            gem = max((v for k, v in scores.items() if self.is_gem[k]), default=-1.0)
            out.append(self._refine(MoneyHit(self.arts[money[1]], money[0], other, gem), region))
        return out

    def _refine(self, hit: MoneyHit, region: np.ndarray) -> MoneyHit:
        """Depois do NCC: gêmeos (emblema do canto), variante pelo algarismo romano e tier
        do waystone (money_variants); sem moeda, a segunda chance do waystone."""
        cell = region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD]
        if not self.is_money_hit(hit):
            return self._waystone_second_chance(hit, region, cell)
        art = self.twins.resolve(hit.art, region, self.size) if self.twins else hit.art
        if art is not hit.art and not self._main_tie(region, hit.art.name, art.name):
            art = hit.art  # a comparação principal separa os dois: o emblema não manda
        if self.variants:
            art = self.by_name.get(self.variants.resolve(art.name, cell), art)
        if self.waystone_idx and WAYSTONE.match(art.name):
            art = self._waystone_tier(art, hit.score, region, cell)
        return MoneyHit(art, hit.score, hit.other, hit.gem) if art is not hit.art else hit

    def _waystone_tier(self, art: Art, score: float, region: np.ndarray, cell: np.ndarray) -> Art:
        """O numeral desempata artes próximas. Sem numeral, só um empate entre tiers exige conferência."""
        level = read_level(cell)
        current = int(WAYSTONE.match(art.name).group(1))
        if level is None:
            rivals = [i for tier, indices in self.waystone_idx.items() if tier != current for i in indices]
            if rivals and self._fine(region, rivals) > score - WAYSTONE_TIE:
                return replace(art, name=WAYSTONE_LEVEL_PENDING, item_id=None)
        elif level != current and level in self.waystone_idx:
            if self._fine(region, self.waystone_idx[level]) >= score - WAYSTONE_TIE:
                return self.by_name.get(f"Waystone (Tier {level})", art)
        return art

    def _main_tie(self, region: np.ndarray, winner: str, rival: str) -> bool:
        """O desempate pelo emblema só vale quando o NCC principal (cantos mascarados) não
        distingue os gêmeos. Chaves de relicário: diferença <= 0,0014 (o emblema fica no
        canto mascarado). Omen of Bartering x Recombination (artes de fontes diferentes):
        0,018, e o principal acerta."""
        own = [k for k, a in enumerate(self.arts) if a.money and a.name == winner]
        other = [k for k, a in enumerate(self.arts) if a.money and a.name == rival]
        return bool(own and other) and self._fine(region, other) >= self._fine(region, own) - TWIN_MAIN_TIE

    def _waystone_second_chance(self, hit: MoneyHit, region: np.ndarray, cell: np.ndarray) -> MoneyHit:
        """Célula sem moeda com algarismo de tier no canto: compara direto com as artes daquele
        tier (antiga e nova). A arte com tentáculos fica em 0,49–0,60 em print pequeno/JPEG e às
        vezes nem chega ao NCC fino pela triagem. Exige WAYSTONE_MIN e a folga usual contra
        arte não monetária (gemas com algarismo ficam em 0,8–0,9)."""
        if not self.waystone_idx:
            return hit
        level = read_level(cell)
        if not level or level not in self.waystone_idx:
            return hit
        score, k = self._fine_best(region, self.waystone_idx[level])
        tier_hit = MoneyHit(self.arts[k], score, hit.other, hit.gem, tier_checked=True)
        return tier_hit if self.is_money_hit(tier_hit) else hit

    def read_covered_waystone(self, hit: MoneyHit, region: np.ndarray,
                              occlusion: Callable[[], np.ndarray]) -> MoneyHit:
        """Relê uma waystone parcialmente coberta, mantendo o piso e a folga contra outras artes."""
        cell = region[PAD:-PAD, PAD:-PAD]
        level = read_level(cell)
        rows = self.waystone_idx.get(level)
        if not rows or not tinted_cell(cell):
            return hit
        raw, _ = self._fine_best(region, rows)
        if raw < WAYSTONE_MIN or raw < hit.score or raw <= hit.other:
            return hit
        blocked = occlusion().astype(bool)
        covered = blocked[PAD:-PAD, PAD:-PAD]
        if not TOOLTIP_COVER[0] <= covered.mean() <= TOOLTIP_COVER[1]:
            return hit
        if read_level(np.where(covered[:, :, None], 0, cell)) != level:
            return hit
        scores = visible_scores(region, blocked, self.size, self.fine_t, self.fine_m)
        winner = rows[int(np.argmax(scores[rows]))]
        competitors = np.where(self.is_money, scores, -1.0)
        for family in self.waystone_idx.values():  # o numeral decide o tier dentro da família
            competitors[family] = -1.0
        score = float(scores[winner])
        if score < float(competitors.max()) + MONEY_EQUIPMENT_LEAD:
            return hit
        other = float(scores[~self.is_money].max(initial=-1.0))
        visible = MoneyHit(self.arts[winner], score, other, hit.gem)
        return visible if self.is_money_hit(visible) else hit

    def _fine(self, region: np.ndarray, ks: list[int]) -> float:
        """Melhor NCC fino da região contra as artes `ks` (mesma conta do read_many)."""
        return self._fine_best(region, ks)[0]

    def _fine_best(self, region: np.ndarray, ks: list[int]) -> tuple[float, int]:
        ncc = self.fine_scores(region, ks)
        i = int(np.argmax(ncc))
        return float(ncc[i]), int(ks[i])

    def fine_scores(self, region: np.ndarray, ks: list[int]) -> np.ndarray:
        """NCC fino da região contra cada arte `ks` (mesma conta do read_many), na ordem de `ks`."""
        s = self.size
        ks = np.array(ks)
        windows = sliding_window_view(region.astype(np.float32), (s, s, 3))[:, :, 0].reshape(-1, s * s * 3)
        m = self.fine_m[ks].T.astype(np.float32)
        dot, total, squares = windows @ self.fine_t[ks].T, windows @ m, (windows * windows) @ m
        return _ncc(dot, total, squares, self.fine_n[ks])

    def gem_beats(self, region: np.ndarray, name: str) -> bool:
        """Veto para a leitura do catálogo de moedas (que roda antes e não conhece gemas):
        True se uma gema de habilidade/suporte (não monetária) bate a célula claramente
        melhor que todas as artes com esse nome. Ex.: gema de suporte lida como runa."""
        return self.gem_beats_many([region], [name])[0]

    def gem_beats_many(self, regions: list[np.ndarray], names: list[str]) -> list[bool]:
        """gem_beats de várias células de uma vez (cell_region de cada + nome lido pelo
        catálogo). A triagem grossa roda só contra as artes de gema, numa multiplicação para
        todas as células; o NCC fino é o mesmo de antes. Resultado idêntico ao de uma por vez."""
        out = [False] * len(regions)
        if not regions or not self.is_gem.any():
            return out
        todo = [i for i, n in enumerate(names) if self._money_by_name.get(n)]
        if not todo:
            return out
        s = self.size
        inners = [regions[i][(regions[i].shape[0] - s) // 2:(regions[i].shape[0] - s) // 2 + s,
                             (regions[i].shape[1] - s) // 2:(regions[i].shape[1] - s) // 2 + s] for i in todo]
        coarse = self._coarse_rows(inners, self._gem_rows)
        for row, i in zip(coarse, todo):
            gems = [int(self._gem_rows[j]) for j in np.argsort(-row, kind="stable")[:6]]
            gem = self._fine(regions[i], gems)
            out[i] = gem >= GEM_VETO and gem > self._fine(regions[i], self._money_by_name[names[i]]) + GEM_VETO_MARGIN
        return out

    def _coarse_rows(self, inners: list[np.ndarray], rows: np.ndarray) -> np.ndarray:
        """_coarse restrita às artes `rows` (mesma conta, menos colunas)."""
        x = np.stack([cv2.resize(cv2.GaussianBlur(i, (0, 0), BLUR), (COARSE, COARSE), interpolation=cv2.INTER_AREA)
                      .astype(np.float32).ravel() for i in inners])
        w, tc = self.w[rows], self.tc[rows]
        sx, sxx = x @ w.T, (x * x) @ w.T
        var = np.maximum(sxx - sx * sx / self.n[rows], 1e-6)
        return (x @ tc.T) / (self.tnorm[rows] * np.sqrt(var))

    def read(self, region: np.ndarray) -> MoneyHit | None:
        """region: célula 1x1 com PAD px de folga (cell_region). None se o catálogo não tem monetário."""
        return self.read_many([region])[0]

    def is_money_hit(self, hit: MoneyHit | None) -> bool:
        return hit is not None and hit.passes_art_floor and hit.score >= hit.other + MONEY_EQUIPMENT_LEAD
