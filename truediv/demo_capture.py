"""Estado da captura falso para o demo (state.capture): passa por todas as fases em ciclo.

Formato do motor: {phase, at, items, gained, uncertain, base_at, reason}, com `phase` em
base | reading | done | failed | pending e as horas em ISO (UTC).
"""

from datetime import UTC, datetime, timedelta

# (segundos na tela, fase e campos). O ciclo inteiro dura ~116 s.
_CYCLE = [
    (7, {"phase": "base", "items": 23}),
    (3, {"phase": "reading"}),
    (8, {"phase": "done", "items": 27, "gained": 4, "uncertain": 1}),
    (6, {"phase": "base", "items": 24}),
    (3, {"phase": "reading"}),
    (7, {"phase": "done", "items": 24, "gained": 0, "uncertain": 0}),
    (9, {"phase": "failed", "reason": "no_focus"}),
    (8, {"phase": "pending", "return_pending": True}),
    (7, {"phase": "failed", "reason": "grid_timeout"}),
    (7, {"phase": "pending", "reason": "blank_cells", "return_pending": True}),
    (7, {"phase": "pending", "reason": "unread_items", "return_pending": True}),
    # Só a base suja no Hideout (item no cursor): "Base incompleta · deixe o inventário parado 1 s".
    (7, {"phase": "pending", "reason": "unread_items", "uncertain": 1, "return_pending": False}),
    # Mouse parado sobre itens que mudaram: "Base incompleta · tire o mouse dos itens".
    (7, {"phase": "pending", "reason": "mouse_over_items", "return_pending": False}),
    (7, {"phase": "pending", "reason": "no_base", "return_pending": False}),  # base suja, sem volta esperando
    (7, {"phase": "base", "items": 22, "reason": "no_base"}),
    (7, {"phase": "base", "items": 22, "reason": "return_mismatch"}),
    # Falha seguida de leitura completa no Hideout: o aviso dá lugar a "Base lida" na hora.
    (6, {"phase": "failed", "reason": "left_hideout"}),
    (6, {"phase": "base", "items": 25}),
]
_TOTAL = sum(seconds for seconds, _ in _CYCLE)


def capture_at(elapsed: float, now: datetime | None = None) -> dict:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    t = elapsed % _TOTAL
    for seconds, fields in _CYCLE:
        if t < seconds:
            started = (now - timedelta(seconds=t)).replace(microsecond=0)  # estável entre os ticks do estado
            base_at = started - timedelta(minutes=6)
            return {"phase": fields["phase"], "at": started.isoformat(), "items": fields.get("items"),
                    "gained": fields.get("gained"), "uncertain": fields.get("uncertain"),
                    "base_at": base_at.isoformat(), "reason": fields.get("reason"),
                    "return_pending": fields.get("return_pending", False)}
        t -= seconds
    raise AssertionError("ciclo sem fase")  # inalcançável: t < _TOTAL
