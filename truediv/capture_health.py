"""Saúde da captura (W1): taxa de voltas lidas e os motivos de falha mais comuns, a partir de
`data/capture_log.jsonl` (e do `.1` que sobra da rotação). Só lê o log; não mexe na captura.

Volta = linha com `trigger: "return"` e sem `event`. Lida por completo = `quality: "complete"`
sem `reason`. Os motivos vêm das voltas e das leituras no Hideout que o jogador pode corrigir;
os eventos internos da base (`event: "dirty"`, com `map_exit`, `close_jump`...) ficam de fora.
"""

from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

# Códigos que o jogador entende e consegue corrigir (os textos e ações estão em overlay/src/capture.js).
REASONS = (
    "no_focus", "left_hideout", "dark_screen", "key_blocked", "grid_timeout", "no_icons", "chat_open",
    "read_error", "blank_cells", "unread_items", "unique_reader_off", "no_base", "return_mismatch", "return_unproven",
    "mouse_over_items", "game_closed",
)
# Mesmo motivo para o jogador com outro código: contam juntos (o top 3 não repete "perdeu o foco").
ALIASES = {"game_unfocused": "no_focus"}
TOP = 3
HEALTHY = 0.98  # a partir disto, com voltas suficientes, o painel só diz que está tudo em dia
MIN_RETURNS = 5


def _at(record: dict) -> datetime | None:
    try:
        at = datetime.fromisoformat(record.get("at") or record.get("logged_at") or "")
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def read_records(path: Path) -> Iterator[dict]:
    """Linhas do log (o arquivo rotacionado primeiro, para manter a ordem); linhas ruins são puladas."""
    for file in (path.with_name(path.name + ".1"), path):
        try:
            with file.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(record, dict):
                        yield record
        except OSError:
            continue


def summarize(records: Iterable[dict], start: datetime | None = None, end: datetime | None = None) -> dict:
    """Voltas, voltas lidas por completo, taxa e os motivos mais comuns no intervalo [start, end)."""
    returns = clean = 0
    reasons: Counter[str] = Counter()
    last: dict[str, str] = {}
    for record in records:
        if record.get("event"):
            continue  # mudança de estado da base: diagnóstico interno
        at = _at(record)
        if at is None or (start and at < start) or (end and at >= end):
            continue
        reason = ALIASES.get(record.get("reason"), record.get("reason"))
        if record.get("trigger") == "return":
            returns += 1
            if record.get("quality") == "complete" and not reason:
                clean += 1
        if reason in REASONS:
            reasons[reason] += 1
            last[reason] = at.astimezone(UTC).isoformat()
    rate = clean / returns if returns else None
    return {
        "returns": returns,
        "clean": clean,
        "rate": rate,
        "healthy": rate is not None and returns >= MIN_RETURNS and rate >= HEALTHY,
        "reasons": [{"code": code, "count": count, "last_at": last[code]} for code, count in reasons.most_common(TOP)],
    }


def health(path: Path, session_start: datetime | None, session_end: datetime | None, now: datetime) -> dict:
    """Resumo da sessão e dos últimos 7 dias, numa leitura só do log."""
    records = list(read_records(path))
    return {
        "session": summarize(records, session_start, session_end),
        "week": summarize(records, now - timedelta(days=7), None),
    }
