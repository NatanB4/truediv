"""A régua do Div/h e do selo "~"/"?", à mão: frações exatas, sem usar nada de confidence.py, coverage.py nem run_level.py.

Decisões do usuário de 30/11/2026: falta preço em mais da metade das linhas do loot = "?" (G3); o Div/h deixa de fora só
os mapas "?" e o que espera a volta, com o lucro e o tempo dos mesmos mapas, e fica "~" se algum deles é "~" (G2).
"""

from datetime import datetime
from fractions import Fraction

from history_world import NOW, naive, naive_cells

UNNAMED = "unique_unidentified"
MINUTE = 60.0


def _lots(stack) -> list[tuple[int, object]]:
    """[(quantidade, preço ou None)]; na pilha de antes da procedência, 0 é sem preço."""
    return [(lot.quantity, lot.unit) for lot in stack.lots] or [(stack.quantity, stack.value_divine_unit or None)]


def _wide(stack) -> bool:
    """A faixa de preço da pilha passa de ±15% do centro (média pela quantidade; lote sem faixa entra pelo valor)."""
    priced = [lot for lot in stack.lots if lot.unit is not None]
    if not any(lot.low is not None and lot.high is not None for lot in priced):
        return False
    low = high = middle = Fraction(0)
    for lot in priced:
        centre = Fraction(lot.ninja if lot.ninja is not None else lot.unit)
        ranged = lot.low is not None and lot.high is not None
        low += lot.quantity * (Fraction(lot.low) if ranged else centre)
        high += lot.quantity * (Fraction(lot.high) if ranged else centre)
        middle += lot.quantity * centre
    return middle > 0 and (high - low) / 2 > Fraction(15, 100) * middle


def _league_in_doubt(world, run) -> bool:
    """A liga do mapa não é certa: não foi confirmada ou, sem liga, o mapa é de quando o jogador já jogava sem escolher
    uma, pela data ou porque cada pilha dele diz de onde veio o preço (só se grava isso desde o registro da liga, W7). O
    mapa sem liga de antes disso: dele não se sabe, e a marca não é inventada."""
    if run.league:
        return not run.league_confirmed
    stacks = [stack for stack in run.loot.values() if stack.quantity]
    if stacks and all(stack.lots and all(lot.source != "unrecorded" for lot in stack.lots) for stack in stacks):
        return True
    saved = world.engine.store.db.execute("SELECT value FROM settings WHERE key = 'league_open_since'").fetchone()
    return saved is not None and run.started_at >= datetime.fromisoformat(saved[0])


def level(world, run) -> str:
    """"firm", "approx" ("~") ou "unknown" ("?") de um mapa, do jeito que o jogador contaria."""
    cells = naive_cells(world, run)
    if run.missing_segments or cells["pending"] or (run.ended_at is None and run is not world.engine.tracker.current):
        return "unknown"
    lines = missing = 0
    doubt = bool(run.stale_baseline_entries or cells["dismissed"] or _league_in_doubt(world, run)
                 or any(line.unpriced for line in (run.cost.lines if run.cost else ())))
    for key, stack in run.loot.items():
        if key in run.excluded or not stack.quantity:
            continue
        if key == UNNAMED:
            lines, missing, doubt = lines + stack.quantity, missing + stack.quantity, True
            continue
        lots = _lots(stack)
        lines += 1
        missing += all(unit is None for _, unit in lots)
        doubt = doubt or any(unit is None for _, unit in lots) or _wide(stack)
    if 2 * missing > lines:
        return "unknown"
    return "approx" if doubt else "firm"


def state(world, run) -> str:
    tracker = world.engine.tracker
    if run is tracker.current and tracker.waiting:
        return "waiting"
    return "partial" if run.missing_segments or (run.ended_at is None and run is not tracker.current) else "confirmed"


def seconds(world, run) -> float:
    tracker = world.engine.tracker
    return tracker.map_seconds_now(NOW) if run is tracker.current else run.map_seconds


def window(world, run, pause: bool = False) -> float:
    tracker, live = world.engine.tracker, run is world.engine.tracker.current
    end = NOW if live else run.ended_at
    span = (end - run.started_at).total_seconds() if end is not None else 0.0
    hideout = run.hideout_seconds + (tracker.hideout_stretch(NOW) if live else 0.0)
    return max(0.0, max(span, seconds(world, run)) - (hideout if pause else 0.0))


def rate(world, runs, pause: bool = False) -> dict:
    """O Div/h de um conjunto de mapas: quais entraram, com que lucro, em quanto tempo e com que marca."""
    counted = [run for run in runs if state(world, run) == "confirmed" and level(world, run) != "unknown"]
    profit = float(sum((naive(run)["profit"] for run in counted), Fraction(0)))
    spent, real = sum(seconds(world, run) for run in counted), sum(window(world, run, pause) for run in counted)
    levels = {level(world, run) for run in counted}
    return {
        "counted": len(counted),
        "left_out": sum(1 for run in runs if state(world, run) != "waiting") - len(counted),
        "profit": profit, "seconds": spent, "real_seconds": real,
        "rate_map": profit * 3600 / spent if spent >= MINUTE else None,
        "rate_real": profit * 3600 / real if real >= MINUTE else None,
        "level": ("approx" if "approx" in levels else "firm") if counted else None,
    }


def percentile(values: list[float], q: float):
    """Interpolação linear entre as posições ordenadas, como o `numpy.percentile`."""
    if not values:
        return None
    ordered = sorted(values)
    position = Fraction(len(ordered) - 1) * Fraction(q) / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * float(position - low)
