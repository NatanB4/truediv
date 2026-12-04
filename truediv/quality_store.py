"""Leituras do inventário e células não reconhecidas, no mesmo SQLite das runs.

Serve à confiança do lucro: cada leitura fica gravada (para escolher a base de um mapa
depois que ele acabou) e as células que o leitor não reconheceu numa volta de mapa ficam
à vista, com o recorte, até o usuário rotular ou descartar.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import sqlite3

from truediv import db_schema
from truediv.consumption_review import difference
from truediv.costs import RunCost
from truediv.messages import message_text
from truediv.run_check import BROKEN, READABLE, BadText, aware, rows as clean_rows
from truediv.quotes import (Stack, attach, dump_inventory, dump_pairs, dump_quotes, inventory_from_json, stack_from_json,
                            stack_json, usable_unit, whole)
from truediv.runs import Inventory, ReturnRead, counted, value_of

READS_KEPT_DAYS = 45  # leituras soltas (sem mapa) mais velhas que isso saem do banco


class StaleCorrection(ValueError):
    """A evidência no banco não está mais no estado que a correção esperava (já aplicada ou desfeita)."""


class CellStatus(StrEnum):
    PENDING = "pending"  # à vista, esperando o usuário
    LABELED = "labeled"  # o usuário disse qual item é; entrou no loot do mapa
    DISMISSED = "dismissed"  # o usuário disse que não conta (aviso descartado)


class BaseKind(StrEnum):
    FRESH = "fresh"  # leitura no Hideout depois da volta anterior
    STALE = "stale"  # base velha
    NONE = "none"  # sem base: o loot da entrada ficou de fora


RunKey = tuple[str, int]
_STATUSES = frozenset(status.value for status in CellStatus)


@dataclass(frozen=True)
class EntryRead:
    """A leitura que fechou uma entrada de um mapa, com a base usada e a escolhida à mão."""

    read_id: int
    entry: int
    at: str
    entered_at: str | None
    inventory: Inventory
    base_read_id: int | None
    base_kind: BaseKind
    loot: Inventory
    manual_read_id: int | None
    manual_loot: Inventory | None
    session_id: int | None = None  # sessão em que a leitura foi feita: as bases possíveis são só dela
    reviewed_quantities: frozenset[str] = frozenset()

    @property
    def current_loot(self) -> Inventory:
        return self.manual_loot if self.manual_loot is not None else self.automatic_loot

    @property
    def automatic_loot(self) -> Inventory:
        # O que foi encaminhado à conferência entra apenas pelo rótulo do jogador, mesmo ao trocar a base.
        return {key: stack for key, stack in self.loot.items() if key not in self.reviewed_quantities}


def _utc(at: datetime) -> str:
    """Horas das leituras em UTC: a comparação de texto ordena certo mesmo com troca de fuso."""
    return at.astimezone(UTC).isoformat()


def _load(raw: str | None) -> Inventory:
    return inventory_from_json(json.loads(raw or "{}"))


def _legible(rows: list[tuple], build: Callable[[tuple], object] = tuple) -> list:
    """Cada linha de leitura ou de célula por `build`. Com texto que não é UTF-8, ou valor que não se lê, é recusada: o
    loot e a base de um mapa nunca saem de texto trocado. `sqlite3.DataError` é erro tratado em todos os que chamam."""
    if any(isinstance(value, BadText) for row in rows for value in row):
        raise sqlite3.DataError("texto ilegível numa leitura")
    try:
        return [build(row) for row in rows]
    except BROKEN as error:
        raise sqlite3.DataError("valor ilegível numa leitura") from error


def unread(db: sqlite3.Connection, run: tuple[str, int]) -> bool:
    """Alguma leitura do mapa tem pilha que não se lê inteira: o mapa que ficou aberto não abre como confirmado."""
    try:
        rows = db.execute("""SELECT inventory_json, loot_json, manual_loot_json, at, entered_at, base_kind, entry, base_read_id,
                                    manual_read_id, session_id
                             FROM inventory_reads WHERE run_started_at = ? AND run_seed = ?""", run).fetchall()
        return not all(_legible(rows, lambda r: all(
            whole(stack) for raw in r[:3] for stack in json.loads(raw or "{}").values()) and bool(BaseKind(r[5]))))
    except sqlite3.OperationalError:
        raise  # travado ou preso agora: não é leitura ilegível, e a marca ficaria gravada num mapa sadio
    except sqlite3.Error:
        return True


def _labeled(cell: dict) -> dict:
    """A célula como se lê: o rótulo com preço ilegível vira pilha sem cotação (unidade 0 sem lote, quotes.py)."""
    if cell["status"] == CellStatus.LABELED and not cell["waystone"] and usable_unit(cell["label_unit"]) is None:
        cell["label_unit"] = 0.0
    return cell


def cell_label_stack(cell: dict) -> Stack:
    """Pilha gravada junto com o rótulo da Waystone. Rótulos antigos só guardavam a unidade."""
    if cell["label_stack"] is not None:
        try:
            return stack_from_json(json.loads(cell["label_stack"]))
        except BROKEN:
            return Stack(cell["label_quantity"], 0.0)
    return Stack(cell["label_quantity"], usable_unit(cell["label_unit"]) or 0.0)


def _dated(started_at: object) -> bool:
    try:
        return aware(started_at) is not None
    except BROKEN:
        return False


class QualityStore:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        db_schema.ensure_quality_tables(self.db)  # banco aberto sem o RunStore (demo, testes)
        self.version = 0  # muda a cada rótulo, descarte ou base escolhida
        self._counts: dict[RunKey, dict[str, int]] | None = None
        self._known: dict[RunKey, dict[str, int]] = {}  # as últimas células lidas (`known_counts`)
        self._wrote: dict[RunKey, int] = {}  # as que ficaram à vista depois dessa leitura (`wrote`)
        self._written: set[RunKey] = set()  # e os mapas de todas elas, mesmo depois de lidas (`written`)
        self._lost: list[int | None] = []  # a sessão de cada célula cujo mapa não se lê (`counts` preenche)
        self._manual: set[RunKey] | None = None
        if (level := getattr(db, "level", None)) is not None:
            level.cells = self.counts  # o nível do lucro (run_level.py) sai das mesmas células que o selo da lista

    def _changed(self) -> None:
        """Quem grava ou apaga leituras e células por fora (sessão excluída, únicos) também chama: os caches daqui e
        os de confiança (`version`) não podem falar de linha que não existe mais."""
        self.version += 1
        self._counts = self._manual = None

    # Leituras
    def add_read(self, at: datetime, source: str, session_id: int | None, inventory: Inventory,
                 *, quantities: dict[str, str] | None = None) -> int:
        """Grava uma leitura; o id vira a `ref` da grade no tracker."""
        cursor = self.db.execute(
            """INSERT INTO inventory_reads (at, source, session_id, inventory_json, value_divine, pending_quantities)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (_utc(at), source, session_id, dump_inventory(inventory), value_of(inventory),
             json.dumps(quantities) if quantities else None))
        self.db.commit()
        return int(cursor.lastrowid)

    def link_return(self, read_id: int, back: ReturnRead, commit: bool = True) -> None:
        """Liga a leitura à entrada do mapa que ela fechou, com a base e o loot calculados.
        `commit=False`: fica na transação aberta, para entrar junto com a run (`RunStore.save`)."""
        kind = BaseKind.NONE if back.base_ref is None else BaseKind.FRESH if back.base_fresh else BaseKind.STALE
        self.db.execute(
            """UPDATE inventory_reads SET run_started_at = ?, run_seed = ?, entry = ?, entered_at = ?,
                      base_read_id = ?, base_kind = ?, loot_json = ? WHERE id = ?""",
            (back.run.started_at.isoformat(), back.run.seed, back.entry,
             _utc(back.entered_at) if back.entered_at else None,
             back.base_ref if isinstance(back.base_ref, int) else None, kind.value, dump_inventory(back.loot), read_id))
        if commit:
            self.db.commit()

    def entries(self, run: RunKey) -> list[EntryRead]:
        reviewed: dict[int, set[str]] = {}
        for entry, key in self.db.execute(
            """SELECT entry, suggested_id FROM unknown_cells
               WHERE run_started_at = ? AND run_seed = ? AND suggested_id IS NOT NULL
               AND consumption_review IS NULL""", run):
            reviewed.setdefault(entry, set()).add(key)
        rows = self.db.execute(
            """SELECT id, entry, at, entered_at, inventory_json, base_read_id, base_kind, loot_json,
                      manual_read_id, manual_loot_json, session_id
               FROM inventory_reads WHERE run_started_at = ? AND run_seed = ? ORDER BY entry""", run).fetchall()
        return _legible(rows, lambda r: EntryRead(
            r[0], r[1], r[2], r[3], _load(r[4]), r[5], BaseKind(r[6]), _load(r[7]), r[8],
            _load(r[9]) if r[9] is not None else None, r[10], frozenset(reviewed.get(r[1], ()))))

    def candidates(self, entry: EntryRead, run: RunKey, limit: int = 6) -> list[dict]:
        """Leituras de antes da entrada no mapa, mais novas primeiro: as bases possíveis.

        Só as da sessão da entrada (sessão nova começa do zero: a grade de outra sessão não é base
        dela, e leitura sem sessão não tem base possível) e só do contexto dela (`_context_start`):
        uma leitura de antes da entrada anterior em mapa poria neste mapa o loot do mapa anterior."""
        floor = self._context_start(entry, run) if entry.session_id is not None else None
        if floor is None:
            return []
        rows = self.db.execute(
            """SELECT id, at, source, value_divine, inventory_json FROM inventory_reads
               WHERE at < ? AND at >= ? AND id != ? AND session_id = ? ORDER BY at DESC LIMIT ?""",
            (entry.entered_at or entry.at, floor, entry.read_id, entry.session_id, limit)).fetchall()
        return _legible(rows, lambda r: {"read_id": r[0], "at": r[1], "source": r[2], "inventory": (bag := _load(r[4])),
                                         "value_divine": value_of(bag) if usable_unit(r[3]) is None else r[3]})

    def _context_start(self, entry: EntryRead, run: RunKey) -> str | None:
        """De quando em diante uma leitura pode ser base da entrada: a volta lida anterior da sessão ou,
        se a entrada anterior em mapa ficou sem leitura, o começo dela (leituras de antes dela não
        têm o loot desse mapa). None: não dá para saber quando ela começou (reentrada sem leitura no
        mapa anterior), então nenhuma leitura é oferecida."""
        before, session = entry.entered_at or entry.at, entry.session_id
        linked = self.db.execute(
            """SELECT MAX(at) FROM inventory_reads
               WHERE session_id = ? AND run_started_at IS NOT NULL AND at < ? AND id != ?""",
            (session, before, entry.read_id)).fetchone()[0] or ""
        started = run[0]  # reentrada: a entrada anterior é deste mapa, que começou aqui
        if entry.entry == 1:  # primeira entrada: a anterior é a última do mapa anterior da sessão
            previous = self.db.execute(
                """SELECT started_at, seed, entries FROM runs WHERE session_id = ? AND started_at < ?
                   ORDER BY started_at DESC LIMIT 1""", (session, run[0])).fetchone()
            if previous is None:
                return linked
            started, seed, entries = previous
            read = self.db.execute("SELECT 1 FROM inventory_reads WHERE run_started_at = ? AND run_seed = ? AND entry = ?",
                                   (started, seed, entries)).fetchone()
            if read is None and (not isinstance(entries, int) or entries > 1):
                return None
        try:
            return max(linked, _utc(aware(started)))
        except (ValueError, TypeError, OverflowError, OSError):  # mapa anterior de data gravada ilegível
            return None

    def last_read_at(self, session_id: int | None, since: datetime) -> datetime | None:
        """A leitura mais recente da sessão a partir de `since` (o motor estava de pé nesse instante)."""
        if session_id is None:
            return None
        rows = self.db.execute("SELECT MAX(at) FROM inventory_reads WHERE session_id = ? AND at >= ?",
                               (session_id, _utc(since))).fetchall()
        return _legible(rows, lambda row: datetime.fromisoformat(row[0]) if row[0] else None)[0]

    def read_inventory(self, read_id: int) -> tuple[str, Inventory] | None:
        rows = self.db.execute("SELECT at, inventory_json FROM inventory_reads WHERE id = ?", (read_id,)).fetchall()
        return next(iter(_legible(rows, lambda row: (row[0], _load(row[1])))), None)

    def pending_quantities(self, read_id: int) -> dict[str, str]:
        rows = self.db.execute("SELECT pending_quantities FROM inventory_reads WHERE id = ?", (read_id,)).fetchall()

        def load(row):
            values = json.loads(row[0] or "{}")
            if not isinstance(values, dict) or any(not isinstance(name, str) or not name for name in values.values()):
                raise ValueError("quantidades pendentes ilegíveis")
            return values

        return next(iter(_legible(rows, load)), {})

    def manual_bases(self) -> set[RunKey]:
        """Mapas com a base escolhida à mão. Guardado até a próxima correção: a consulta lê a tabela toda das
        leituras, e a confiança de cada mapa do histórico pergunta por ela."""
        if self._manual is None:
            rows = self.db.execute(
                "SELECT DISTINCT run_started_at, run_seed FROM inventory_reads WHERE manual_read_id IS NOT NULL").fetchall()
            self._manual = {(r[0], r[1]) for r in rows}
        return self._manual

    def prune(self, now: datetime) -> None:
        """Leituras sem mapa e velhas saem; as que fecharam entradas e as usadas como base ficam."""
        limit = _utc(now - timedelta(days=READS_KEPT_DAYS))
        self.db.execute(
            """DELETE FROM inventory_reads WHERE run_started_at IS NULL AND at < ?
               AND id NOT IN (SELECT base_read_id FROM inventory_reads WHERE base_read_id IS NOT NULL)
               AND id NOT IN (SELECT manual_read_id FROM inventory_reads WHERE manual_read_id IS NOT NULL)""",
            (limit,))
        self.db.commit()

    # Células não reconhecidas
    def add_unknowns(self, read_id: int, run: RunKey, entry: int, cells: list[tuple[int, int, int, str]],
                     grid_height: int = 0, commit: bool = True,
                     *, waystones: frozenset[tuple[int, int]] = frozenset(),
                     suggestions: list[tuple[str | None, str | None]] | None = None) -> None:
        """`cells`: (linha, coluna, quantidade lida, caminho do recorte); `grid_height`: altura da grade em px."""
        self.db.executemany(
            """INSERT INTO unknown_cells (read_id, run_started_at, run_seed, entry, row, col, quantity, image,
                                          grid_height, waystone, suggested_id, suggested_name)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(read_id, *run, entry, row, col, qty, image, grid_height, not item_id and (row, col) in waystones, item_id, name)
             for (row, col, qty, image), (item_id, name) in zip(cells, suggestions or [(None, None)] * len(cells), strict=True)])
        if commit:
            self.db.commit()
        self._changed()

    def cells(self, run: RunKey) -> list[dict]:
        rows = self.db.execute(
            """SELECT id, entry, row, col, quantity, image, status, item_id, label_quantity, label_unit,
                      waystone, label_stack, suggested_id, suggested_name, consumption_review
               FROM unknown_cells WHERE run_started_at = ? AND run_seed = ? ORDER BY entry, row, col""", run).fetchall()
        keys = ("id", "entry", "row", "col", "quantity", "image", "status", "item_id", "label_quantity", "label_unit",
                "waystone", "label_stack", "suggested_id", "suggested_name", "consumption_review")
        return [_labeled(dict(zip(keys, row))) for row in rows]

    def cell(self, cell_id: int) -> dict | None:
        rows = self.db.execute(
            """SELECT id, run_started_at, run_seed, entry, quantity, image, status, item_id, label_quantity, label_unit,
                      grid_height, waystone, label_stack, suggested_id, consumption_review
               FROM unknown_cells WHERE id = ?""", (cell_id,)).fetchall()
        keys = ("id", "started_at", "seed", "entry", "quantity", "image", "status", "item_id", "label_quantity",
                "label_unit", "grid_height", "waystone", "label_stack", "suggested_id", "consumption_review")
        return next(iter(_legible(rows, lambda row: _labeled(dict(zip(keys, row))))), None)

    def counts(self) -> dict[RunKey, dict[str, int]]:
        """Por mapa: células à vista, rotuladas e descartadas. A de situação ilegível conta como à vista, e a de mapa
        ilegível, nos que podem ser o dela (`_maps_of`) ou, sem nenhum, no conjunto da sessão (`lost_cells`): o lucro
        nunca sai firme por causa de uma célula que não se lê."""
        if self._counts is None:
            rows = self.db.execute(
                """SELECT read_id, run_started_at, run_seed, status, COUNT(*) FROM unknown_cells
                   WHERE consumption_review IS NULL
                   GROUP BY read_id, run_started_at, run_seed, status""").fetchall()
            counts: dict[RunKey, dict[str, int]] = {}
            self._lost = []
            for read_id, started_at, seed, status, count in rows:
                maps = self._maps_of(started_at, seed)
                status = status if status in _STATUSES else CellStatus.PENDING.value
                for key in maps:
                    counts.setdefault(key, {s.value: 0 for s in CellStatus})[status] += count
                if not maps:
                    session = self.db.execute("SELECT session_id FROM inventory_reads WHERE id = ?", (read_id,)).fetchone()
                    self._lost += [session[0] if session else None] * count
            self._counts = self._known = counts
            self._wrote = {}
        return self._counts

    def wrote(self, run: RunKey, cells: int) -> None:
        """`cells` células acabaram de ficar à vista (gravadas, ou uma correção desfeita). Até a próxima leitura
        (`counts`) `known_counts` as soma, para a tela não falar de um banco que não as tem."""
        self._written.add(run)
        if cells and self._counts is None:
            self._wrote[run] = self._wrote.get(run, 0) + cells

    def known_counts(self) -> tuple[dict[RunKey, dict[str, int]], bool]:
        """`counts` sem tocar no banco: as últimas células lidas, e se nada mudou depois dessa leitura."""
        known = dict(self._known)
        for run, cells in self._wrote.items():
            found = known.get(run, {})
            known[run] = {**found, CellStatus.PENDING.value: found.get(CellStatus.PENDING.value, 0) + cells}
        return known, self._counts is not None

    def written(self) -> dict[RunKey, dict[str, int]]:
        """As células à vista só dos mapas em que este processo gravou (`wrote`): o que ele mesmo sabe sem o banco."""
        known, _ = self.known_counts()
        return {run: known[run] for run in self._written if run in known}

    def known_lost(self, session_id: int | None) -> int:
        """`lost_cells` sem tocar no banco: as últimas lidas."""
        return sum(1 for session in self._lost if session_id is None or session in (session_id, None))

    def _maps_of(self, started_at: object, seed: object) -> list[RunKey]:
        """O mapa de uma célula; se o início ou o seed gravado nela não se lê, os mapas que têm o outro."""
        dated, whole = _dated(started_at), isinstance(seed, int)
        if dated and whole:
            return [(started_at, seed)]
        column, value = ("seed", seed) if whole else ("started_at", started_at if dated else None)
        return self.db.execute(f"SELECT started_at, seed FROM runs WHERE {column} = ?", (value,)).fetchall()

    def lost_cells(self, session_id: int | None) -> int:
        """Células cujo mapa não se lê, na sessão (None = todas). A que nem a sessão se sabe conta em todas."""
        self.counts()
        return sum(1 for session in self._lost if session_id is None or session in (session_id, None))

    # Runs fora do tracker (mapas já fechados)
    def update_run(self, run: RunKey, loot: Inventory, missing: int, stale: list[int], *,
                   consumption: tuple[Inventory, bool] | None = None, cost: RunCost | None = None) -> bool:
        row = self._run(run, "excluded_json")
        if row is None:
            return False
        counted_loot = counted(loot, json.loads(row[0] or "[]"))
        values = {"loot_json": dump_pairs(loot), "loot_divine": value_of(counted_loot), "missing_segments": missing,
                  "stale_entries_json": json.dumps(stale), "quotes_json": dump_quotes(loot)}
        if consumption is not None:
            consumed, pending = consumption
            values.update(consumed_json=dump_inventory(consumed), consumption_pending=int(pending))
        if cost is not None:
            values["cost_json"] = json.dumps(cost.to_dict())
        check = getattr(self.db, "check", None)  # a coluna ilegível que não mudou fica como está no banco
        for name in check.kept(run, values) if check is not None else ():
            del values[name]
        self.db.execute(f"UPDATE runs SET {', '.join(f'{name} = ?' for name in values)} WHERE started_at = ? AND seed = ?",
                        (*values.values(), *run))
        self.db.commit()
        return True

    def _run(self, run: RunKey, *names: str) -> tuple | None:
        """As colunas de um mapa, como a lista as lê; None se ele não existe ou não dá para somar (run_check.py)."""
        usable = READABLE if hasattr(self.db, "check") else "1"
        names = ("started_at", "seed", *names)
        found = self.db.execute(f"SELECT {', '.join(names)} FROM runs WHERE started_at = ? AND seed = ? AND {usable}",
                                run).fetchall()
        return clean_rows(self.db, names, found)[0][2:] if found else None

    def run_state(self, run: RunKey) -> tuple[Inventory, int, list[int]] | None:
        row = self._run(run, "loot_json", "missing_segments", "stale_entries_json", "quotes_json")
        return (attach(json.loads(row[0]), row[3]), row[1], json.loads(row[2] or "[]")) if row else None

    def run_cost(self, run: RunKey) -> RunCost | None:
        row = self._run(run, "cost_json")
        return RunCost.from_json(row[0]) if row else None

    def consumption_change(self, run: RunKey, previous: dict) -> tuple[Inventory, Inventory, Inventory, bool]:
        """Depois de gravar a evidência, recalcula apenas o item e a entrada do rótulo."""
        key = previous["suggested_id"]
        rows = [cell for cell in self.cells(run) if cell["consumption_review"] is not None]
        group = [cell for cell in rows if cell["entry"] == previous["entry"] and cell["suggested_id"] == key]

        def calculate(cells):
            return difference(key, [(cell["consumption_review"],
                                     cell_label_stack(cell) if cell["status"] == CellStatus.LABELED else None)
                                    for cell in cells])

        old = calculate([previous if cell["id"] == previous["id"] else cell for cell in group])
        new = calculate(group)
        saved = self._run(run, "consumed_json", "consumption_untracked")
        if saved is None:
            raise ValueError(message_text("engine.unique.run_missing"))
        consumed, untracked = saved
        pending = bool(untracked) or any(cell["status"] != CellStatus.LABELED for cell in rows)
        return _load(consumed), old, new, pending

    # Correções com evidência: a run e a evidência entram na mesma transação, ou nenhuma entra.
    def _correct(self, evidence: str, params: tuple, write_run: Callable[[], object] | None = None) -> int | None:
        """Grava a evidência de uma correção e, com `write_run`, a run corrigida, numa transação só.

        O UPDATE da evidência abre a transação e só casa com o estado esperado (`... AND status = ?`):
        repetir a mesma correção não muda nada. `write_run` grava a run e fecha a transação com o
        commit dele (`RunStore.save` ou `update_run`, que só fazem commit no fim); qualquer falha
        desfaz as duas gravações, então não existe "lucro editado com a evidência por atualizar".
        Devolve o `lastrowid` da evidência (o id da linha, quando ela é um INSERT)."""
        self.db.commit()  # nada pendente de antes entra nesta transação
        try:
            cursor = self.db.execute(evidence, params)
            if cursor.rowcount != 1:
                raise StaleCorrection(message_text("engine.quality.correction_stale"))
            if write_run is not None and write_run() is False:
                raise ValueError(message_text("engine.unique.run_missing"))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self._changed()
        return cursor.lastrowid

    def label_cell(self, cell_id: int, at: datetime, item_id: str, quantity: int, unit: float | None,
                   write_run: Callable[[], object], *, stack: Stack | None = None) -> None:
        """Célula à vista → rotulada, junto com o loot do mapa que ganhou o item."""
        self._correct(
            """UPDATE unknown_cells SET status = ?, item_id = ?, label_quantity = ?, label_unit = ?, label_stack = ?,
                      changed_at = ?
               WHERE id = ? AND status = ?""",
            (CellStatus.LABELED.value, item_id, quantity, unit, json.dumps(stack_json(stack)) if stack else None,
             _utc(at), cell_id, CellStatus.PENDING.value), write_run)

    def dismiss_cell(self, cell_id: int, at: datetime) -> None:
        self._correct("UPDATE unknown_cells SET status = ?, changed_at = ? WHERE id = ? AND status = ?",
                      (CellStatus.DISMISSED.value, _utc(at), cell_id, CellStatus.PENDING.value))

    def restore_cell(self, cell_id: int, was: str, at: datetime, write_run: Callable[[], object] | None = None,
                     *, run: RunKey | None = None, consumption: bool = False) -> None:
        """Célula de volta para conferir; `write_run` tira do mapa o item que o rótulo tinha posto."""
        if run is None and (found := self.cell(cell_id)) is not None:
            run = found["started_at"], found["seed"]
        self._correct(
            """UPDATE unknown_cells SET status = ?, item_id = NULL, label_quantity = NULL, label_unit = NULL, label_stack = NULL,
                      changed_at = ? WHERE id = ? AND status = ?""",
            (CellStatus.PENDING.value, _utc(at), cell_id, was), write_run)
        if run is not None and not consumption:
            self.wrote(run, 1)

    def set_manual_base(self, read_id: int, manual_read_id: int | None, loot: Inventory | None,
                        was: int | None, write_run: Callable[[], object], *,
                        run: RunKey | None = None, entry: int = 0, review: dict[str, str] | None = None) -> None:
        """Base escolhida à mão (ou de volta à automática, com None); `was`: a escolha gravada até aqui."""
        def write():
            if review and run is not None:
                cells = [(-1, index, 0, "") for index in range(len(review))]
                self.add_unknowns(read_id, run, entry, cells, commit=False, suggestions=list(review.items()))
            return write_run()

        self._correct(
            "UPDATE inventory_reads SET manual_read_id = ?, manual_loot_json = ? WHERE id = ? AND manual_read_id IS ?",
            (manual_read_id, dump_inventory(loot) if loot is not None else None, read_id, was), write)
        if review and run is not None:
            self.wrote(run, len(review))
