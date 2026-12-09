"""Session receipt (F2): profit, Div/h, best map, biggest drop, and confidence, compared
with earlier sessions, plus local CSV export for maps.

Figures follow the single rule from `truediv/coverage.py`, as do live totals.
Totals count all maps (with counts by state in `coverage`). Rates and session comparisons
only exclude "?" profit maps (counted by `coverage.left_out`) and the one waiting for its return.
If any "~" map is included, `rate_level` is "approx". Best map is selected from confirmed maps, with its badge. Session time
is the sum of map windows, excluding time with the engine closed.

The CSV column "Conta no Div/h" identifies these maps. Their total profit and minutes give the rate
shown in the UI.

The receipt and CSV include all session maps without the dashboard list limit. A map that cannot be
summed (truediv/run_check.py) is excluded from the figures. The receipt gives the count, and in the CSV it appears at the end
without values so the column sums still match the UI.

The CSV uses a format Excel in Portuguese opens directly: `;` between columns, a decimal
comma, and a UTF-8 BOM. A cell starting with `= + - @` gets an apostrophe to prevent formulas.
"""

import csv
import io
import re

from truediv.confidence import Level, Reason, combine
from truediv.coverage import RunState, in_seal, profit_level
from truediv.run_check import aware, sound
from truediv.payloads import display_area
from truediv.reading_warning_text import CONFIDENCE_WARNINGS
from truediv.sessions import session_identity
from truediv.stats import percentile

MIN_SESSIONS = 3  # Below this, comparison to earlier sessions is noise.
# Rates displayed in the UI (same as overlay/src/rates.js): under 5 min on maps, "—". Up to 10 min, "~".
RATE_MIN_SECONDS, RATE_FIRM_SECONDS = 300.0, 600.0
_LEVELS = {"firm": "firme", "approx": "estimado (~)", "unknown": "incompleto (?)"}
_REASONS = {
    "unknown_cells": "itens não lidos", "tooltip_partial": "volta parcial por tooltip",
    "stale_base": "Base antiga",
    "consumption_pending": "quantidade do consumo a confirmar",
    "league_unconfirmed": "liga não confirmada", "unpriced": "sem cotação", "cost_unpriced": "custo sem cotação",
    "wide_range": "faixa de preço muito ampla", "range_unknown": "sem faixa de preço", "dismissed": "aviso descartado",
    "outside_range": "preço fora da faixa da cotação",
    "damaged_price": "preço salvo incompleto",
    "low_volume": "pouca atividade no mercado ou dados de liquidez inválidos",
    "unnamed_unique": "único sem nome",
    "mostly_unpriced": "mais da metade do loot sem cotação", "damaged": "campo gravado ilegível",
}
_NO_BASE = {
    "pt-BR": "sem leitura válida antes do mapa ou na volta",
    "en": "no valid inventory capture before the map or on return",
    "ja": "マップ入場前または帰還時の有効なインベントリ読み取りなし",
}
NO_LEAGUE = "não registrada"  # Map from before league recording.
UNREADABLE = "valor gravado ilegível: fora das somas"
WAITING = "aguardando a volta"  # "Confiança" column for the current map or one with a pending return reading.


def _better_than(value: float | None, others: list[float]) -> int | None:
    """Percentage of previous sessions with a lower figure (whole number with no decimal places)."""
    if value is None or not others:
        return None
    return round(100 * sum(1 for other in others if other < value) / len(others))


def _single_league(session: dict) -> tuple[bool, str | None]:
    """(session maps all belong to one league?, which league). A multi-league session adds different economies."""
    leagues = session.get("leagues") or []
    return len(leagues) <= 1, leagues[0]["league"] if len(leagues) == 1 else None


def receipt(meta: dict, runs: list[dict], others: list[dict], totals: dict, lost_cells: int = 0) -> dict:
    """`meta`: row from `SessionStore.list`. `runs`: payloads for all maps (with `confidence` and `state`).
    `others`: previous sessions containing maps, each with `profit_divine`, `profit_level`, `rate_map`, `rate_map_seconds`,
    `rate_level`, and `leagues`.
    `totals`: `coverage.totals` for the session maps (the same figures as live totals).
    `lost_cells`: session cells whose map cannot be read (`QualityStore.lost_cells`).

    Compare only sessions from the same league (sessions with no recorded league compare among themselves).
    Do not compare a session containing maps from multiple leagues. Compare the rates displayed in the UI. Rates from
    less than 5 min on maps are excluded, and any "~" or a duration under 10 min makes the comparison "~" (`rate_level`)."""
    single, league = _single_league(meta)
    others = [other for other in others if single and _single_league(other) == (True, league)]
    profit = totals["loot_divine"]
    map_seconds = totals["map_seconds"]
    session_seconds = totals["session_seconds"]
    confirmed = [run for run in runs if run["state"] == RunState.CONFIRMED]
    best = max(confirmed, key=lambda run: run["profit_divine"], default=None)
    drops = [(item, run) for run in runs for item in run["loot"]]
    top = max(drops, key=lambda pair: pair[0]["total"], default=None)
    top_unverified = top is not None and any(
        reason["code"] == Reason.STACK_UNVERIFIED and top[0]["id"] in reason.get("item_ids", ())
        for reason in (top[1].get("confidence") or {}).get("reasons", ()))
    rate = totals["rate_map"]
    previous_profit = [other["profit_divine"] for other in others]
    rated = [other for other in others
             if other.get("rate_map") is not None and (other.get("rate_map_seconds") or 0.0) >= RATE_MIN_SECONDS]
    previous_rate = [other["rate_map"] for other in rated] if len(rated) >= MIN_SESSIONS else []
    doubt = any(other["rate_level"] == "approx" or other["rate_map_seconds"] < RATE_FIRM_SECONDS for other in rated)
    shown_rate = rate if totals["rate_map_seconds"] >= RATE_MIN_SECONDS else None
    enough = len(others) >= MIN_SESSIONS
    seals = [run["confidence"] for run in runs if run.get("confidence") and in_seal(run["state"], run["confidence"]["level"])]
    return {
        "type": "session_receipt",
        "session": {**session_identity(meta), "ended_at": meta["ended_at"]},
        "maps": totals["runs"],
        "unreadable": totals["unreadable"],  # Saved maps that cannot be summed are excluded from all figures.
        "profit_divine": profit,
        "loot_divine": totals["gross_divine"],
        "cost_divine": totals["cost_divine"],
        "deaths": totals["deaths"],
        "map_seconds": map_seconds,
        "session_seconds": session_seconds,
        "rate_map": rate,
        "rate_real": totals["rate_real"],
        # How many maps support the figures. Rates use `counted`, with `left_out` for excluded "?" maps.
        "coverage": totals["coverage"],
        "rate_level": totals["rate_level"],
        "rate_map_seconds": totals["rate_map_seconds"],
        "rate_real_seconds": totals["rate_real_seconds"],
        "best_map": best and {"name": best["name"], "profit_divine": best["profit_divine"],
                              "started_at": best["started_at"], "confidence": best.get("confidence")},
        "top_drop": top and {
            **{k: top[0][k] for k in ("id", "name", "icon", "quantity", "total", "unit", "unpriced", "reason", "price_reasons")
               if k in top[0]},
            "map": top[1]["name"],
            **({"stack_unverified": True} if top_unverified else {}),
        },
        "confidence": combine(seals, totals["unreadable"], lost_cells) if seals or totals["unreadable"] or lost_cells else None,
        # Leagues of the session's maps (`league` None means unrecorded) and how many items lacked a quote,
        # so were excluded from loot and profit above.
        "leagues": meta.get("leagues") or [],
        "unpriced_items": sum(run.get("unpriced_items") or 0 for run in runs),
        "compare": {
            "sessions": len(others),
            "mixed": not single,
            "enough": enough,
            "profit_p50": percentile(previous_profit, 50) if enough else None,
            "profit_level": profit_level(other.get("profit_level") for other in others) if enough else None,
            "rate_p50": percentile(previous_rate, 50) if previous_rate else None,
            "rate_level": ("approx" if doubt else "firm") if previous_rate else None,
            "profit_better_than": _better_than(profit, previous_profit) if enough else None,
            "rate_better_than": _better_than(shown_rate, previous_rate),
            "rate_sessions": len(previous_rate),  # How many sessions the rate comparison covers.
        },
    }


def _decimal(value: float, least: int) -> str:
    """From `least` to 9 decimal places. Empty if the number cannot be summed (Excel treats an `inf` in a column as text)."""
    if not sound(value):
        return ""
    whole, decimals = f"{value:.9f}".split(".")
    text = f"{whole},{decimals[:least]}{decimals[least:].rstrip('0')}"
    return text if text.strip("-0,") else text.removeprefix("-")


def _minutes(seconds: float) -> str:
    """Use as many decimal places as needed so Div/h calculated from the columns matches the UI rate."""
    return _decimal(seconds / 60, 1) if sound(seconds) else ""


def _money(value: float) -> str:
    """Divine value with 3 to 9 decimal places. Summing the column in Excel gives the UI total. With a fixed 3 decimal places,
    a cost of 0.0324 per map lost 0.0004 on every line (1 div across 2,500 maps)."""
    return _decimal(value, 3)


def _counts(run: dict) -> bool:
    """Does the map enter Div/h? Uses `coverage.Figures.in_rate` on the payload data."""
    return run.get("state") == RunState.CONFIRMED and (run.get("confidence") or {}).get("level") != Level.UNKNOWN


def _safe(text: str) -> str:
    """Text Excel would read as a formula becomes plain text."""
    return f"'{text}" if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def _local(iso: str) -> tuple[str, str]:
    """Local map date and time, blank if the saved value is unreadable."""
    try:
        start = aware(iso).astimezone()
        return start.strftime("%d/%m/%Y"), start.strftime("%H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "", ""


def csv_text(runs: list[dict], unreadable: list[tuple[str, int, str]] = (), *, language: object = None) -> str:
    """One map per row, oldest first. `unreadable`: (start, seed, area) for maps that cannot be summed,
    at the end with no numbers."""
    out = io.StringIO()
    locale = language if isinstance(language, str) and language in _NO_BASE else "pt-BR"
    reason_labels = {**_REASONS, "no_base": _NO_BASE[locale],
                     **{code: CONFIDENCE_WARNINGS[code][locale][0].format(n=1)
                        for code in (Reason.ESTIMATED_COUNTS, Reason.STACK_UNVERIFIED, Reason.UNREADABLE)}}
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Data", "Hora", "Mapa", "Entradas", "Mortes", "Minutos no mapa", "Loot (div)", "Custo (div)",
                     "Lucro (div)", "Confiança", "Motivos", "Liga", "Itens sem cotação", "Conta no Div/h"])
    for run in sorted(runs, key=lambda r: r["started_at"]):
        confidence = run.get("confidence") or {}
        reasons = ", ".join(reason_labels.get(r["code"], r["code"]) for r in confidence.get("reasons", []))
        level = WAITING if run.get("state") == RunState.WAITING else _LEVELS.get(confidence.get("level"), "")
        writer.writerow([*_local(run["started_at"]), _safe(run["name"]), run["entries"],
                         run["deaths"], _minutes(run["seconds"]), _money(run["loot_divine"]),
                         _money(run["cost_divine"]), _money(run["profit_divine"]),
                         level, _safe(reasons), _safe(_league_text(run)),
                         run.get("unpriced_items") or 0, "sim" if _counts(run) else "não"])
    for started_at, _, area in unreadable:
        writer.writerow([*_local(started_at), _safe(display_area(str(area))), "", "", "", "", "", "", UNREADABLE, "", "", "", "não"])
    return "﻿" + out.getvalue()


def _league_text(run: dict) -> str:
    """CSV column "Liga": the league recorded on the map, never today's league."""
    league = run.get("league")
    if not league:
        return NO_LEAGUE
    return league if run.get("league_confirmed") else f"{league} (não confirmada)"


def csv_filename(meta: dict) -> str:
    """Suggested filename: letters, numbers, hyphens, and underscores only."""
    value = meta["name"] or (meta.get("started_at") or "")[:16]
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:40] or "sessao"
    return f"truediv-{name}.csv"
