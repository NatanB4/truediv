"""'Ainda é ruído?' na comparação de estratégias (F9).

O lucro por mapa tem cauda longa (jackpots): com poucos mapas, a estratégia que
"ganhou" muitas vezes só teve sorte. Aqui sai o intervalo de confiança de 95%
do lucro mediano (p50) de cada estratégia, por bootstrap, e o veredito entre as
duas primeiras da comparação:

- "real": os intervalos não se cruzam;
- "noise": se cruzam. A estimativa de quantos mapas faltam supõe que cada
  intervalo encolhe com a raiz do número de mapas (largura ∝ 1/√n) e que as
  medianas ficam onde estão. É uma estimativa e a tela diz isso.

O bootstrap usa seed fixa (o resultado não muda entre aberturas) e no máximo
`RESAMPLES` reamostragens; roda dentro do cache de estatísticas (`StatsDesk`).
"""

from math import ceil

import numpy as np

RESAMPLES = 1000
SEED = 20261126
MIN_RUNS = 5  # mesma amostra mínima das outras estatísticas
CONFIDENCE = 95
MAX_ESTIMATE = 500  # acima disto: "mais de 500 mapas"


def p50_interval(profits: list[float], seed: int = SEED) -> dict:
    """`p50_low` e `p50_high` (IC de 95% da mediana); None abaixo de `MIN_RUNS`."""
    if len(profits) < MIN_RUNS:
        return {"p50_low": None, "p50_high": None}
    values = np.asarray(profits, dtype=float)
    picks = np.random.default_rng(seed).integers(0, len(values), size=(RESAMPLES, len(values)))
    medians = np.median(values[picks], axis=1)
    tail = (100 - CONFIDENCE) / 2
    low, high = np.percentile(medians, [tail, 100 - tail])
    return {"p50_low": float(low), "p50_high": float(high)}


def _decision(row: dict) -> float | None:
    value = row.get("div_per_hour_real")
    return value if value is not None else row.get("div_per_hour_map")


def _ready(row: dict) -> bool:
    return (row.get("runs") or 0) >= MIN_RUNS and _decision(row) is not None and row.get("p50_low") is not None


def maps_needed(first: dict, second: dict) -> int | None:
    """Mapas a mais (somando as duas) até os intervalos se separarem; None se as medianas empatam."""
    gap = abs(first["p50"] - second["p50"])
    spread = (first["p50_high"] - first["p50_low"] + second["p50_high"] - second["p50_low"]) / 2
    if gap <= 1e-9:
        return None
    factor = (spread / gap) ** 2
    return sum(max(0, ceil(row["runs"] * factor) - row["runs"]) for row in (first, second))


def _compare(rows: list[dict], eligible=lambda row: True) -> tuple[dict, dict, dict] | None:
    """As duas primeiras linhas pela métrica de decisão e o teste dos intervalos entre elas."""
    ranked = sorted((row for row in rows if _ready(row) and eligible(row)), key=lambda row: -_decision(row))
    if len(ranked) < 2:
        return None
    first, second = ranked[:2]
    separated = first["p50_low"] > second["p50_high"] or second["p50_low"] > first["p50_high"]
    needed = None if separated else maps_needed(first, second)
    return first, second, {
        "status": "real" if separated else "noise",
        "maps_needed": None if needed is None else min(needed, MAX_ESTIMATE),
        "over_limit": needed is not None and needed > MAX_ESTIMATE,
    }


def verdict(strategies: list[dict]) -> dict | None:
    """Veredito entre as duas primeiras estratégias pela métrica de decisão (Div/h com Hideout)."""
    found = _compare(strategies)
    if found is None:
        return None
    first, second, result = found
    return {"first": first["profile_id"], "second": second["profile_id"],
            "first_name": first["profile_name"], "second_name": second["profile_name"], **result}


def map_verdict(by_map: list[dict]) -> dict | None:
    """Mesmo teste para o "Melhor mapa" (linhas mapa × nível × estratégia)."""
    found = _compare(by_map)
    if found is None:
        return None
    first, second, result = found
    key = lambda row: {"area": row["area"], "area_level": row["area_level"], "profile_id": row["profile_id"]}  # noqa: E731
    return {"first": key(first), "second": key(second), **result}


def level_verdict(by_level: list[dict]) -> dict | None:
    """Mesmo teste para o melhor nível (só níveis conhecidos)."""
    found = _compare(by_level, lambda row: row["level"] is not None)
    if found is None:
        return None
    first, second, result = found
    return {"first": first["level"], "second": second["level"], **result}
