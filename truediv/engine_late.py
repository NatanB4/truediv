"""Parte do `Engine` que grava as leituras e guarda o que não gravou (banco travado ou disco cheio).

A leitura da volta, as células não reconhecidas dela, os únicos a confirmar e o loot do mapa entram numa
transação só. Com o banco travado por outro programa, ou o disco cheio, a leitura fica na memória (`LateRead`) e
entra na próxima gravação que der certo, na ordem em que foi feita e com a ligação ao mapa: sem isso o loot
gravava sem a leitura que o explica, e a entrada voltava marcada como não lida na abertura seguinte (QA do motor, A2). A própria `LateRead` é a `ref` da grade no tracker enquanto não tem id no banco. Enquanto a leitura
de uma volta espera, o mapa dela também espera: nunca um sem o outro.

O custo da entrada também vem do banco: sem ele, o mapa novo não abria. Vale a última estratégia lida, com a
contagem dos tablets gravada depois; sem nenhuma lida, o custo entra como "sem cotação".
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
import sqlite3

import numpy as np

from truediv.consumption_review import QuantityReview
from truediv.contracts import SnapshotResult, UnidentifiedUnique
from truediv.cost_desk import CostDesk
from truediv.costs import CostLine, RunCost
from truediv.db_trouble import passes
from truediv.engine_guard import stack
from truediv.quality_store import RunKey
from truediv.runs import Inventory, ReturnRead, Run
from truediv.unknown_cells import UnknownCell, new_in_map, save_crop, unknown_cells

LATE_KEPT = 300  # leituras esperando o banco; acima disto saem as passivas mais velhas que nenhum mapa usa
COST_UNREAD = "Custo não lido (banco travado)"


@dataclass(eq=False)  # a identidade é a `ref` da grade no tracker
class LateRead:
    """Uma leitura que espera o banco. `id`: já tem linha (só falta a ligação com o mapa)."""

    at: datetime
    source: str
    session_id: int | None
    inventory: Inventory
    cells: list[UnknownCell]
    pieces: tuple[UnidentifiedUnique, ...]
    grid_height: int
    id: int | None = None
    back: ReturnRead | None = None
    fresh: tuple[UnknownCell, ...] = ()  # células novas no mapa, decididas na hora da volta
    unnamed: tuple[UnidentifiedUnique, ...] = ()
    quantities: dict[str, str] = field(default_factory=dict)


class KnownStrategy:
    """O que o `CostDesk` lê do banco na entrada de um mapa, guardado do último estado completo da tela."""

    def __init__(self, store) -> None:
        self.kept = {key: store.setting(key) for key in ("active_profile", "tablet_uses")}
        self.found = store.profiles()
        self.changed: dict[str, str] = {}  # contagem dos tablets por gravar

    def setting(self, key: str) -> str | None:
        return self.kept.get(key)

    def profiles(self) -> list[dict]:
        return self.found

    def set_setting(self, key: str, value: str) -> None:
        self.kept[key] = self.changed[key] = value


def ref_id(ref: object) -> object:
    """Id no banco da `ref` de uma grade (a da leitura que esperou só existe depois de gravada)."""
    return ref.id if isinstance(ref, LateRead) else ref


class LateReadsMixin:
    """Usa `quality`, `recent_unknowns`, `crops`, `picks`, `store`, `tracker`, `session_id` e `log` do `Engine`."""

    _strategy: KnownStrategy | None = None

    @property
    def _late_reads(self) -> list[LateRead]:
        return self.__dict__.setdefault("_late_queue", [])

    def _db_failed(self, where: str, error: Exception) -> None:
        """A gravação falhou: desfaz a transação, abre o intervalo da tela e avisa com o nome certo do problema."""
        self._undo()
        trouble, guard = getattr(self, "db_trouble", None), getattr(self, "_engine_guard", None)
        if trouble is not None:
            trouble(error)
        if guard is not None:
            guard.report(where, error)

    def _undo(self) -> None:
        try:
            self.store.db.rollback()
        except sqlite3.Error:
            pass  # a conexão já está sem transação aberta

    # Leitura
    def _record_read(self, frame: np.ndarray, result: SnapshotResult, inventory: Inventory, source: str,
                     at: datetime, *, skip: frozenset[tuple[int, int]] = frozenset(),
                     quantities: dict[str, str] | None = None) -> object | None:
        """Grava a leitura antes do tracker: o id dela (ou a `LateRead`, se o banco não gravou) vai como `ref`."""
        try:
            cells = unknown_cells(frame, result, skip=skip)
        except (OSError, ValueError) as error:
            self.log(f"Leitura não gravada para conferência: {type(error).__name__}.\n{stack(error)}", show=False)
            return None
        read = LateRead(at, source, self.session_id, inventory, cells, tuple(getattr(self, "_last_unidentified", ())),
                        int(frame.shape[0]), quantities=quantities or {})
        quiet = getattr(self, "db_quiet", None)
        if self._late_reads or (quiet is not None and quiet()):  # há leitura esperando: esta entra depois dela
            return self._keep_late(read)
        try:
            self._insert_read(read)
        except sqlite3.Error as error:
            self._db_failed("gravação da leitura", error)
            return self._keep_late(read)
        return read.id

    def _insert_read(self, read: LateRead) -> None:
        read.id = self.quality.add_read(read.at, read.source, read.session_id, read.inventory, quantities=read.quantities)
        if getattr(self, "picks", None) is not None:
            self._keep_unidentified(read.id, read.pieces)  # únicos não identificados desta leitura (UniquesMixin)
        self.recent_unknowns.keep(read.id, read.cells)
        self._grid_heights = {read.id: read.grid_height}  # só a da última leitura importa

    def _keep_late(self, read: LateRead) -> LateRead:
        queue = self._late_reads
        queue.append(read)
        if len(queue) > LATE_KEPT:
            tracker = self.tracker
            used = {id(ref) for ref in (read, tracker._last_ref, tracker._baseline_ref, tracker._entry_baseline_ref)}
            used |= {id(late.back.base_ref) for late in queue if late.back is not None}
            spare = next((late for late in queue if late.back is None and id(late) not in used), None)
            if spare is not None:
                queue.remove(spare)
                self.log("Leitura passiva antiga descartada: há leituras demais esperando o banco.", show=False)
        return read

    def _after_read(self, ref: object | None) -> None:
        """Volta de mapa: a ligação da leitura com a entrada, as células não reconhecidas novas e o
        loot do mapa entram numa transação só (o commit é o do `RunStore.save`). Uma queda no meio
        deixa a entrada sem ligação, e ela é marcada como não lida quando a sessão volta a ser a
        ativa (`_settle_open_run`); nunca fica "lida" sem o loot ou sem o aviso dos itens não lidos."""
        back = self.tracker.last_return
        if ref is None or back is None:
            return
        fresh = self._fresh_cells(ref, back)
        if isinstance(ref, LateRead):  # entra com a leitura, na próxima gravação (`_persist`)
            ref.back, ref.fresh, ref.unnamed = back, tuple(fresh), tuple(self._fresh_unnamed(ref, back))
            return
        back = replace(back, base_ref=ref_id(back.base_ref))
        try:
            self._write_return(ref, back, fresh, self._grid_height(ref),
                               lambda: self._add_unidentified(ref, back), lambda: self._save_run(back.run))
        except Exception as error:  # noqa: BLE001 - banco, disco ou dado (previstos) ou não previsto (F8, com a pilha)
            if passes(error):
                unnamed = tuple(self._fresh_unnamed(ref, back))
                self._db_failed("conferência da volta", error)
                self._keep_late(LateRead(datetime.now().astimezone(), "volta", self.session_id, {}, [], (),
                                         self._grid_height(ref), ref, back, tuple(fresh), unnamed))
            else:
                self._evidence_lost(back, error)
            return
        if fresh:
            self.log(f"{len(fresh)} itens não reconhecidos neste mapa: confira na dashboard.", show=False)

    def _grid_height(self, read_id: int) -> int:
        return self.__dict__.get("_grid_heights", {}).get(read_id, 0)

    def _fresh_cells(self, ref: object, back: ReturnRead) -> list[UnknownCell]:
        if back.base_ref is None:  # sem base não dá para saber o que é novo; o mapa já fica "?"
            return []

        def cells(read: object) -> list[UnknownCell]:
            return read.cells if isinstance(read, LateRead) else self.recent_unknowns.of(read)
        after, before = cells(ref), cells(back.base_ref)
        fresh = new_in_map([c for c in after if c.pending_item_id is None],
                           [c for c in before if c.pending_item_id is None])
        # Uma diferença por item: usa o recorte da volta se houver, ou o da base.
        crops = {c.pending_item_id: c for c in (*before, *after) if c.pending_item_id}
        for index, (key, name) in enumerate(back.pending.items()):
            fresh.append(crops.get(key) or UnknownCell(-1, index, None, None, None, pending_item_id=key, name=name))
        return fresh

    def _fresh_unnamed(self, ref: object, back: ReturnRead) -> list[UnidentifiedUnique]:
        if getattr(self, "picks", None) is None:
            return []
        kept = self.__dict__.get("_unidentified_reads", {})

        def pieces(read: object) -> tuple:
            return read.pieces if isinstance(read, LateRead) else kept.get(read, ())
        return self._new_unidentified(pieces(ref), pieces(back.base_ref), back)

    def _write_return(self, read_id: int, back: ReturnRead, fresh, grid_height: int, unnamed, save) -> None:
        self.quality.link_return(read_id, back, commit=False)
        # O campo inteiro existente guarda 0 para quantidade pendente; a conferência o recebe como null.
        cells = []
        for index, cell in enumerate(fresh):
            name = f"{read_id}_{cell.row}_{cell.col}"
            if cell.pending_item_id:
                name = f"{name}_quantity_{index}"
            image = str(save_crop(cell, self.crops, name)) if cell.crop is not None else ""
            cells.append((cell.row, cell.col, cell.quantity or 0, image))
        if cells:
            key: RunKey = (back.run.started_at.isoformat(), back.run.seed)
            self.quality.add_unknowns(read_id, key, back.entry, cells, grid_height, commit=False,
                                      waystones=frozenset((c.row, c.col) for c in fresh if c.waystone),
                                      suggestions=[(c.pending_item_id, c.name) for c in fresh])
        if getattr(self, "picks", None) is not None:
            unnamed()
        save()
        if cells:
            self.quality.wrote((back.run.started_at.isoformat(), back.run.seed), len(cells))

    def _save_run(self, run: Run) -> None:
        """Grava o mapa e, com ele, o que estiver na transação aberta (o commit é o do `RunStore.save`)."""
        self._save_reviewable_run(run, self.session_id)

    def _save_reviewable_run(self, run: Run, session_id: int | None) -> None:
        if run.consumption_reviews:
            self.store.save(run, session_id, review_image=self._consumption_image)
        else:
            self.store.save(run, session_id)

    def _consumption_image(self, review: QuantityReview) -> str:
        read_id = ref_id(review.ref)
        cells = review.ref.cells if isinstance(review.ref, LateRead) else self.recent_unknowns.of(read_id)
        cell = next((cell for cell in cells if cell.pending_item_id == review.key and cell.crop is not None
                     and (review.cell is None or (cell.row, cell.col) == review.cell)), None)
        if cell is None or read_id is None:
            return ""
        return str(save_crop(cell, self.crops, f"{read_id}_{cell.row}_{cell.col}_consumption_{review.side}"))

    def _evidence_lost(self, back: ReturnRead | None, error: Exception) -> None:
        self._undo()
        if back is not None and back.base_fresh:  # sem a evidência a entrada não fica lida (a sem base já está marcada)
            back.run.missing_segments += 1
        self.tracker.version += 1
        detail = "" if isinstance(error, (sqlite3.Error, OSError, ValueError)) else "\n" + stack(error)
        self.log(f"Conferência da volta não gravada: {type(error).__name__}. Entrada marcada.{detail}", show=False)

    # O que ficou esperando
    def _flush_late(self, *, strict: bool = False) -> bool:
        """Grava o que esperava o banco, na ordem. False: ainda não deu (travado ou cheio); nada saiu da fila."""
        strategy = self._strategy
        if strategy is not None and strategy.changed:
            try:
                for key, value in strategy.changed.items():
                    self.store.set_setting(key, value)
            except sqlite3.Error as error:
                if strict:
                    self._undo()
                    raise
                self._db_failed("contagem dos tablets", error)
                return False
            strategy.changed = {}
        queue = self._late_reads
        while queue:
            late = queue[0]
            try:
                self._write_late(late)
            except Exception as error:  # noqa: BLE001 - o que passa espera; o resto marca a entrada, com a pilha
                if passes(error):
                    if strict:
                        self._undo()
                        raise
                    self._db_failed("leitura guardada", error)
                    return False
                self._evidence_lost(late.back, error)
            queue.pop(0)
        return True

    def _write_late(self, late: LateRead) -> None:
        if late.id is None:
            self._insert_read(late)
        if late.back is None:
            return
        back = replace(late.back, base_ref=ref_id(late.back.base_ref))
        key = (back.run.started_at.isoformat(), back.run.seed)
        self._write_return(late.id, back, late.fresh, late.grid_height,
                           lambda: self.picks.add_pieces(key, back.entry, list(late.unnamed), commit=False),
                           lambda: self._save_reviewable_run(back.run, late.session_id))

    def _late_cells(self, key: RunKey) -> int:
        """Células não reconhecidas de um mapa que ainda esperam o banco."""
        return sum(len(late.fresh) for late in self._late_reads
                   if late.back is not None and (late.back.run.started_at.isoformat(), late.back.run.seed) == key)

    def _forget_waiting(self, session_id: int) -> None:
        """Sessão excluída pelo jogador: o que esperava o banco nela não volta a ser gravado."""
        self._late_reads[:] = [late for late in self._late_reads if late.session_id != session_id]
        unsaved = self.__dict__.get("_unsaved") or {}
        self._unsaved = {key: value for key, value in unsaved.items() if value[1] != session_id}

    # Custo da entrada
    def _map_cost(self) -> RunCost | None:
        """Custo do mapa novo (`CostDesk.entry_cost`). Sem o banco, o da última estratégia lida."""
        quiet = getattr(self, "db_quiet", None)
        waiting = self._strategy is not None and self._strategy.changed  # usos que o banco ainda não tem: conta na memória
        if not waiting and (quiet is None or not quiet()):
            try:
                return self.costs.entry_cost()
            except sqlite3.Error as error:
                self._db_failed("custo do mapa", error)
        if self._strategy is None:
            return RunCost("profile", [CostLine(COST_UNREAD, 1, 0.0, unpriced=True)])
        desk = CostDesk(self._strategy, self.catalog)
        desk.extra_price = self.costs.extra_price
        return desk.entry_cost()
