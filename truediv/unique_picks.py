"""Únicos não identificados de cada mapa e o nome que o jogador escolheu (tabela `unique_picks`, v5).

O leitor marca a peça única sem nome confiável com a chave `contracts.UNIDENTIFIED_UNIQUE_KEY`, sem valor.
Cada peça que entra no loot de um mapa ganha uma linha aqui, com as sugestões do leitor (`candidates`, que
podem estar todas erradas). Quando o jogador escolhe o nome, a linha passa a "named" e guarda as duas pilhas
trocadas no loot: a do não identificado que saiu e a do `unique:<nome>` que entrou, com a cotação da hora.
Desfazer devolve a troca com essas mesmas pilhas.

A quantidade de não identificados no loot é a verdade: mapa antigo (ou com a base trocada à mão) pode ter
peças sem linha, e o jogador escolhe do mesmo jeito, sem sugestões.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
import json

from truediv import db_schema
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY, UnidentifiedUnique
from truediv.quality_store import QualityStore, RunKey, _legible as legible
from truediv.quotes import Stack, combined, removed, stack_from_json, stack_json

UNIQUE_PREFIX = "unique:"
MAX_CANDIDATES = 4


class PickStatus(StrEnum):
    PENDING = "pending"  # à vista, esperando o jogador dizer o nome
    NAMED = "named"  # o jogador escolheu; o `unique:<nome>` está no loot no lugar do não identificado


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _same_piece(a: UnidentifiedUnique, b: UnidentifiedUnique) -> bool:
    return (a.row, a.col, a.width, a.height, a.candidates[:1]) == (b.row, b.col, b.width, b.height, b.candidates[:1])


def new_pieces(after: tuple, base: tuple, gained: int) -> list[UnidentifiedUnique]:
    """As `gained` peças da volta que são loot: primeiro as que não estavam na base (cada peça da base casa
    uma vez só); se faltar (o jogador mexeu na bolsa), completa com as outras da volta."""
    left, fresh, kept = list(base), [], []
    for piece in after:
        match = next((i for i, old in enumerate(left) if _same_piece(piece, old)), None)
        if match is None:
            fresh.append(piece)
        else:
            kept.append(left.pop(match))
    return (fresh + kept)[:max(gained, 0)]


def translate(inventory: dict, named: list[tuple[str, Stack, Stack]]) -> dict:
    """O inventário com os não identificados já trocados pelos nomes escolhidos (um por peça, na ordem)."""
    unknown = inventory.get(UNIDENTIFIED_UNIQUE_KEY)
    if unknown is None or not named:
        return inventory
    result = dict(inventory)
    for item_id, stack, gone in named[:unknown.quantity]:
        left = result.get(UNIDENTIFIED_UNIQUE_KEY)
        if left is None:
            break
        rest = removed(left, gone)
        if rest is None:
            del result[UNIDENTIFIED_UNIQUE_KEY]
        else:
            result[UNIDENTIFIED_UNIQUE_KEY] = rest
        result[item_id] = combined(result[item_id], stack) if item_id in result else stack
    return result


class UniquePicks:
    """Linhas de `unique_picks` no mesmo SQLite das runs. As trocas no loot entram na mesma transação da
    linha (`QualityStore._correct`): ou as duas gravam, ou nenhuma."""

    def __init__(self, quality: QualityStore) -> None:
        self.quality = quality
        self.db = quality.db
        db_schema.ensure_unique_pick_tables(self.db)  # banco aberto sem o RunStore (demo, testes)
        self._pending: dict[RunKey, list[dict]] | None = None
        self._seen = -1

    @property
    def version(self) -> int:
        return self.quality.version

    def add_pieces(self, run: RunKey, entry: int | None, pieces: list[UnidentifiedUnique], *, commit: bool = True) -> None:
        for piece in pieces:
            self.db.execute(
                """INSERT INTO unique_picks (run_started_at, run_seed, entry, row, col, width, height, candidates_json,
                                             confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (*run, entry, piece.row, piece.col, piece.width, piece.height,
                 json.dumps(list(piece.candidates[:MAX_CANDIDATES]), ensure_ascii=False), piece.confidence))
        if commit:
            self.db.commit()
        if pieces:
            self.quality._changed()

    def get(self, pick_id: object) -> dict | None:
        if not isinstance(pick_id, int) or isinstance(pick_id, bool):
            return None
        rows = self.db.execute(
            """SELECT id, run_started_at, run_seed, entry, row, col, width, height, candidates_json, confidence, status,
                      item_id, stack_json, removed_json FROM unique_picks WHERE id = ?""", (pick_id,)).fetchall()
        return next(iter(legible(rows, _record)), None)

    def pending(self, run: RunKey) -> list[dict]:
        """Peças à vista de um mapa, na ordem em que entraram (cache refeito a cada mudança)."""
        if self._pending is None or self._seen != self.version:
            rows = self.db.execute(
                """SELECT id, run_started_at, run_seed, entry, row, col, width, height, candidates_json, confidence, status,
                          item_id, stack_json, removed_json FROM unique_picks WHERE status = ? ORDER BY id""",
                (PickStatus.PENDING.value,)).fetchall()
            found: dict[RunKey, list[dict]] = {}
            for row in rows:
                record = _record(row)
                found.setdefault((record["started_at"], record["seed"]), []).append(record)
            self._pending, self._seen = found, self.version
        return self._pending.get(run, [])

    def named(self, run: RunKey, entry: int | None = None) -> list[tuple[str, Stack, Stack]]:
        """Trocas já feitas num mapa (as da entrada pedida primeiro, depois as sem entrada): (chave, entrou, saiu)."""
        rows = self.db.execute(
            """SELECT entry, item_id, stack_json, removed_json FROM unique_picks
               WHERE run_started_at = ? AND run_seed = ? AND status = ? ORDER BY id""",
            (*run, PickStatus.NAMED.value)).fetchall()
        rows = [r for r in rows if r[0] == entry] + [r for r in rows if r[0] is None and entry is not None]
        return legible(rows, lambda r: (r[1], stack_from_json(json.loads(r[2])), stack_from_json(json.loads(r[3]))))

    def name(self, pick_id: int, at: datetime, item_id: str, stack: Stack, gone: Stack,
             write_run: Callable[[], object]) -> None:
        """Peça pendente → com nome, junto com o loot do mapa trocado."""
        self.quality._correct(
            """UPDATE unique_picks SET status = ?, item_id = ?, stack_json = ?, removed_json = ?, changed_at = ?
               WHERE id = ? AND status = ?""",
            (PickStatus.NAMED.value, item_id, json.dumps(stack_json(stack)), json.dumps(stack_json(gone)), _utc(at),
             pick_id, PickStatus.PENDING.value), write_run)

    def name_new(self, run: RunKey, at: datetime, item_id: str, stack: Stack, gone: Stack,
                 write_run: Callable[[], object]) -> int:
        """Peça sem linha (mapa antigo, base trocada): a linha já nasce com o nome, na mesma transação da troca."""
        return self.quality._correct(
            """INSERT INTO unique_picks (run_started_at, run_seed, status, item_id, stack_json, removed_json, changed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (*run, PickStatus.NAMED.value, item_id, json.dumps(stack_json(stack)), json.dumps(stack_json(gone)),
             _utc(at)), write_run)

    def unname(self, pick_id: int, at: datetime, write_run: Callable[[], object]) -> None:
        """Desfaz: a peça volta a pendente (com as mesmas sugestões), junto com o loot destrocado."""
        self.quality._correct(
            """UPDATE unique_picks SET status = ?, item_id = NULL, stack_json = NULL, removed_json = NULL, changed_at = ?
               WHERE id = ? AND status = ?""",
            (PickStatus.PENDING.value, _utc(at), pick_id, PickStatus.NAMED.value), write_run)


def _record(row: tuple) -> dict:
    (pick_id, started_at, seed, entry, r, c, w, h, candidates, confidence, status, item_id, new, gone) = row
    return {"id": pick_id, "started_at": started_at, "seed": seed, "entry": entry, "row": r, "col": c, "width": w,
            "height": h, "candidates": json.loads(candidates or "[]"), "confidence": confidence, "status": status,
            "item_id": item_id, "stack": stack_from_json(json.loads(new)) if new else None,
            "removed": stack_from_json(json.loads(gone)) if gone else None}
