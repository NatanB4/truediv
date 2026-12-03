"""Únicos confirmados e monetários extras numa grade, como entradas do inventário do motor.

Experimental (branch experiment/unique-ml). Depois do leitor de moedas do app:
1. cada único confirmado vira "unique:<nome>" com a cotação do feed (ambíguos e não
   únicos ficam de fora: na dúvida, não vira lucro);
2. veto monetário: um candidato 1x1 a único não vira único se alguma
   arte monetária bate o NCC do único ou empata (runas, tábuas e fragmentos parecem
   anéis e amuletos únicos);
3. as células 1x1 que não foram reconhecidas nem viraram único passam pelo leitor
   monetário ampliado (tábuas, waystones, outros monetários do RePoE). O veto e o
   leitor usam a mesma leitura: a célula vetada já sai como monetária.
Tudo entra no mesmo cálculo de loot das moedas (volta − base do Hideout).
Células 1x1 que o leitor de moedas já reconheceu não passam por nenhum dos dois.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event, Lock, Thread
from pathlib import Path
from typing import Callable

import numpy as np

from .cell_cover import tinted_cell
from .cell_tint import TintDivider, weak_reads_at_cuts
from .contracts import SnapshotResult
from .footprint import UNIQUE_MIN, Piece, UniqueArt, UniquePrices, Verdict, identify, segment
from .hypotheses import OCCLUDED_MIN, neighbor_hypotheses
from .inventory_space import covered
from .money_reader import PAD, Art, MoneyHit, MoneyPrices, MoneyReader, cell_region
from .liquid_color import LiquidColor
from .money_twins import OutsideTwins
from .pixel_cache import PixelLRU
from .runs import Inventory
from . import reread_prefetch, split_pieces
from .segmenter import ART_BONUS, Footprint, merge_candidates, reference_grid, solve
from .unique_catalog import UniqueCatalog
from .unique_head import HEAD_FILE, UniqueHead
from .unique_ensemble import FUSED_MIN, Ensemble
from .unique_ensemble import HEADS_FILE as ENSEMBLE_FILE
from .unique_match import ArtMatcher
from .unique_ml import Embedder
from .unique_new_arts import NewArtsWatcher
from .unique_money import MONEY_CACHE_SIZE, MoneyCells, _merged, _without

# Veto de gema: um candidato 1x1 a único não vira único se uma gema (RePoE)
# bate >= GEM_VETO e mais que o NCC do único. No gabarito nativo, o maior NCC de gema
# num único verdadeiro é 0,665; em gemas reais, 0,89–0,93.
GEM_VETO = 0.80
# A CNN paralela é o caminho crítico do relógio (a thread principal esperava ~75 ms por
# ela): com 2 threads o relógio cai ~30 ms com a mesma CPU total; 3 não ganha mais nada.
PARALLEL_CNN_THREADS = 2
# Leitura de moedas dividida entre duas threads a partir deste número de células 1x1
# (na cauda do tempo ela passava de 120 ms; abaixo disso, dividir não compensa).
COIN_SPLIT_MIN = 6
CNN_SPLIT_MIN = 6  # idem para a CNN das 1x1 que sobram depois das moedas
MONEY_SPLIT_MIN = 8  # e para o leitor monetário dessas 1x1 (em dois trabalhadores)
UNION_SPLIT_MIN = 4  # e para o NCC das uniões candidatas
# Leituras do reread (split_pieces) adiantadas num trabalhador durante o NCC (reread_prefetch): mesmo resultado.
REREAD_PREFETCH = True
USE_SECOND_EVIDENCE = True  # evidência do ensemble: único só fica se a pontuação fundida passa de FUSED_MIN
# Único de arte forte: com NCC >= STRONG_UNIQUE, a 2ª evidência só derruba se for fortemente contrária
# (fused <= FUSED_FLOOR). Nas 1.322 peças com veredito de único dos conjuntos de desenvolvimento (amostras rotuladas) a 2ª evidência vetava 9: 3 que não são únicos (NCC 0,69–0,71 e
# fused <= −0,98) e 6 únicos de verdade (NCC 0,69–0,91 e fused de −0,48 a −0,76). Com a regra voltam 5 dos 6
# (Everlasting Gaze, Dream Fragments, Mahuxotl's Machination, Atziri's Splendour, Morior Invictus; o
# Temporalis, NCC 0,693, continua vetado) e os 3 falsos continuam de fora.
STRONG_UNIQUE, FUSED_FLOOR = 0.73, -0.87


class UniqueReader(MoneyCells, NewArtsWatcher):
    twins: OutsideTwins | None = None  # gêmeos de fora do catálogo de moedas (sem MoneyReader: nenhum)

    def __init__(self, models: Path, catalog: UniqueCatalog, cache: Path | None = None,
                 money: MoneyReader | None = None,
                 currency_value: Callable[[str], float | None] | None = None,
                 extra_names: Callable[[], dict[str, str]] | None = None) -> None:
        features, head_file = models / "mobilenetv2-features.onnx", models / HEAD_FILE
        for path in (features, head_file):
            if not path.exists():  # sem rede em tempo de uso: o modelo é preparado à parte
                raise FileNotFoundError(path)
        cache = cache or models.parent / "cache"
        head = UniqueHead.load(head_file)
        icons = [cache / rel if (cache / rel).exists() else None for rel in head.icons]
        ensemble = Ensemble(models, cache, head.names) if (models / ENSEMBLE_FILE).exists() else None
        # Duas sessões da CNN: uma para as chamadas em série e outra para a que roda em
        # paralelo com o leitor de moedas no caminho rápido.
        self.embedder = Embedder(features, threads=2)
        self._parallel_embedder = Embedder(features, threads=PARALLEL_CNN_THREADS)
        # 4 trabalhadores: a CNN paralela, a metade das moedas / das 1x1 da CNN, o monetário e a 2ª
        # evidência sem fila, e as leituras adiantadas do reread (reread_prefetch)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="unique-cnn")
        self.art = UniqueArt(self.embedder, head, ArtMatcher(icons, head.sizes), ensemble)
        self.divider = TintDivider.load()  # divisas + corte pela cor do fundo (cell_tint.py)
        self.catalog = catalog
        self.money = money
        self.twins = OutsideTwins(money) if money is not None else None  # gêmeo de fora do catálogo de moedas
        self.liquids = LiquidColor(money) if money is not None else None  # líquido de emoção pela cor
        self.currency_value = currency_value or (lambda key: None)  # None: fora do catálogo de moedas
        self._money_arts: dict[str, Art] = {}
        # Entre capturas (pixel_cache): leitura monetária e veto de gema pela célula com folga.
        self._money_cache = PixelLRU(MONEY_CACHE_SIZE)
        self.prices = UniquePrices({}, {})
        self.money_prices = MoneyPrices({})
        self.extra_names = extra_names or dict  # id → nome do catálogo extra (tábuas)
        if money is not None and money.variants is not None:  # família por nível sem romano: o mais barato
            money.variants.price = self._money_value
        for e in (self.embedder, self._parallel_embedder):
            e.embed([np.zeros((52, 52, 3), np.uint8)])  # a 1ª inferência é lenta: aquece já
        # Modelos do NCC (ícone redimensionado + máscara) de todas as artes de único, em
        # segundo plano: a 1ª captura não paga a leitura do disco (p50 frio 137 → ~113 ms).
        self.warmed = Thread(target=self._warm_templates, name="unique-icons", daemon=True)
        self.warmed.start()
        # Únicos do catálogo sem classe na cabeça (novos depois do treino, ou que chegam com o
        # app aberto): protótipo do próprio ícone, calculado em segundo plano.
        self._cache, self._arts_lock, self._prepare_lock, self._queued = cache, Lock(), Lock(), set()
        self.stop = Event()
        self.prototypes = Thread(target=self._watch_catalog, name="unique-prototypes", daemon=True)
        self.prototypes.start()

    price_moment = None  # relógio das cotações (FeedCatalog.moment, o mesmo das moedas); sem ele, o do PC

    def _warm_templates(self) -> None:
        unique = np.flatnonzero(np.asarray(self.art.head.kinds) == "unique")
        for k in unique:
            self.art.matcher._template(int(k))

    def update_prices(self, payload: dict) -> None:
        self.prices = UniquePrices(payload, {item.id: item.name for item in list(self.catalog.items.values())},
                                   moment=self.price_moment)
        self.money_prices = MoneyPrices(payload, self.extra_names(), moment=self.price_moment)

    def _decide(self, grid: np.ndarray, pieces: list[Piece], ready: dict | None = None,
                fused_ready: dict | None = None) -> list[tuple[Piece, bool, MoneyHit | None]]:
        """(peça, é único?, leitura monetária ou None). Todas as células 1x1 testadas
        passam pelo leitor monetário, juntas (veto dos candidatos a único e cascata das
        outras). Não há portão pela ArcFace: a cabeça não conhece as gemas Lineage, e o
        portão deixava metade delas sem leitura (o leitor em lote custa ~2 ms/célula).
        `ready`: leituras monetárias já feitas (por retângulo), como as da thread paralela;
        `fused_ready`: 2ª evidência já disparada em paralelo (futuros, por retângulo)."""
        ready = ready or {}
        hits = {i: ready[p.footprint] for i, p in enumerate(pieces) if p.footprint in ready}
        need = [i for i, piece in enumerate(pieces) if self.money is not None and i not in hits
                and piece.footprint.width * piece.footprint.height == 1]
        if need:
            hits.update(zip(need, self._money_many(grid, [pieces[i].footprint for i in need])))
        out = []
        for i, piece in enumerate(pieces):
            hit = hits.get(i)
            vetoed = hit is not None and (hit.score >= piece.score  # monetário explica o recorte
                                          or (hit.gem >= GEM_VETO and hit.gem > piece.score))  # gema
            unique = piece.verdict is Verdict.UNIQUE and not vetoed
            if unique and USE_SECOND_EVIDENCE:
                job = (fused_ready or {}).get(piece.footprint)
                fused = job.result() if job is not None else self.art.fused(grid, piece.footprint)
                unique = fused is None or fused > FUSED_MIN or (piece.score >= STRONG_UNIQUE and fused > FUSED_FLOOR)
            if not unique and hit is not None and self.money.waystone_idx and not self.money.is_money_hit(hit):
                f = piece.footprint
                hit = self.money.read_covered_waystone(
                    hit, cell_region(grid, f.row, f.col),
                    lambda f=f: cell_region(self.art.occlusion_mask(grid), f.row, f.col),
                )
            out.append((piece, unique, hit))
        return out

    def classify(self, grid: np.ndarray, skip: frozenset = frozenset()) -> list[tuple[Piece, bool, MoneyHit | None]]:
        """Caminho completo com o leitor de moedas já rodado (`skip` = células reconhecidas)."""
        self._apply_new_arts()
        grid = reference_grid(grid)
        pieces = segment(grid, self.art, self.divider, skip)
        found = [p.footprint for p in pieces] + [Footprint(c, r, 1, 1) for r, c in skip]
        busy, logits = self.divider.predict(grid)
        refined = self._neighbor_hypotheses(grid, busy, logits, found, {}, pieces, skip)
        if refined is not None:  # o mesmo 2º passo do caminho rápido (scan)
            pieces = identify(grid, [f for f in refined if not (f.width * f.height == 1 and (f.row, f.col) in skip)],
                              self.art)
        return self._decide(grid, pieces)

    def _covered_cells(self, grid: np.ndarray, f: Footprint) -> list[tuple[int, int]]:
        """Células de uma peça com texto ou tooltip por cima (a máscara do NCC) que mostram o fundo de célula
        ocupada num canto: as que o split_pieces relê com a nota normal do MoneyReader."""
        if self.art.occluded(grid, f) < OCCLUDED_MIN:
            return []
        regions = {rc: cell_region(grid, *rc) for rc in split_pieces.footprint_cells(f)}
        return [rc for rc, r in regions.items() if tinted_cell(r[PAD:r.shape[0] - PAD, PAD:r.shape[1] - PAD])]

    def _overlay_leftover(self, grid: np.ndarray, rc: tuple[int, int]) -> bool:
        """Célula 1x1 que o 2º passo do contorno soltou de uma peça, com texto ou tooltip por cima e sem o fundo
        de célula ocupada em nenhum canto: é o painel do tooltip, não um item (amostra de medição: o ícone de ouro do preço era
        lido como Idol of Maxarius depois que a arte separou o Grip of Winter da faixa de cima)."""
        if self.art.occluded(grid, Footprint(rc[1], rc[0], 1, 1)) < OCCLUDED_MIN:
            return False
        region = cell_region(grid, *rc)
        return not tinted_cell(region[PAD:region.shape[0] - PAD, PAD:region.shape[1] - PAD])

    def scan(self, grid: np.ndarray, read_coins: Callable[[list[tuple[int, int]]], SnapshotResult],
             read_quantity: Callable[[int, int], int | None] | None = None) -> tuple[SnapshotResult, Inventory]:
        """Caminho rápido do motor: contorno primeiro; o leitor de moedas só nas
        peças 1x1, enquanto a CNN dos itens grandes (e das uniões candidatas) roda em
        paralelo; depois a CNN só das 1x1 que não viraram moeda. Mesmo resultado.

        Tudo aqui roda na grade de referência (630x262, onde foi calibrado); o leitor de
        moedas recebe só (linha, coluna) e lê a grade na resolução original (reduzir antes
        dos dígitos derruba a leitura da quantidade). `read_quantity(linha, coluna)` lê a
        pilha de uma célula na resolução original, para os itens que só o leitor monetário
        reconheceu (sem ela, cada célula conta 1)."""
        self._apply_new_arts()
        grid = reference_grid(grid)
        busy, logits = self.divider.predict(grid)
        found = solve(busy, logits)
        cands = merge_candidates(logits, found)
        singles = [f for f in found if f.width * f.height == 1]
        # CNN dividida: a thread paralela fica com os itens grandes e as uniões candidatas
        # enquanto a principal lê as moedas; depois a principal faz as 1x1 que não viraram
        # moeda na outra sessão da CNN, em vez de esperar parada. As listas são disjuntas.
        job = self._pool.submit(self.art.shortlists, grid, [f for f in found if f.width * f.height > 1] + cands,
                                self._parallel_embedder)
        try:
            result = self._read_coins_split(read_coins, [(f.row, f.col) for f in singles])
            weak = weak_reads_at_cuts(result.items, logits, split_pieces.COIN_MIN)
            if weak:  # leitura fraca junto de um corte pela cor (cell_tint.py): passa pelos testes de 1x1
                result = _without(result, weak)
            # veto de gema nas leituras do catálogo de moedas, em paralelo
            # e, na mesma tarefa, os gêmeos de fora do catálogo confirmados pelo MoneyReader (money_twins)
            vetoes = self._pool.submit(self._coin_checks, grid, result) if self.money is not None else None
            coins = frozenset((i.row, i.col) for i in result.items if i.art_read)
            rest = [f for f in singles if (f.row, f.col) not in coins]
            # leitor monetário das 1x1 que sobraram, em paralelo com o resto
            # leitor monetário em uma ou duas tarefas (células alternadas), conforme a quantidade
            parts = [rest[0::2], rest[1::2]] if len(rest) >= MONEY_SPLIT_MIN else [rest]
            money = ([self._pool.submit(self._read_money, grid, part, read_quantity) for part in parts if part]
                     if self.money is not None and rest else [])
            # 1x1 restantes divididas entre as duas sessões da CNN (rodam ao mesmo tempo)
            if len(rest) >= CNN_SPLIT_MIN:
                half = self._pool.submit(self.art.shortlists, grid, rest[1::2], self._parallel_embedder)
                self.art.shortlists(grid, rest[0::2])
                half.result()
            else:
                self.art.shortlists(grid, rest)
        finally:
            job.result()
        vetoed, confirmed = vetoes.result() if vetoes is not None else (set(), {})
        # gêmeo de fora confirmado: a célula sai das moedas e fica com a leitura do MoneyReader
        twin_hits = {f: confirmed[(f.row, f.col)] for f in singles
                     if (f.row, f.col) in confirmed and (f.row, f.col) not in vetoed}
        vetoed = vetoed | {(f.row, f.col) for f in twin_hits}
        if vetoed:  # gema lida como moeda: sai das moedas e passa pelos testes de 1x1
            result = _without(result, vetoed)
            coins = coins - vetoed
            rest = rest + [f for f in singles if (f.row, f.col) in vetoed]
        bonus = {}
        if cands:
            scores = self._union_scores(grid, cands, rest)
            bonus = {f: ART_BONUS for f, v in zip(cands, scores) if v >= UNIQUE_MIN}
            if bonus:
                found = solve(busy, logits, bonus)
        tested = [f for f in found if not (f.width * f.height == 1 and (f.row, f.col) in coins)]
        twins = (lambda items: self._replaced_reads(grid, items)) if self.twins or self.liquids else None
        fused_jobs, prefetch = {}, []

        prefetching = self.money is not None and REREAD_PREFETCH

        def warm(cells: list[tuple[int, int]]) -> None:  # leituras do reread (fim do caminho) já agora
            if cells and prefetching:
                prefetch.append(self._pool.submit(reread_prefetch.warm, cells, read_coins,
                                                  lambda fs: self._money_many(grid, fs), twins))

        if prefetching:  # peças em linha que a CNN descarta como comuns (lista curta já em cache): lidas já
            warm(reread_prefetch.common_cells(tested, lambda fs: self.art.shortlists(grid, fs),
                                              lambda f: self.art.margin(f)))

        def on_piece(piece: Piece) -> None:  # 2ª evidência em paralelo com o NCC das próximas peças
            warm(reread_prefetch.candidate_cells(piece))
            if (USE_SECOND_EVIDENCE and piece.verdict is Verdict.UNIQUE and self.art.ensemble is not None
                    and piece.footprint not in fused_jobs):
                fused_jobs[piece.footprint] = self._pool.submit(self.art.fused, grid, piece.footprint)

        pieces = identify(grid, tested, self.art, on_piece)
        refined = self._neighbor_hypotheses(grid, busy, logits, found, bonus, pieces, coins)
        if refined is not None:  # a arte refez o contorno: moedas das 1x1 novas e identificação
            found = refined
            read = {(f.row, f.col) for f in singles}
            fresh = [(f.row, f.col) for f in found if f.width * f.height == 1 and (f.row, f.col) not in read]
            leftover = {rc for rc in fresh if self._overlay_leftover(grid, rc)}  # sobra do tooltip: não é item
            fresh = [rc for rc in fresh if rc not in leftover]
            if fresh:
                more = read_coins(fresh)
                result = _merged(result, more)
                coins = coins | {(i.row, i.col) for i in more.items if i.art_read}
            tested = [f for f in found
                      if not (f.width * f.height == 1 and ((f.row, f.col) in coins or (f.row, f.col) in leftover))]
            pieces = identify(grid, tested, self.art, on_piece)
        ready, quantities, unread = dict(twin_hits), {}, ()
        if self.money is not None:  # coluna de moedas 1x1 unida pelo contorno: relida célula a célula
            reread_prefetch.settle(prefetch)
            pieces, kept, split_hits = split_pieces.reread(
                pieces, read_coins, lambda fs: self._money_many(grid, fs), self.money.is_money_hit, twins,
                covered=lambda f: self._covered_cells(grid, f), overlay_leftover=lambda rc: self._overlay_leftover(grid, rc))
            result = _merged(result, kept) if kept.items else result
            unread = tuple((Footprint(i.col, i.row, 1, 1), False) for i in kept.items if not i.art_read)
            ready.update(split_hits)
        for job_money in money:
            hits, counts = job_money.result()
            ready.update(hits)
            quantities.update(counts)

        def quantity(row: int, col: int) -> int | None:  # pilha já lida na thread paralela
            return quantities[(row, col)] if (row, col) in quantities else read_quantity(row, col)

        inventory = self._inventory(self._decide(grid, pieces, ready, fused_jobs), quantity if read_quantity else None)
        self.last_other_pieces += unread
        if self.last_pending_items:
            pending = {(i.row, i.col): i for i in self.last_pending_items}
            items = {(i.row, i.col): i for i in result.items}
            new = len(pending.keys() - items.keys())
            result = replace(result, items=list((items | pending).values()),
                             unrecognized_cells=result.unrecognized_cells + new)
        # só saída: as células que o contorno cobriu (inventário quase cheio); nenhuma decisão muda
        return replace(result, occupied_cells=covered(found)), inventory

    def _neighbor_hypotheses(self, grid, busy, logits, found, bonus, pieces, coins) -> list[Footprint] | None:
        def cnn(cands: list[Footprint]) -> None:  # as duas sessões da CNN juntas
            if len(cands) >= CNN_SPLIT_MIN:
                half = self._pool.submit(self.art.shortlists, grid, cands[1::2], self._parallel_embedder)
                self.art.shortlists(grid, cands[0::2])
                half.result()
            else:
                self.art.shortlists(grid, cands)
        return neighbor_hypotheses(grid, self.art, busy, logits, found, bonus, pieces, coins, cnn)

    def _union_scores(self, grid: np.ndarray, cands: list[Footprint], rest: list[Footprint]) -> list[float]:
        """NCC das uniões candidatas; com muitas, metade num trabalhador (as notas são independentes)."""
        if len(cands) < UNION_SPLIT_MIN:
            return self.art.scores(grid, cands, also=rest)
        self.art.shortlists(grid, cands + rest)  # já em cache, salvo células vetadas agora
        other = self._pool.submit(self.art.scores, grid, cands[1::2])
        mine = self.art.scores(grid, cands[0::2])
        theirs = other.result()
        scores = [0.0] * len(cands)
        scores[0::2], scores[1::2] = mine, theirs
        return scores

    def _read_coins_split(self, read_coins, cells: list[tuple[int, int]]) -> SnapshotResult:
        """O leitor de moedas em duas metades: uma no segundo trabalhador da pool (o primeiro
        está na CNN) e outra na thread principal. Cada célula sai igual (a ocupação e o teste
        de várias células olham só a célula e as vizinhas); a lista volta à ordem da grade."""
        if len(cells) < COIN_SPLIT_MIN:
            return read_coins(cells)
        other = self._pool.submit(read_coins, cells[1::2])
        mine = read_coins(cells[0::2])
        theirs = other.result()
        return SnapshotResult(
            items=sorted(mine.items + theirs.items, key=lambda i: (i.row, i.col)),
            empty_cells=mine.empty_cells + theirs.empty_cells,
            unrecognized_cells=mine.unrecognized_cells + theirs.unrecognized_cells,
            total_divine=mine.total_divine + theirs.total_divine,
            total_exalted=mine.total_exalted + theirs.total_exalted,
            elapsed_ms=max(mine.elapsed_ms, theirs.elapsed_ms))

    def read(self, grid: np.ndarray, skip: frozenset = frozenset(),
             read_quantity: Callable[[int, int], int | None] | None = None) -> Inventory:
        """`skip`: (linha, coluna) das células 1x1 já reconhecidas pelo leitor de moedas."""
        return self._inventory(self.classify(grid, skip), read_quantity)



