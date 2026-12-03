"""Transforma eventos do log e grades do inventário em runs com lucro e tempo.

Uma run é um mapa (área + seed). Voltar ao mesmo seed depois do Hideout é
reentrada na mesma run; outro seed fecha a run e abre uma nova.

Sem passar pelo Hideout, a entrada continua dentro da instância do mapa: na subárea aberta de dentro dele
(Abismo, Delírio, Incursão: `log_watcher.is_subarea`), na volta dela e no mapa recarregado depois de morrer.
O loot dessa entrada vai da base de antes do mapa até a volta ao Hideout. Cidade não é subárea (baú e
vendedor): continua sujando a volta, como outra área qualquer.

Mapa fechado com a sessão (app fechado pelo X) e encontrado de novo na mesma instância (mesma área e seed)
até `REENTRY_WINDOW` depois continua a run: sem cobrar a estratégia de novo nem gastar outro uso de tablet.
As entradas que o Client.txt mostra feitas com o app fechado ficam sem leitura (`replayed`).

Loot de cada entrada = grade na volta − grade de base antes de entrar. A base é a última leitura
completa no Hideout, então guardar itens no baú entre mapas não conta como perda nem esconde loot.

Só leitura completa (selo em `truediv/read_quality.py`) vira base ou conta loot. A base precisa
ser fresca: lida depois da saída do mapa anterior (a captura da volta vale), sem visita a outra
área e sem mudança no inventário vista e não lida depois dela. Sem base fresca, a entrada fica sem
loot e marcada em `missing_segments` (lucro "?"): nunca há diff contra uma grade de antes de outro mapa.

A volta lida parcial ou falha deixa a entrada pendente. A próxima leitura completa no Hideout antes
do próximo mapa vale como a volta dela, desde que o motor tenha visto tudo o que houve com a bolsa
(`inventory_moved` e engine_proof.py). Se o usuário entrar no próximo mapa (ou fechar a sessão) sem
essa leitura, a entrada fica marcada e não recebe loot de ninguém.

`stale_baseline_entries` vem das runs gravadas antes desta regra; runs novas não o usam.
"""

from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Callable

from truediv import consumption_review, coverage
from truediv.costs import RunCost
from truediv.league_return import without_quotes
from truediv.log_watcher import AreaGenerated, AreaLoaded, Death, LogEvent, is_hideout, is_map, stays_inside
# As contas de inventário moram em loot_diff.py e Stack e Inventory em quotes.py: importe daqui ou de lá.
from truediv.loot_diff import Spot, counted, gained, held, inventory_from, lost, merge, value_of  # noqa: F401
from truediv.quotes import Inventory, Stack, combined, resized  # noqa: F401
from truediv.run_level import LiveLevels
from truediv.run_model import ReturnRead, Run  # noqa: F401 - os dados da run moram em run_model.py


# Mapa que fecha com o motor (app fechado, ou queda) e volta a ser encontrado até este prazo continua aberto:
# a instância ainda existe. Vale também para o mapa que ficou aberto numa queda (engine_quality.OPEN_RUN_KEPT).
REENTRY_WINDOW = timedelta(minutes=30)


class Location(Enum):
    UNKNOWN = "unknown"
    LOADING = "loading"
    MAP = "map"
    HIDEOUT = "hideout"
    OTHER = "other"


class RunTracker:
    def __init__(self, pricing: Callable[[], RunCost | None] | None = None,
                 league: Callable[[], tuple[str | None, bool]] | None = None) -> None:
        self.pricing = pricing or (lambda: None)
        self.league = league or (lambda: (None, False))  # (liga em uso, confirmada?) na entrada do mapa
        self.runs: list[Run] = []
        self.location = Location.UNKNOWN
        self.area: str | None = None
        self.since: datetime | None = None
        self.session_started: datetime | None = None
        self.last_inventory: Inventory | None = None
        self._baseline: Inventory | None = None
        self._entry_baseline: Inventory | None = None
        # A última leitura completa ainda vale como base (fresca)? Idem para a base congelada.
        self.last_inventory_fresh = False
        self.last_inventory_at: datetime | None = None
        # Primeira grade lida nesta sessão (a base do loot): o mascote avisa uma vez.
        # Sem filtro de local: no início o log ainda pode não ter dito que é o Hideout.
        self.first_inventory_at: datetime | None = None
        # Células livres da última leitura (aviso de inventário quase cheio) e quando foi.
        self.free_cells: int | None = None
        self.free_cells_at: datetime | None = None
        self.baseline_fresh = False
        self.baseline_at: datetime | None = None
        self._awaiting_return = False  # entrada que saiu do mapa e ainda não teve a volta lida
        self._return_clean = True  # sem outra área nem inventário mexido à vista desde a saída do mapa
        self.last_failure: tuple[datetime, str] | None = None  # última volta não lida e o motivo
        self.carried: Run | None = None  # mapa sem liga cuja volta veio da primeira escolha (league_return.py)
        # Grade de referência para o consumo: a da volta do mapa anterior.
        self._consumption_ref: Inventory | None = None
        self._consumption_read_ref: object | None = None
        self._pending_consumed: Inventory = {}
        self._pending_reviews: tuple[consumption_review.QuantityReview, ...] = ()
        # Referência opaca (ex.: id da leitura gravada) da última grade e da base congelada.
        self._last_ref: object | None = None
        self._baseline_ref: object | None = None
        self._entry_baseline_ref: object | None = None
        self.entry_base_at: datetime | None = None  # quando foi lida a base da entrada em andamento
        self.last_return: ReturnRead | None = None  # só depois da leitura que fechou uma entrada
        self._entered_at: datetime | None = None
        self._pending_level: int | None = None  # nível do mapa que está carregando
        self._died = False  # morte no mapa desde o último loading: o próximo loading conta como morte
        self._heading: tuple[str, int] | None = None  # área (e seed) do último loading começado
        self._instance_loading = False  # loading dentro da instância do mapa (subárea, volta dela, renascer)
        # Únicos com contorno (loot_diff.Spot) da última grade, da base congelada, da base da entrada e da
        # referência do consumo: casam a mesma peça lida com outra chave. Vazio = sem contornos (só pela chave).
        self._last_spots: tuple[Spot, ...] = ()
        self._baseline_spots: tuple[Spot, ...] = ()
        self._entry_spots: tuple[Spot, ...] = ()
        self._consumption_spots: tuple[Spot, ...] = ()
        self._last_pending_quantities: dict[str, str] = {}
        self._baseline_pending_quantities: dict[str, str] = {}
        self._entry_pending_quantities: dict[str, str] = {}
        self._consumption_pending_quantities: dict[str, str] = {}
        self._last_pending_cells: consumption_review.PendingCells = {}
        self._consumption_pending_cells: consumption_review.PendingCells = {}
        # Com o app fechado, o Client.txt viu quantas entradas no último mapa (None: outro mapa veio depois) e
        # se o histórico lido na abertura alcança o fechamento (`replayed`).
        self._closed_entries: int | None = 0
        self._closed_known = False
        # O nível do lucro de cada mapa ("firme", "~" ou "?"), para as taxas; o motor liga as células a conferir.
        self.levels = LiveLevels()
        self.unreadable = 0  # mapas gravados da sessão que não dá para somar: nem vieram para `runs`
        self.version = 0  # muda a cada alteração visível
        self.clock_shift = timedelta(0)  # salto do relógio com o mapa aberto (log_clock.py): os `now` são do Windows

    @property
    def current(self) -> Run | None:
        last = self.runs[-1] if self.runs else None
        return last if last is not None and last.ended_at is None and not last.historical_open else None

    def restore_record(self, run: Run) -> None:
        """Devolve às somas um mapa que faltava, sem assumir a continuidade da instância dele."""
        current = self.current
        previous_last = self.runs[-1] if self.runs else None
        run.historical_open = run.ended_at is None
        index = next((i for i, item in enumerate(self.runs)
                      if item is current or (item.started_at, item.seed) > (run.started_at, run.seed)), len(self.runs))
        self.runs.insert(index, run)
        self._renumber_records(previous_last)

    def forget_record(self, run: Run) -> None:
        """O registro já foi excluído. Larga referências a ele antes que outra leitura o grave."""
        previous_last = self.runs[-1]
        if run is self.current:
            self.lost_track()
        if run is self.carried:
            self.carried = None
        if self.last_return is not None and self.last_return.run is run:
            self.last_return = None
        self.runs.remove(run)
        self._renumber_records(previous_last)

    def _renumber_records(self, previous_last: Run | None) -> None:
        for number, run in enumerate(self.runs, start=1):
            run.number = number
        self.session_started = self.runs[0].started_at if self.runs else None
        if not self.runs or self.runs[-1] is not previous_last:
            self._closed_entries, self._closed_known = None, False

    def feed(self, event: LogEvent) -> None:
        if isinstance(event, AreaGenerated):
            inside = self._inside(event.area, event.seed)
            self._leave(event.at, inside)
            self._heading, self._pending_level = (event.area, event.seed), event.level if is_map(event.area) else None
            if is_map(event.area) and not inside:
                self._abandon_pending()
                # A base é congelada ao sair do Hideout rumo ao mapa; só leitura completa e fresca.
                fresh = self.last_inventory_fresh and self.last_inventory is not None
                self._baseline = self.last_inventory if fresh else None
                self.baseline_fresh, self.baseline_at = fresh, self.last_inventory_at if fresh else None
                self._baseline_ref = self._last_ref if fresh else None
                self._baseline_spots = self._last_spots if fresh else ()
                self._baseline_pending_quantities = self._last_pending_quantities if fresh else {}
                ref, now = self._consumption_ref, self._baseline
                pending = self._consumption_pending_quantities.keys() | self._baseline_pending_quantities.keys()
                self._pending_consumed, self._pending_reviews = {}, ()
                # Sem outra leitura entre a referência e a entrada, é a mesma grade dos dois lados.
                same_read = ref is now and self._consumption_read_ref is self._baseline_ref and (
                    self._consumption_pending_quantities == self._baseline_pending_quantities)
                if ref is not None and now is not None and not same_read:
                    before, after = held(ref, self._consumption_spots, now, self._baseline_spots)
                    self._pending_consumed = lost(before, after, pending=pending)
                    self._pending_reviews = consumption_review.reviews(
                        before, after, self._consumption_pending_quantities, self._baseline_pending_quantities,
                        self._consumption_read_ref, self._baseline_ref,
                        self._consumption_pending_cells, self._last_pending_cells)
                self._consumption_ref = None
        elif isinstance(event, AreaLoaded):
            self._enter(event)
        elif isinstance(event, Death) and self.location is Location.MAP and self.current:
            self.current.deaths += 1
            self._died = True
        else:
            return
        self.version += 1

    @property
    def _in_map(self) -> bool:
        """Dentro da instância do mapa: nele, numa subárea dele ou no loading entre os dois."""
        return self.location is Location.MAP or self._instance_loading

    def _inside(self, area: str, seed: int) -> bool:
        """Ir para `area` continua a entrada em andamento (subárea do mapa aberto, volta dela ou renascer)."""
        run = self.current
        return self._in_map and run is not None and stays_inside((run.area, run.seed), area, seed)

    def _leave(self, at: datetime, inside: bool = False) -> None:
        run = self.current
        if self.location is Location.MAP and run and self.since:
            run.map_seconds += max(0.0, (at - self.since).total_seconds())
        if self.location is Location.HIDEOUT and run and self.since:
            run.hideout_seconds += max(0.0, (at - self.since).total_seconds())
        if self._in_map and not inside:  # saiu da instância do mapa: a entrada espera a volta
            self._awaiting_return, self._return_clean = True, True
            self.last_inventory_fresh = False  # leituras de antes do mapa ficaram velhas
        self._instance_loading = self._in_map and inside
        self.location, self.since = Location.LOADING, at

    def _abandon_pending(self) -> None:
        """Entrada sem volta lida até o próximo mapa (ou o fim da sessão): fica marcada, sem loot."""
        if self._awaiting_return and self.current:
            self.current.missing_segments += 1
        self._awaiting_return = False

    def _enter(self, event: AreaLoaded) -> None:
        self.area, self.since = event.area, event.at
        # O loading cai na janela da run aberta (que vai até o próximo mapa carregar).
        owner, died, self._died = self.current, self._died, False
        if owner and event.loading_seconds and owner.loading_seconds is not None:
            owner.loading_seconds += event.loading_seconds
            if died:
                owner.death_seconds = (owner.death_seconds or 0.0) + event.loading_seconds
        if self._instance_loading:  # subárea, volta dela ou o mapa recarregado: a mesma entrada segue
            self._instance_loading = False
            self.location = Location.MAP
        elif is_map(event.area):
            self.location = Location.MAP
            run = self.current
            self._awaiting_return = False  # pendência já resolvida no AreaGenerated
            if run and (run.area, run.seed) == (event.area, event.seed):
                run.entries += 1
            elif run is None and (closed := self._closed_map(event.area, event.seed, event.at)) is not None:
                run = self._reopen(closed)  # app fechado e reaberto entre reentradas: o mesmo mapa
                run.entries += 1
            else:
                if run:
                    run.ended_at = event.at
                league, confirmed = self.league()
                run = Run(len(self.runs) + 1, event.area, event.seed, event.at, cost=self.pricing(),
                          area_level=self._pending_level, league=league, league_confirmed=confirmed)
                self.runs.append(run)
                self.session_started = self.session_started or event.at
            run.consumed = merge(run.consumed, self._pending_consumed)
            if self._pending_reviews:
                run.consumption_pending = True
                run.consumption_reviews[run.entries] = self._pending_reviews
            self._pending_consumed = {}
            self._pending_reviews = ()
            self._entry_baseline, self._entry_baseline_ref = self._baseline, self._baseline_ref
            self._entry_pending_quantities = self._baseline_pending_quantities
            self.entry_base_at, self._entry_spots = self.baseline_at, self._baseline_spots
            self._entered_at = event.at
        elif is_hideout(event.area):
            self.location = Location.HIDEOUT
        else:
            # Cidade, outra área: o inventário pode mudar sem o TrueDiv ver (compra, troca).
            self.location = Location.OTHER
            self.last_inventory_fresh, self._return_clean = False, False

    def snapshot(self, inventory: Inventory, at: datetime | None = None, ref: object | None = None,
                 complete: bool = True, return_view: Inventory | None = None,
                 return_lost: bool = False, spots: tuple[Spot, ...] = (),
                 return_spots: tuple[Spot, ...] = (), *, pending_quantities: dict[str, str] | None = None,
                 return_quantities: dict[str, str] | None = None,
                 pending_cells: consumption_review.PendingCells | None = None,
                 return_pending_cells: consumption_review.PendingCells | None = None) -> Inventory | None:
        """Grade lida no Hideout (captura da volta ou inventário aberto pelo usuário).

        `complete=False` (leitura parcial): não vira base nem conta loot; a entrada que
        espera a volta continua pendente e a base atual deixa de valer (o inventário à
        vista não é o da última leitura completa).

        Volta parcial pendente: `return_view` (truediv/return_view.py) vale no lugar de `inventory`
        para o loot; `return_lost` marca a entrada como não lida.

        `spots`: os únicos de `inventory` com o contorno (`return_spots`, os de `return_view`). Único no
        mesmo lugar na base e na volta é a mesma peça, mesmo lido com outra chave (`loot_diff.held`)."""
        self.last_return = None
        if not complete:
            self.last_inventory_fresh = False
            self.version += 1
            return None
        loot = None
        quantities = pending_quantities or {}
        if self._awaiting_return and self.current:
            run = self.current
            base = self._entry_baseline if self._return_clean and not return_lost else None
            seen, seen_spots = (return_view, return_spots) if return_view is not None else (inventory, spots)
            seen_quantities = (return_quantities or {}) if return_view is not None else quantities
            pending = {}
            if base is None:
                run.missing_segments += 1
            else:
                pending = self._entry_pending_quantities | seen_quantities
                loot = gained(*held(base, self._entry_spots, seen, seen_spots), pending=pending)
                if pending and ref is None:  # sem leitura gravável para manter a conferência
                    run.missing_segments += 1
                loot = without_quotes(loot) if run is self.carried else loot
                run.add_loot(loot)
            self.last_return = ReturnRead(run, run.entries, self._entry_baseline_ref if base is not None else None,
                                          base is not None, loot or {}, self._entered_at,
                                          self.entry_base_at if base is not None else None, pending)
            self._consumption_ref = seen if self._return_clean and not return_lost else None
            self._consumption_spots = seen_spots
            self._consumption_pending_quantities = seen_quantities
            self._consumption_pending_cells = (return_pending_cells if return_view is not None else pending_cells) or {}
            self._consumption_read_ref = ref if return_view is None else None
        elif self._consumption_ref is None and not self.runs:
            self._consumption_ref, self._consumption_spots = inventory, spots  # primeira grade da sessão
            self._consumption_pending_quantities = quantities
            self._consumption_pending_cells = pending_cells or {}
            self._consumption_read_ref = ref
        self._awaiting_return = False
        self.last_failure = None
        self.last_inventory, self._last_ref, self._last_spots = inventory, ref, spots
        self._last_pending_quantities = quantities
        self._last_pending_cells = pending_cells or {}
        self.last_inventory_fresh, self.last_inventory_at = True, at
        if self.first_inventory_at is None:
            self.first_inventory_at = at or datetime.now(UTC)
        self.version += 1
        if self.last_return is not None and self.last_return.run is self.carried:  # lida a volta, o mapa sem liga fecha
            self.carried = None
            self.close_session(at or datetime.now(UTC))
        return loot

    def return_failed(self, at: datetime, reason: str) -> None:
        """A captura da volta falhou: a entrada fica pendente até uma leitura completa no Hideout."""
        self.last_failure = (at, reason)
        self.version += 1

    def inventory_changed(self) -> None:
        """A passiva viu o inventário diferente da última leitura e não leu: a base deixa de valer."""
        if self.last_inventory_fresh:
            self.last_inventory_fresh = False
            self.version += 1

    def inventory_moved(self) -> None:
        """Grade mexeu à vista (ou ficou à vista sem leitura completa): a base não vale e a volta
        pendente não se resolve mais (fica marcada)."""
        if self._awaiting_return:
            self._return_clean = False
        self.inventory_changed()
        self.version += 1

    @property
    def entry_base_ref(self) -> object | None:
        """`ref` da base da entrada em andamento (ou da pendente); None se ela não tem base."""
        return self._entry_baseline_ref

    @property
    def pending(self) -> bool:
        """Há uma entrada que saiu do mapa e ainda espera a volta lida."""
        return self._awaiting_return and self.current is not None

    @property
    def return_provable(self) -> bool:
        """A volta pendente ainda pode ser fechada com loot por uma leitura completa no Hideout."""
        return self.pending and self._return_clean

    @property
    def waiting(self) -> bool:
        """A entrada em andamento do mapa aberto ainda não tem a volta lida: no mapa, no loading de
        volta para ele (reentrada) ou com a volta pendente."""
        run, there = self.current, self._in_map or self._awaiting_return
        return run is not None and (there or self.location is Location.LOADING and self._heading == (run.area, run.seed))

    def replayed(self, entries, since: datetime | None) -> None:
        """Entradas em mapa (hora, área, seed) do Client.txt lido na abertura (`AreaWatcher.entries`), que
        alcança até `since`: as feitas no último mapa da sessão depois que ele fechou com o app ficam sem
        leitura se ele for reaberto; uma entrada em outro mapa impede reabrir."""
        run = self.runs[-1] if self.runs and self.current is None else None
        if run is None or run.ended_at is None:
            return
        after = [(area, seed) for at, area, seed in entries if at > run.ended_at]
        mine = after.count((run.area, run.seed))
        self._closed_entries = mine if mine == len(after) else None
        self._closed_known = since is not None and since <= run.ended_at

    def _closed_map(self, area: str, seed: int, at: datetime) -> Run | None:
        """O último mapa da sessão, se fechou com o app (ou na troca de sessão) e `area`/`seed` é a mesma
        instância vista de novo até `REENTRY_WINDOW` depois do fechamento, sem outro mapa no meio. O prazo
        conta do fechamento: o tempo com o app fechado que entra na janela do mapa fica nesse limite."""
        run = self.runs[-1] if self.runs and self.current is None else None
        if run is None or run.ended_at is None or (run.area, run.seed) != (area, seed) or self._closed_entries is None:
            return None
        if run.league is not None and run.league != self.league()[0]:  # trocou de liga: outro personagem, mapa novo
            return None
        return run if timedelta(0) <= at - run.ended_at <= REENTRY_WINDOW else None

    def _reopen(self, run: Run) -> Run:
        """O mapa fechado volta a ser o aberto, com o custo já cobrado. As entradas feitas com o app fechado
        entram sem leitura (o loot delas acabou na base da reabertura)."""
        run.ended_at = None
        run.entries += self._closed_entries or 0
        run.missing_segments += self._closed_entries or 0
        self._closed_entries, self._closed_known = 0, False
        return run

    def resume(self, area: str, seed: int, at: datetime, instance: tuple[str, int] | None = None) -> None:
        """Motor reiniciado já numa área: no mapa da run aberta (ou numa subárea dele, `instance` é o mapa),
        a entrada segue sem base e fica marcada na volta. O mapa que fechou com o app continua se o jogador
        está nele: a entrada de antes do fechamento (já marcada ao fechar) segue a mesma, e a feita com o
        app fechado é a em andamento."""
        self.area, self.since = area, at
        here = instance or ((area, seed) if is_map(area) else None)
        run = self.current
        if run is None and here is not None and (closed := self._closed_map(*here, at)) is not None:
            known, run = self._closed_known or bool(self._closed_entries), self._reopen(closed)
            if known:  # a marca da entrada em andamento sai agora e volta quando ela fechar sem base
                run.missing_segments = max(0, run.missing_segments - 1)
            else:  # sem o histórico do fechamento: conta como entrada nova
                run.entries += 1
        if run and here == (run.area, run.seed):
            self.location = Location.MAP
            self._entry_baseline = self._entry_baseline_ref = self.entry_base_at = None
            self._entered_at, self._entry_spots = None, ()
        else:
            self.location = Location.HIDEOUT if is_hideout(area) else Location.OTHER
        self._instance_loading = False
        self.version += 1

    def lost_track(self) -> None:
        """Um evento do log falhou no meio (F8) e o estado pode ter ficado pela metade (local trocado sem a
        base congelada, por exemplo). Lado seguro, como no fechamento ou na queda: a entrada em andamento ou à
        espera da volta fica marcada como não lida, uma vez só, e a base, a base da entrada e a volta pendente
        são descartadas. O local fica desconhecido até o próximo evento, para a volta não marcar de novo. A
        próxima leitura completa no Hideout vira a base: nenhum loot sai de uma grade de antes do erro."""
        run = self.current
        if run is not None and self.waiting:
            run.missing_segments += 1
        self.location, self._instance_loading = Location.UNKNOWN, False
        self._awaiting_return, self._return_clean = False, False
        self.last_inventory_fresh = self.baseline_fresh = False
        self._baseline = self._entry_baseline = self._baseline_ref = self._entry_baseline_ref = None
        self.baseline_at = self.entry_base_at = self._entered_at = None
        self._baseline_spots = self._entry_spots = ()
        self._consumption_ref, self._consumption_spots, self._pending_consumed = None, (), {}
        self._consumption_read_ref, self._pending_reviews = None, ()
        self.version += 1

    def close_session(self, at: datetime) -> None:
        if self.current:
            self._abandon_pending()
            if self._in_map:  # sessão fechada no meio do mapa: a entrada não terá volta
                self.current.missing_segments += 1
            # O trecho em curso (no mapa ou no Hideout) fica gravado: a janela fechada bate com a de ao vivo.
            self.current.map_seconds, hideout = self.map_seconds_now(at), self.hideout_stretch(at)
            self.current.hideout_seconds += hideout
            self.current.ended_at = at - self.clock_shift
            self.version += 1

    def map_seconds_now(self, now: datetime) -> float:
        run = self.current
        if run is None:
            return 0.0
        live = (now - self.clock_shift - self.since).total_seconds() if self.location is Location.MAP and self.since else 0.0
        return run.map_seconds + max(0.0, live)

    def hideout_stretch(self, now: datetime) -> float:
        """Trecho atual no Hideout com um mapa aberto (ainda fora do `hideout_seconds` dele)."""
        if self.current and self.location is Location.HIDEOUT and self.since:
            return max(0.0, (now - self.clock_shift - self.since).total_seconds())
        return 0.0

    def session_stats(self, now: datetime) -> dict:
        """Totais, taxas e cobertura da sessão pela regra única de `truediv/coverage.py`."""
        return coverage.totals([*coverage.tracker_figures(self, now), *[coverage.UNREADABLE] * self.unreadable])
