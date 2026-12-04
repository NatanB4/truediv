"""Recibo de uma sessão (F2): lucro, Div/h, melhor mapa, maior drop e confiança, comparados
com as sessões anteriores, e a exportação dos mapas em CSV local.

Os números seguem a regra única de `truediv/coverage.py`, a mesma do acumulado ao vivo: os
totais somam todos os mapas (com a contagem por estado em `coverage`), e as taxas e a comparação entre
sessões deixam de fora só os mapas de lucro "?" (quantos: `coverage.left_out`) e o que espera a volta; com
algum mapa "~" na conta, `rate_level` é "approx". O melhor mapa é o dos confirmados, com o selo dele. O tempo
de sessão é a soma das janelas dos mapas, sem o tempo com o motor fechado.

No CSV, a coluna "Conta no Div/h" diz quais mapas são esses: a soma do lucro e dos minutos deles dá a taxa da
tela.

O recibo e o CSV são de todos os mapas da sessão, sem o teto da lista da dashboard. Mapa que não dá para
somar (truediv/run_check.py) fica fora dos números: o recibo diz quantos são, e no CSV ele sai no fim, sem
valores, para a soma das colunas continuar igual à da tela.

O CSV sai no formato que o Excel em português abre direto: `;` entre colunas, vírgula
decimal e BOM UTF-8. Célula que começa com `= + - @` ganha um apóstrofo (sem fórmula).
"""

import csv
import io
import re

from truediv.confidence import Level, combine
from truediv.coverage import RunState, in_seal, profit_level
from truediv.run_check import aware, sound
from truediv.payloads import display_area
from truediv.sessions import session_identity
from truediv.stats import percentile

MIN_SESSIONS = 3  # abaixo disto a comparação com as anteriores é ruído
# A taxa que a tela mostra (as mesmas de overlay/src/rates.js): abaixo de 5 min de mapa, "—"; até 10 min, "~".
RATE_MIN_SECONDS, RATE_FIRM_SECONDS = 300.0, 600.0
_LEVELS = {"firm": "firme", "approx": "estimado (~)", "unknown": "incompleto (?)"}
_REASONS = {
    "unknown_cells": "itens não lidos", "no_base": "sem base", "stale_base": "Base antiga",
    "consumption_pending": "quantidade do consumo a confirmar",
    "league_unconfirmed": "liga não confirmada", "unpriced": "sem cotação", "cost_unpriced": "custo sem cotação",
    "wide_range": "preço incerto", "dismissed": "aviso descartado", "unnamed_unique": "único sem nome",
    "mostly_unpriced": "mais da metade do loot sem cotação", "damaged": "campo gravado ilegível",
}
NO_LEAGUE = "não registrada"  # mapa de antes do registro da liga
UNREADABLE = "valor gravado ilegível: fora das somas"
WAITING = "aguardando a volta"  # coluna "Confiança" do mapa em andamento ou com a leitura da volta pendente


def _better_than(value: float | None, others: list[float]) -> int | None:
    """Em quantos % das sessões anteriores o número foi menor (inteiro, sem casas)."""
    if value is None or not others:
        return None
    return round(100 * sum(1 for other in others if other < value) / len(others))


def _single_league(session: dict) -> tuple[bool, str | None]:
    """(a sessão tem mapas de uma liga só?, qual). Sessão com mais de uma soma economias diferentes."""
    leagues = session.get("leagues") or []
    return len(leagues) <= 1, leagues[0]["league"] if len(leagues) == 1 else None


def receipt(meta: dict, runs: list[dict], others: list[dict], totals: dict, lost_cells: int = 0) -> dict:
    """`meta`: linha de `SessionStore.list`; `runs`: payloads de todos os mapas (com `confidence` e `state`);
    `others`: sessões anteriores com mapas, cada uma com `profit_divine`, `profit_level`, `rate_map`, `rate_map_seconds`,
    `rate_level` e `leagues`;
    `totals`: `coverage.totals` dos mapas da sessão (os mesmos números do acumulado ao vivo);
    `lost_cells`: células da sessão cujo mapa não se lê (`QualityStore.lost_cells`).

    A comparação só usa sessões da mesma liga (as sem liga registrada comparam entre si);
    sessão com mapas de mais de uma liga não é comparada com nenhuma. As taxas comparadas são as que a tela mostra: as de
    menos de 5 min de mapa ficam fora, e com alguma "~" ou de menos de 10 min a comparação sai "~" (`rate_level`)."""
    single, league = _single_league(meta)
    others = [other for other in others if single and _single_league(other) == (True, league)]
    profit = totals["loot_divine"]
    map_seconds = totals["map_seconds"]
    session_seconds = totals["session_seconds"]
    confirmed = [run for run in runs if run["state"] == RunState.CONFIRMED]
    best = max(confirmed, key=lambda run: run["profit_divine"], default=None)
    drops = [(item, run) for run in runs for item in run["loot"]]
    top = max(drops, key=lambda pair: pair[0]["total"], default=None)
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
        "unreadable": totals["unreadable"],  # mapas gravados que não dá para somar: fora de todos os números
        "profit_divine": profit,
        "loot_divine": totals["gross_divine"],
        "cost_divine": totals["cost_divine"],
        "deaths": totals["deaths"],
        "map_seconds": map_seconds,
        "session_seconds": session_seconds,
        "rate_map": rate,
        "rate_real": totals["rate_real"],
        # Quantos mapas sustentam os números: os das taxas são `counted`, e `left_out`, os "?" fora delas.
        "coverage": totals["coverage"],
        "rate_level": totals["rate_level"],
        "rate_map_seconds": totals["rate_map_seconds"],
        "rate_real_seconds": totals["rate_real_seconds"],
        "best_map": best and {"name": best["name"], "profit_divine": best["profit_divine"],
                              "started_at": best["started_at"], "confidence": best.get("confidence")},
        "top_drop": top and {**{k: top[0][k] for k in ("id", "name", "icon", "quantity", "total") if k in top[0]},
                             "map": top[1]["name"]},
        "confidence": combine(seals, totals["unreadable"], lost_cells) if seals or totals["unreadable"] or lost_cells else None,
        # Ligas dos mapas da sessão (`league` None = não registrada) e quantos itens ficaram sem cotação,
        # fora do loot e do lucro acima.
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
            "rate_sessions": len(previous_rate),  # de quantas sessões fala a comparação da taxa
        },
    }


def _decimal(value: float, least: int) -> str:
    """De `least` a 9 casas. Vazio se não é número que se some (um `inf` na coluna vira texto no Excel)."""
    if not sound(value):
        return ""
    whole, decimals = f"{value:.9f}".split(".")
    text = f"{whole},{decimals[:least]}{decimals[least:].rstrip('0')}"
    return text if text.strip("-0,") else text.removeprefix("-")


def _minutes(seconds: float) -> str:
    """Com as casas que faltarem: o Div/h que sai das colunas é o da tela."""
    return _decimal(seconds / 60, 1) if sound(seconds) else ""


def _money(value: float) -> str:
    """Valor em div com 3 a 9 casas: somar a coluna no Excel dá o total da tela. Com 3 casas fixas, um custo de
    0,0324 por mapa perdia 0,0004 em cada linha (1 div em 2.500 mapas)."""
    return _decimal(value, 3)


def _counts(run: dict) -> bool:
    """O mapa entra no Div/h? A regra de `coverage.Figures.in_rate`, com o que o payload traz."""
    return run.get("state") == RunState.CONFIRMED and (run.get("confidence") or {}).get("level") != Level.UNKNOWN


def _safe(text: str) -> str:
    """Texto que o Excel leria como fórmula vira texto puro."""
    return f"'{text}" if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def _local(iso: str) -> tuple[str, str]:
    """Data e hora locais de um mapa; vazias se a gravada é ilegível."""
    try:
        start = aware(iso).astimezone()
        return start.strftime("%d/%m/%Y"), start.strftime("%H:%M")
    except (ValueError, TypeError, OverflowError, OSError):
        return "", ""


def csv_text(runs: list[dict], unreadable: list[tuple[str, int, str]] = ()) -> str:
    """Um mapa por linha, do mais antigo ao mais novo. `unreadable`: (início, seed, área) dos que não dá para
    somar, no fim e sem números."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Data", "Hora", "Mapa", "Entradas", "Mortes", "Minutos no mapa", "Loot (div)", "Custo (div)",
                     "Lucro (div)", "Confiança", "Motivos", "Liga", "Itens sem cotação", "Conta no Div/h"])
    for run in sorted(runs, key=lambda r: r["started_at"]):
        confidence = run.get("confidence") or {}
        reasons = ", ".join(_REASONS.get(r["code"], r["code"]) for r in confidence.get("reasons", []))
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
    """Coluna "Liga" do CSV: a gravada no mapa; nunca a liga de hoje."""
    league = run.get("league")
    if not league:
        return NO_LEAGUE
    return league if run.get("league_confirmed") else f"{league} (não confirmada)"


def csv_filename(meta: dict) -> str:
    """Nome sugerido do arquivo: só letras, números, hífen e sublinhado."""
    value = meta["name"] or (meta.get("started_at") or "")[:16]
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:40] or "sessao"
    return f"truediv-{name}.csv"
