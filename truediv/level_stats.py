"""Lucro por nível da área (F4): responde "nível 80 compensa mais que 79?" juntando todos os mapas.

Nível vem do `Generating level N` do `Client.txt` (nos mapas, o nível do mapa;
o tier do waystone é o nível − 64). Runs gravadas antes da medida ficam no
grupo `level: None` ("nível ?"), no fim da lista. As runs de lucro "?" ficam fora dos números e contam em
`left_out`, como nas outras estatísticas (stats.py).
"""

from truediv.noise import p50_interval
from truediv.stats import MIN_OVERALL_RUNS, Sample, _counted, _group_by, _rates, percentile


def by_level(items: list[Sample], pause_hideout: bool) -> list[dict]:
    rows = []
    for (level,), group in _group_by(items, lambda sample: (sample.area_level,)).items():
        counted, rates = _counted(group), _rates(group, pause_hideout)
        profits = [sample.profit for sample in counted]
        enough = len(profits) >= MIN_OVERALL_RUNS
        rows.append({
            "level": level, "runs": len(counted), "maps": len({sample.area for sample in counted}),
            **{f"p{q}": percentile(profits, q) if enough else None for q in (25, 50, 75)},
            **(rates if enough else {**rates, "div_per_hour_map": None, "div_per_hour_real": None}),
            **p50_interval(profits),
        })
    return sorted(rows, key=lambda row: (row["level"] is None, row["level"] or 0))
