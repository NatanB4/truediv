"""Caixa de avisos da sessão (W1): o que precisa da atenção do jogador, com a ação que resolve.

O balão do Breu some em segundos; o aviso fica aqui até ser resolvido ou dispensado. Só observa
o `state.capture` e o estado das runs (não mexe na captura):
- volta não lida (`failed`) ou base perdida (`base` com `no_base`/`return_mismatch`/`return_unproven`):
  o loot daquele mapa ficou de fora; resolve quando o mapa ganha uma base (escolhida à mão);
- leitura pendente (`pending`): resolve na próxima leitura completa;
- itens não lidos (F1) num mapa da sessão: resolve quando todas as células forem conferidas.
"""

from datetime import UTC, datetime
from enum import StrEnum
import sqlite3

from truediv import db_schema

MAX_SHOWN = 30
LOST_RETURN = {"no_base", "return_mismatch", "return_unproven"}  # base nova, mas a volta anterior ficou de fora
UNKNOWN_CELLS = "unknown_cells"


class Status(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class Action(StrEnum):
    BASE = "base"  # escolher a base do mapa (painel "Conferir o lucro")
    LABEL = "label"  # rotular os itens não lidos do mapa
    WAIT = "wait"  # se resolve sozinho na próxima leitura completa (só dispensar)
    AFTER_MAP = "after_map"  # mapa ainda aberto: a base se escolhe quando ele acabar


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


class NoticeDesk:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        db_schema.ensure_notice_tables(db)  # a tabela é da versão 3 do esquema (truediv/db_schema.py)
        self._seen: tuple | None = None  # última fase observada (não grava a mesma duas vezes)

    # Observação do estado
    def observe(self, capture: dict | None, run_key: tuple[str, int] | None, session_id: int | None) -> bool:
        """Registra o aviso de uma fase nova do `state.capture`; devolve True se algo mudou."""
        if not capture or not capture.get("phase"):
            return False
        phase, reason = capture["phase"], capture.get("reason")
        marker = (capture.get("at"), phase, reason)
        if marker == self._seen:
            return False
        changed = self._record(capture, run_key, session_id)
        self._seen = marker  # só depois de gravar: com o banco travado, o aviso é tentado de novo
        return changed

    def _record(self, capture: dict, run_key: tuple[str, int] | None, session_id: int | None) -> bool:
        phase, reason = capture["phase"], capture.get("reason")
        at = capture.get("at") or _utc(datetime.now(UTC))
        if phase in {"base", "done"} and not reason:
            # Leitura completa: as pendências da base se resolvem.
            cursor = self.db.execute("UPDATE notices SET status = ? WHERE status = ? AND phase = 'pending' AND session_id IS ?",
                                     (Status.RESOLVED, Status.OPEN, session_id))
            self.db.commit()
            return cursor.rowcount > 0
        if not reason or phase not in {"failed", "pending", "base"} or (phase == "base" and reason not in LOST_RETURN):
            return False
        # Volta pendente ou perdida é de um mapa; base suja no Hideout, não.
        mapped = phase in {"failed", "base"} or bool(capture.get("return_pending"))
        started_at, seed = run_key if (mapped and run_key) else (None, None)
        # Um aviso por mapa e fase (o motivo mais recente vale); base suja no Hideout, um por motivo.
        key = f"{phase}:{started_at}|{seed}" if started_at else f"{phase}:{reason}"
        cursor = self.db.execute(
            "UPDATE notices SET at = ?, reason = ?, attempts = attempts + 1 WHERE key = ? AND status = ? AND session_id IS ?",
            (at, reason, key, Status.OPEN, session_id))
        if cursor.rowcount == 0:
            self.db.execute(
                "INSERT INTO notices (key, session_id, at, phase, reason, run_started_at, run_seed) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, session_id, at, phase, reason, started_at, seed))
        self.db.commit()
        return True

    def dismiss(self, notice_id: int | str, session_id: int | None) -> bool:
        """Dispensa um aviso gravado (id) ou derivado ("cells:<started_at>|<seed>")."""
        if isinstance(notice_id, int) and not isinstance(notice_id, bool):
            cursor = self.db.execute("UPDATE notices SET status = ? WHERE id = ? AND status = ?",
                                     (Status.DISMISSED, notice_id, Status.OPEN))
        elif isinstance(notice_id, str) and notice_id.startswith("cells:"):
            started_at, _, seed = notice_id.removeprefix("cells:").rpartition("|")
            if not seed.lstrip("-").isdigit():
                return False
            cursor = self.db.execute(
                "INSERT INTO notices (key, session_id, at, phase, reason, run_started_at, run_seed, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (notice_id, session_id, _utc(datetime.now(UTC)), "cells", UNKNOWN_CELLS, started_at, int(seed), Status.DISMISSED))
        else:
            return False
        self.db.commit()
        return cursor.rowcount > 0

    # Lista para a dashboard
    def payload(self, session_id: int | None, runs: dict[tuple[str, int], dict], pending_cells: dict[tuple[str, int], int]) -> dict:
        """`runs`: mapas da sessão por chave ({name, missing, at, pending, open, can_rebase}); `pending_cells`: células à vista.
        `pending`: a volta do mapa ainda espera leitura (a entrada só vira "sem base" no mapa seguinte)."""
        rows = self.db.execute(
            """SELECT id, key, at, phase, reason, run_started_at, run_seed, status, attempts FROM notices
               WHERE session_id IS ? ORDER BY at DESC LIMIT 200""", (session_id,)).fetchall()
        dismissed = {row[1] for row in rows if row[7] == Status.DISMISSED}
        items = []
        for notice_id, _key, at, phase, reason, started_at, seed, status, attempts in rows:
            if status != Status.OPEN:
                continue
            run = runs.get((started_at, seed)) if started_at else None
            if run is not None and phase in {"failed", "base"} and not run["missing"] and not run.get("pending"):
                continue  # o mapa ganhou base (ou a volta foi lida depois): o aviso já não vale
            if run is not None and phase in {"failed", "base"}:
                # Escolher a base só com o mapa fechado e com leituras gravadas; antes disso, esperar o mapa acabar.
                action = Action.BASE if run.get("can_rebase") else Action.AFTER_MAP if run.get("open") else None
            else:
                action = Action.WAIT if phase == "pending" else None
            items.append({"id": notice_id, "at": at, "phase": phase, "reason": reason, "action": action, "attempts": attempts,
                          "run": {"started_at": started_at, "seed": seed, "name": run["name"]} if run else None})
        for (started_at, seed), count in pending_cells.items():
            key = f"cells:{started_at}|{seed}"
            run = runs.get((started_at, seed))
            if count and run is not None and key not in dismissed:
                items.append({"id": key, "at": run["at"], "phase": "cells", "reason": UNKNOWN_CELLS, "action": Action.LABEL,
                              "count": count, "run": {"started_at": started_at, "seed": seed, "name": run["name"]}})
        items.sort(key=lambda item: item["at"] or "", reverse=True)
        return {"open": len(items), "items": items[:MAX_SHOWN]}
