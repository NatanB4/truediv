"""`state.capture` (o estado da leitura para o overlay) e a linha de cada tentativa.

Fases de `state.capture`:
- `map`: base congelada da entrada do mapa, inclusive durante o loading. `no_base` indica que
  essa entrada ficou sem uma leitura válida do inventário de antes do mapa;
- `base`: leitura completa no Hideout que virou a base do próximo mapa; com `reason` quando ela
  fechou uma entrada sem loot (`no_base`: sem base antes do mapa; `return_mismatch`: volta parcial
  que a passiva não confirmou; `return_unproven`: a entrada tinha base, mas a volta falhou sem
  imagem e o inventário mudou, ou ficou à vista sem leitura completa, antes desta leitura);
- `reading`: lendo a volta do mapa (emitida antes da captura, que bloqueia o motor);
- `done`: volta lida (pela captura ou pela passiva que resolveu a pendência), com loot;
- `failed`: a captura da volta falhou (motivo em `reason`);
- `waiting`: a volta espera o jogo voltar ao foco (`reason` = `game_unfocused`), sem tecla e sem
  limite de tempo; termina na captura, na leitura passiva ou num `failed` (`left_hideout`, `game_closed`);
- `pending`: leitura parcial; a entrada (ou a base) espera uma leitura completa no Hideout.

`items`, `gained` e `uncertain` são contagens; `at` e `base_at` são ISO em UTC;
`return_pending` diz se há volta de mapa esperando leitura no momento da mudança.
No Hideout, `base_lost` marca no estado da tela que houve leitura completa e ela deixou de valer.
Os códigos de `reason` são os da tabela REASONS de `overlay/src/capture.js`.
"""

from datetime import UTC, datetime

from truediv.capture import Capture
from truediv.read_quality import Assessment

READ_ERROR = "read_error"  # exceção ao capturar, ler ou gravar a grade
NO_BASE = "no_base"  # volta lida, mas a entrada não tinha base completa e fresca
MOUSE_OVER_ITEMS = "mouse_over_items"  # tooltip cobre justo a célula que mudou: tire o mouse de cima
RETURN_MISMATCH = "return_mismatch"  # volta parcial que a passiva não confirmou (peça mudou de lugar)
# A entrada tinha base, mas a leitura tardia não prova a volta: o inventário mexeu, passou por outra
# área ou ficou à vista sem leitura completa desde a chegada. Sem loot inventado: fica não lida.
RETURN_UNPROVEN = "return_unproven"
BLANK_CELLS = "blank_cells"  # leitura parcial: célula ocupada sem arte
UNREAD_ITEMS = "unread_items"  # leitura parcial: item que pode ter valor sem leitura
UNIQUE_READER_OFF = "unique_reader_off"  # leitura parcial: o modelo de únicos não abriu na partida
GAME_UNFOCUSED = "game_unfocused"  # volta esperando o jogo voltar ao foco
GAME_CLOSED = "game_closed"  # o jogo fechou durante a espera pelo foco
LEFT_HIDEOUT = "left_hideout"  # saiu do Hideout antes da leitura (mesmo código da captura)


def _iso(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat() if at else None


def reason_of(capture: Capture) -> str:
    """Código do motivo de uma captura sem grade (`Capture.reason`, os códigos do overlay)."""
    return capture.reason or READ_ERROR


def partial_reason(assessment: Assessment, *, unique_reader_off: bool = False) -> str:
    if unique_reader_off:
        return UNIQUE_READER_OFF
    return BLANK_CELLS if assessment.blank else UNREAD_ITEMS


def capture_state(phase: str, at: datetime, *, items: int | None = None, gained: int | None = None,
                  uncertain: int | None = None, base_at: datetime | None = None, reason: str | None = None,
                  return_pending: bool = False) -> dict:
    """`return_pending`: há volta de mapa esperando leitura (senão, um `pending` é só a base suja)."""
    return {"phase": phase, "at": _iso(at), "items": items, "gained": gained, "uncertain": uncertain,
            "base_at": _iso(base_at), "reason": reason, "return_pending": return_pending}


def attempt_record(at: datetime, trigger: str, *, capture: Capture | None = None, grid: tuple[int, int] | None = None,
                   read_ms: float | None = None, items: int | None = None, assessment: Assessment | None = None,
                   base_id: object | None = None, base_at: datetime | None = None, gained: int | None = None,
                   reason: str | None = None) -> dict:
    """Uma linha por tentativa de leitura (para `capture_log.write`). Só dados JSON.

    `capture.record()` traz os campos da captura (outcome, reason, attempts = teclas,
    tries, timings, blank_cells); os da leitura entram por cima."""
    base = capture.record() if capture is not None else {}
    timings = dict(base.get("timings") or {})
    if read_ms is not None:
        timings["read_ms"] = round(read_ms, 1)
    return {
        **base,
        "at": _iso(at),
        "trigger": trigger,  # "return" (volta do mapa) ou "passive" (inventário aberto pelo usuário)
        "focus": capture is None or capture.reason != "no_focus",
        "grid": f"{grid[1]}x{grid[0]}" if grid else None,
        "timings": timings,
        "items": items,
        "uncertain": assessment.uncertain + assessment.blank if assessment else None,
        "quality": assessment.quality.value if assessment else "failed",
        "base_id": base_id if isinstance(base_id, (int, str)) else None,
        "base_age_s": round((at - base_at).total_seconds(), 1) if base_at else None,
        "gained": gained,
        "reason": reason,
    }


def base_event(at: datetime, fresh: bool, reason: str | None, tracker) -> dict:
    """Linha do capture_log quando a base muda de estado: `dirty` (com o motivo) ou `base_clean`.

    Motivos: moved (grade mexeu à vista), close_unread / leave_hideout (fechou ou saiu com um
    quadro parado diferente e não lido), close_jump / leave_jump (fechou ou saiu logo depois de
    uma mexida de mão, sem a imagem parar), partial_read, map_exit, other_area, read_error.
    Com `pending` (volta de mapa esperando leitura), a linha diz que essa volta deixou de ser
    comprovável e vai fechar como não lida (truediv/engine_proof.py): capture_saw_grid (a captura
    viu a grade aberta e não certificou um quadro), close_unread / leave_hideout (a abertura acabou
    sem leitura completa), screen_blind / not_watching (o motor ficou sem ver a tela) e, entre o
    primeiro quadro da abertura e a leitura, item_after_open (item numa célula que estava vazia),
    item_gone_after_open (ocupada que esvaziou), hidden_at_open (célula coberta que agora mostra
    item) e stack_after_open (pilha com outro número)."""
    return {"at": _iso(at), "trigger": "passive", "event": "base_clean" if fresh else "dirty",
            "reason": reason, "base_id": tracker._last_ref if isinstance(tracker._last_ref, (int, str)) else None,
            "base_at": _iso(tracker.last_inventory_at), "pending": tracker.pending}
