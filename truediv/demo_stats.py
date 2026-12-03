"""Exemplo do campo `stats` para o demo (o motor real calcula em truediv/stats.py).

Separado de truediv/demo.py sem mudar nada: mesma função, mesmos números.
"""

from datetime import datetime, timedelta

from truediv.coverage import per_hour


def demo_stats(now: datetime, session: dict, pause: bool) -> dict:
    """Exemplo do campo `stats` (o motor real calcula em stats.py): vê a tela sem jogar. A taxa da sessão é a do motor:
    lucro e tempo dos mapas que entram nela (`coverage.totals`), e não de todos; a pausa do demo é um tempo inventado."""
    seconds = session["map_seconds"] * 1.1 if pause else session["session_seconds"]
    rate_seconds = session["rate_map_seconds"] * 1.1 if pause else session["rate_real_seconds"]
    real = per_hour(session["rate_divine"], rate_seconds) if pause else session["rate_real"]
    jackpot = (now - timedelta(hours=5)).isoformat()

    def row(area, name, profile_id, profile, runs, p25=None, p50=None, p75=None, base=None, jackpots=0, rate=None,
            level=None):
        full = runs >= 5
        return {"area": area, "area_name": name, "area_level": level, "profile_id": profile_id,
                "profile_name": profile, "runs": runs,
                "p25": p25 if full else None, "p50": p50 if full else None, "p75": p75 if full else None,
                "base_p50": base if full else None, "jackpots": jackpots if full else None,
                "jackpot_runs": [jackpot] if full and jackpots else [],
                "div_per_hour_map": rate if full else None, "div_per_hour_real": rate * 0.82 if full and rate else None}

    def strategy(profile_id, name, runs, p50=None, base=None, rate=None, jackpot_rate=None, cost=None, ci=None):
        full = runs >= 5
        return {"profile_id": profile_id, "profile_name": name, "runs": runs,
                "p50_low": ci[0] if full and ci else None, "p50_high": ci[1] if full and ci else None,
                "p50": p50 if full else None, "base_p50": base if full else None,
                "div_per_hour_map": rate if full else None, "div_per_hour_real": rate * 0.82 if full and rate else None,
                "jackpot_rate": jackpot_rate if full else None, "avg_cost": cost if full else None}

    everything = {
        "by_map": [
            row("MapIceCave", "Ice Cave", 1, "T15 juicado", 8, 0.42, 1.35, 2.8, 1.1, 2, 17.4, level=79),
            row("MapIceCave", "Ice Cave", 1, "T15 juicado", 6, 0.8, 1.9, 3.1, 1.6, 0, 21.2, level=80),
            row("MapIceCave", "Ice Cave", None, None, 3),
            row("MapPit", "Pit", 1, "T15 juicado", 9, -0.35, 0.9, 1.9, 0.8, 1, 11.2, level=79),
            row("MapPit", "Pit", 2, "Breach barato", 6, 0.1, 0.55, 1.05, 0.5, 0, 9.8, level=79),
        ],
        "strategies": [
            strategy(1, "T15 juicado", 23, 1.2, 0.98, 15.1, 0.13, 0.31, ci=(0.62, 1.74)),
            strategy(2, "Breach barato", 6, 0.55, 0.5, 9.8, 0.0, 0.06, ci=(0.08, 1.02)),
            strategy(None, "Sem estratégia", 3),
        ],
        "by_level": [
            {"level": 79, "runs": 23, "maps": 2, "p25": 0.2, "p50": 0.95, "p75": 2.1,
             "div_per_hour_map": 15.8, "div_per_hour_real": 12.9},
            {"level": 80, "runs": 6, "maps": 1, "p25": 0.8, "p50": 1.9, "p75": 3.1,
             "div_per_hour_map": 21.2, "div_per_hour_real": 17.4},
            {"level": 81, "runs": 2, "maps": 1, "p25": None, "p50": None, "p75": None,
             "div_per_hour_map": None, "div_per_hour_real": None},
            {"level": None, "runs": 3, "maps": 1, "p25": None, "p50": None, "p75": None,
             "div_per_hour_map": None, "div_per_hour_real": None},
        ],
        "noise": {"first": 1, "second": 2, "first_name": "T15 juicado", "second_name": "Breach barato",
                  "status": "noise", "maps_needed": 14, "over_limit": False},
        "map_noise": {"first": {"area": "MapIceCave", "area_level": 80, "profile_id": 1},
                      "second": {"area": "MapIceCave", "area_level": 79, "profile_id": 1},
                      "status": "noise", "maps_needed": 22, "over_limit": False},
        "level_noise": {"first": 80, "second": 79, "status": "noise", "maps_needed": 31, "over_limit": False},
        "time": {"runs": 32, "runs_measured": 29, "total": 4 * 3600 + 12 * 60, "deaths": 4, "profit": 38.6,
                 "seconds": {"map": 9780, "hideout": 3240, "loading": 1210, "deaths": 95, "other": 795},
                 "div_per_hour": 9.2, "gain": {"loading": 0.8, "deaths": 0.06, "hideout": 2.9}},
        # Proposta para o motor (ainda fora do contrato): faixa de todos os mapas do período.
        "overall": {"runs": 32, "p25": 0.42, "p50": 1.2, "p75": 2.8},
    }
    week = {
        "by_map": [
            row("MapIceCave", "Ice Cave", 1, "T15 juicado", 8, 0.5, 1.4, 2.6, 1.2, 1, 18.1, level=80),
            row("MapPit", "Pit", 2, "Breach barato", 5, 0.12, 0.6, 1.0, 0.6, 0, 10.2, level=79),
        ],
        "strategies": [strategy(1, "T15 juicado", 8, 1.4, 1.2, 18.1, 0.13, 0.3, ci=(1.1, 2.2)),
                       strategy(2, "Breach barato", 5, 0.6, 0.6, 10.2, 0.0, 0.06, ci=(0.2, 0.9))],
        "by_level": [
            {"level": 79, "runs": 5, "maps": 1, "p25": 0.12, "p50": 0.6, "p75": 1.0,
             "div_per_hour_map": 10.2, "div_per_hour_real": 8.4},
            {"level": 80, "runs": 8, "maps": 1, "p25": 0.5, "p50": 1.4, "p75": 2.6,
             "div_per_hour_map": 18.1, "div_per_hour_real": 14.8},
        ],
        "noise": {"first": 1, "second": 2, "first_name": "T15 juicado", "second_name": "Breach barato",
                  "status": "real", "maps_needed": None, "over_limit": False},
        "map_noise": {"first": {"area": "MapIceCave", "area_level": 80, "profile_id": 1},
                      "second": {"area": "MapPit", "area_level": 79, "profile_id": 2},
                      "status": "real", "maps_needed": None, "over_limit": False},
        "level_noise": {"first": 80, "second": 79, "status": "real", "maps_needed": None, "over_limit": False},
        "time": {"runs": 13, "runs_measured": 13, "total": 3600 + 40 * 60, "deaths": 1, "profit": 16.2,
                 "seconds": {"map": 3900, "hideout": 1260, "loading": 480, "deaths": 0, "other": 360},
                 "div_per_hour": 9.7, "gain": {"loading": 0.8, "deaths": None, "hideout": 2.7}},
        "overall": {"runs": 13, "p25": 0.3, "p50": 1.1, "p75": 2.4},
    }
    today = {
        "by_map": [row("MapIceCave", "Ice Cave", 1, "T15 juicado", 4, level=80)],
        "strategies": [strategy(1, "T15 juicado", 4)],
        "by_level": [{"level": 80, "runs": 4, "maps": 1, "p25": None, "p50": None, "p75": None,
                      "div_per_hour_map": None, "div_per_hour_real": None}],
        "noise": None, "map_noise": None, "level_noise": None,
        "time": {"runs": 4, "runs_measured": 4, "total": 1500, "deaths": 0, "profit": 4.1,
                 "seconds": {"map": 1020, "hideout": 300, "loading": 120, "deaths": 0, "other": 60},
                 "div_per_hour": 9.8, "gain": {"loading": 0.8, "deaths": None, "hideout": 2.2}},
        "overall": {"runs": 4, "p25": None, "p50": None, "p75": None},
    }
    for period in (everything, week, today):  # o que o motor manda em toda linha de taxa (stats._rates)
        for row_ in (*period["by_map"], *period["strategies"], *period["by_level"]):
            row_ |= {"map_seconds": 540.0 * row_["runs"], "real_seconds": 660.0 * row_["runs"], "left_out": 0,
                     "rate_level": "firm"}
        period["overall"] |= {"left_out": 0, "rate_level": "firm"}
        period["time"] |= {"left_out": 0, "rate_level": "firm", "closed": period["time"]["runs"]}
    return {
        "pause_hideout": pause,
        "session": {"seconds": seconds, "seconds_map": session["map_seconds"],
                    "div_per_hour_map": session["rate_map"], "div_per_hour_real": real, "rate_level": session["rate_level"],
                    "rate_map_seconds": session["rate_map_seconds"], "rate_real_seconds": rate_seconds,
                    "coverage": session["coverage"]},
        "periods": {"session": today, "today": today, "week": week, "month": everything, "all": everything},
    }
