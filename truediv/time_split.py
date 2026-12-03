"""Para onde vai o tempo (F10): mapa, Hideout, loading, mortes e o resto, por período.

Base: as mesmas runs das estatísticas (fechadas, lidas e sem as de lucro "?"). A janela de uma
run vai do mapa carregar até o próximo mapa carregar; dentro dela:

- mapa e Hideout: os tempos que o tracker já mede;
- loading: soma das telas de loading do `Client.txt` (`Duration = N seconds`);
- mortes: a parte do loading logo depois de morrer no mapa. O tempo parado na
  tela de morte não aparece no log, então é um piso, e a tela diz isso;
- outros: o que sobra (cidade, outras áreas, arredondamento do log).

Runs gravadas antes da medida do loading ficam fora da divisão
(`runs_measured` < `runs`), para não aparecerem como "zero de loading".

`gain`: quanto a Div/h com Hideout subiria sem aquela parte do tempo, com o
mesmo lucro ("loading custa 0,8 div/h"). Só com lucro positivo.

`rate_level` é a marca da Div/h e de cada `gain` ("approx" = "~", se algum mapa medido é "~"). `closed` são os
mapas fechados do período e `left_out`, os "?" fora da conta: um período só de "?" tem `runs` 0 e não é um
período sem mapas.
"""

from truediv.confidence import Level
from truediv.coverage import per_hour, rate_level, window_seconds
from truediv.run_check import aware

PARTS = ("map", "hideout", "loading", "deaths", "other")


def _profit(record: dict) -> float:
    loot = sum(qty * unit for qty, unit in record["loot"].values())
    return loot - (record["cost"].total if record["cost"] else 0.0)


def time_split(everything: list[dict], pause_hideout: bool) -> dict:
    """`everything`: todas as runs do período, com o nível do lucro em `level` (`RunStore.stats_records`)."""
    records = [record for record in everything if record.get("level") is not Level.UNKNOWN]
    measured = [record for record in records if record.get("loading_seconds") is not None]
    seconds = dict.fromkeys(PARTS, 0.0)
    profit = deaths = 0.0
    for record in measured:
        total = window_seconds(aware(record["started_at"]), aware(record["ended_at"]), record["map_seconds"])
        hideout = record.get("hideout_seconds") or 0.0
        loading = record["loading_seconds"] or 0.0
        died = min(loading, record.get("death_seconds") or 0.0)
        seconds["map"] += record["map_seconds"]
        seconds["hideout"] += hideout
        seconds["loading"] += loading - died
        seconds["deaths"] += died
        seconds["other"] += max(0.0, total - record["map_seconds"] - hideout - loading)
        profit += _profit(record)
        deaths += record.get("deaths") or 0
    total = sum(seconds.values())
    # Mesmo denominador da Div/h com Hideout: com a pausa ligada, o Hideout já não conta.
    base = total - (seconds["hideout"] if pause_hideout else 0.0)
    rate = per_hour(profit, base)
    gain = {}
    for part in ("loading", "deaths", "hideout"):
        if part == "hideout" and pause_hideout:
            gain[part] = None
            continue
        without = per_hour(profit, base - seconds[part])  # a taxa sem aquela parte do tempo
        useful = rate is not None and without is not None and profit > 0 and seconds[part] > 0
        gain[part] = without - rate if useful else None
    return {"runs": len(records), "runs_measured": len(measured), "seconds": seconds, "total": total,
            "deaths": int(deaths), "profit": profit, "div_per_hour": rate, "gain": gain,
            "rate_level": rate_level(record.get("level", Level.FIRM) for record in measured),
            "left_out": len(everything) - len(records),
            "closed": sum(1 for record in everything if record["ended_at"])}
