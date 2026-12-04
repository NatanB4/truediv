"""Estatísticas por mapa e por estratégia (Sprint 5), entregues no campo `stats` da dashboard.

Base: runs fechadas e lidas do SQLite, sem as de lucro "?" (G2 e G3, truediv/coverage.py e confidence.py):
percentis, medianas e taxas saem dos mesmos mapas. As "?" vão contadas em `left_out`, e `rate_level` marca
o lucro e as taxas como estimados ("approx") se algum mapa da linha é "~". Grupo em que só sobraram "?"
continua na lista, com `runs` 0 e sem números. Lucro de uma run = loot − custo congelado na entrada.

Período: tudo é calculado para cada período do seletor da dashboard
(`PERIODS`: sessão, hoje, 7 dias, 30 dias, tudo) e vai em `stats.periods[id]`.
O recorte é pelo início da run; os limites de hoje/7 dias/30 dias são os mesmos
do comando `history` (`period_starts`). A sessão é a do tracker atual: runs que
começaram a partir do primeiro mapa dela.

Grupo = mapa (área) × estratégia (perfil de custo). Por grupo: p25, p50 e p75
do lucro (interpolação linear entre as posições ordenadas, como
`numpy.percentile`), Div/h em mapa (lucro ÷ tempo em mapa) e Div/h com Hideout
(lucro ÷ duração da run, do início até o próximo mapa ou o fim da sessão).

Jackpot (outlier). Calculado só com as runs do período. Só grupos com pelo
menos 5 runs no período marcam jackpot. Uma run é
jackpot se cumprir ao menos uma regra:
1. lucro > p75 + 3 × IQR do grupo (IQR = p75 − p25);
2. um único item vale ≥ 50% do loot da run e ≥ 10× a mediana do loot bruto do
   grupo (a mediana do loot, e não a do lucro, porque compara valor de item com
   valor de item e não some quando o custo zera o lucro típico). Sem mediana
   positiva, a regra 2 não se aplica.
"Sem jackpot" (`base_p50`) é a mesma estatística calculada sem os jackpots.

Estratégias = perfis de custo. O jackpot vale o que o grupo do mapa marcou: uma
run é jackpot na estratégia se foi jackpot no seu mapa.

A sessão atual (`session_stats`) segue a regra única de `truediv/coverage.py`: as taxas
deixam de fora só os mapas "?" (lucro e tempo dos mesmos mapas) e o tempo de sessão é a soma
das janelas dos mapas, sem o tempo com o motor fechado.

Pausa do Hideout (configuração `pause_hideout` no SQLite, padrão desligada):
ligada, o tempo da sessão e o Div/h com Hideout descontam o tempo parado no Hideout;
o Div/h em mapa não muda. Runs gravadas antes da coluna `hideout_seconds` têm
0 s de Hideout e não mudam com a pausa.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median
from typing import Callable

from truediv.messages import MessageText, message_text
from truediv import coverage
from truediv.confidence import Level
from truediv.coverage import per_hour
from truediv.payloads import display_area
from truediv.run_check import aware
from truediv.runs import RunTracker
from truediv.store import ANY_LEAGUE, RunStore

PAUSE_SETTING = "pause_hideout"
MIN_JACKPOT_RUNS = 5
MIN_OVERALL_RUNS = 5  # mesma amostra mínima dos grupos: abaixo disto a faixa geral vem null
IQR_FACTOR = 3.0
ITEM_LOOT_SHARE = 0.5
ITEM_MEDIAN_FACTOR = 10.0
NO_PROFILE_NAME = "Sem estratégia"
PERIODS = ("session", "today", "week", "month", "all")  # ids do seletor da dashboard (RANGES)


def period_starts(now: datetime) -> dict[str, datetime]:
    """Início de hoje, 7 dias e 30 dias; fonte única para `history` e para as estatísticas."""
    return {
        "today": now.replace(hour=0, minute=0, second=0, microsecond=0),
        "week": now - timedelta(days=7),
        "month": now - timedelta(days=30),
    }


def percentile(values: list[float], q: float) -> float | None:
    """Percentil `q` (0–100) com interpolação linear; None sem valores."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


@dataclass(frozen=True)
class Sample:
    started_at: str
    area: str
    profile_id: int | None
    profile_name: str | None
    loot: float
    top_item: float
    cost: float
    map_seconds: float
    total_seconds: float
    hideout_seconds: float
    area_level: int | None = None  # nível do mapa (None nas runs antigas)
    level: Level = Level.FIRM  # nível do lucro ("firme", "~" ou "?"; run_level.py)
    cost_unpriced: bool = False

    @property
    def counts(self) -> bool:
        """Entra nos números; a run "?" só é contada em `left_out`."""
        return self.level is not Level.UNKNOWN

    @property
    def profit(self) -> float:
        return self.loot - self.cost

    def real_seconds(self, pause_hideout: bool) -> float:
        return max(0.0, self.total_seconds - (self.hideout_seconds if pause_hideout else 0.0))


def _profile(cost, profiles: list[dict]) -> tuple[int | None, str | None]:
    """Perfil da run: pelo id; runs antigas sem id usam o nome se ele for único."""
    if cost is None:
        return None, None
    names = {profile["id"]: profile["name"] for profile in profiles}
    if cost.profile_id is not None:
        return cost.profile_id, names.get(cost.profile_id, cost.profile)
    if cost.source == "profile" and cost.profile:
        same = [pid for pid, name in names.items() if name == cost.profile]
        if len(same) == 1:
            return same[0], cost.profile
    return None, None


def samples(records: list[dict], profiles: list[dict]) -> list[Sample]:
    result = []
    for record in records:
        values = [qty * unit for qty, unit in record["loot"].values()]
        ended = aware(record["ended_at"]) if record["ended_at"] else None  # sem fim: é uma run "?"
        window = coverage.window_seconds(aware(record["started_at"]), ended, record["map_seconds"])
        cost = record["cost"]
        profile_id, profile_name = _profile(cost, profiles)
        result.append(Sample(
            record["started_at"], record["area"], profile_id, profile_name, sum(values),
            max(values, default=0.0), cost.total if cost else 0.0,
            record["map_seconds"], window, record.get("hideout_seconds") or 0.0,
            record.get("area_level"), record.get("level", Level.FIRM), cost_unpriced=bool(cost and cost.unpriced),
        ))
    return result


def jackpots(group: list[Sample]) -> set[str]:
    """`started_at` das runs jackpot do grupo (regras no docstring do módulo)."""
    if len(group) < MIN_JACKPOT_RUNS:
        return set()
    profits = [sample.profit for sample in group]
    p25, p75 = percentile(profits, 25), percentile(profits, 75)
    fence = p75 + IQR_FACTOR * (p75 - p25)
    loot_median = median(sample.loot for sample in group)
    flagged = set()
    for sample in group:
        by_profit = sample.profit > fence
        by_item = (loot_median > 0 and sample.loot > 0 and sample.top_item >= ITEM_LOOT_SHARE * sample.loot
                   and sample.top_item >= ITEM_MEDIAN_FACTOR * loot_median)
        if by_profit or by_item:
            flagged.add(sample.started_at)
    return flagged


def _counted(group: list[Sample]) -> list[Sample]:
    return [sample for sample in group if sample.counts]


def _rates(group: list[Sample], pause_hideout: bool) -> dict:
    """As taxas de um grupo, o tempo que divide cada uma (a tela mostra "—" nos primeiros minutos), a marca delas e
    quantos "?" ficaram de fora."""
    counted = _counted(group)
    profit = sum(sample.profit for sample in counted)
    map_seconds = sum(sample.map_seconds for sample in counted)
    real_seconds = sum(sample.real_seconds(pause_hideout) for sample in counted)
    return {
        "div_per_hour_map": per_hour(profit, map_seconds),
        "div_per_hour_real": per_hour(profit, real_seconds),
        "map_seconds": map_seconds,
        "real_seconds": real_seconds,
        "rate_level": coverage.rate_level(sample.level for sample in counted),
        "left_out": len(group) - len(counted),
    }


def _group_by(items: list[Sample], key: Callable[[Sample], tuple]) -> dict[tuple, list[Sample]]:
    groups: dict[tuple, list[Sample]] = {}
    for sample in items:
        groups.setdefault(key(sample), []).append(sample)
    return groups


def overall(items: list[Sample]) -> dict:
    """Faixa do lucro de todos os mapas do período (card "Lucro típico por mapa")."""
    counted = _counted(items)
    profits = [sample.profit for sample in counted]
    enough = len(profits) >= MIN_OVERALL_RUNS
    return {"runs": len(profits), "left_out": len(items) - len(profits),
            "rate_level": coverage.rate_level(sample.level for sample in counted),
            **{f"p{q}": percentile(profits, q) if enough else None for q in (25, 50, 75)}}


def group_stats(records: list[dict], profiles: list[dict], pause_hideout: bool) -> dict:
    """`by_map`, `strategies` e `overall` do contrato. `records`: todas as runs, com o nível do lucro em `level`
    (`RunStore.stats_records`); sem ele a run conta."""
    items = samples(records, profiles)
    by_map, flagged = [], set()
    for (area, level, profile_id), group in _group_by(items, lambda s: (s.area, s.area_level, s.profile_id)).items():
        counted = _counted(group)
        marked = jackpots(counted)
        flagged |= marked
        profits = [sample.profit for sample in counted]
        base = [sample.profit for sample in counted if sample.started_at not in marked]
        by_map.append({
            "area": area, "area_name": display_area(area), "area_level": level, "profile_id": profile_id,
            "profile_name": group[-1].profile_name, "runs": len(counted),
            "p25": percentile(profits, 25), "p50": percentile(profits, 50), "p75": percentile(profits, 75),
            "base_p50": percentile(base, 50), "jackpots": len(marked), **noise.p50_interval(profits),
            "jackpot_runs": sorted(marked), **_rates(group, pause_hideout),
        })
    strategies = []
    for (profile_id,), group in _group_by(items, lambda s: (s.profile_id,)).items():
        counted = _counted(group)
        hits = sum(1 for sample in counted if sample.started_at in flagged)
        strategies.append({
            "profile_id": profile_id, "profile_name": group[-1].profile_name or NO_PROFILE_NAME,
            "runs": len(counted), "p50": percentile([s.profit for s in counted], 50),
            **noise.p50_interval([s.profit for s in counted]),
            "base_p50": percentile([s.profit for s in counted if s.started_at not in flagged], 50),
            **_rates(group, pause_hideout), "jackpot_rate": hits / len(counted) if counted else None,
            "avg_cost": sum(sample.cost for sample in counted) / len(counted) if counted else None,
            "avg_cost_level": coverage.rate_level(Level.APPROX if sample.cost_unpriced else Level.FIRM for sample in counted),
        })
    by_map.sort(key=lambda row: (row["area_name"], row["area_level"] or 0, row["profile_name"] or ""))
    strategies.sort(key=lambda row: (-row["runs"], row["profile_name"]))
    # F4, F9 e F10 (módulos próprios): por nível, "ainda é ruído?" e para onde vai o tempo.
    # O mesmo teste de intervalo decide os três vereditos (estratégia, mapa e nível).
    levels = level_stats.by_level(items, pause_hideout)
    return {"by_map": by_map, "strategies": strategies, "overall": overall(items),
            "by_level": levels, "noise": noise.verdict(strategies), "map_noise": noise.map_verdict(by_map),
            "level_noise": noise.level_verdict(levels),
            "time": time_split.time_split(records, pause_hideout)}


from truediv import level_stats, noise, time_split  # noqa: E402 - usam Sample e percentile daqui


def period_stats(records: list[dict], profiles: list[dict], pause_hideout: bool,
                 now: datetime, session_started: datetime | None) -> dict:
    """`by_map` e `strategies` de cada período; o jackpot de um período usa só as runs dele."""
    starts: dict[str, datetime | None] = {**period_starts(now), "session": session_started}
    dated = [(aware(record["started_at"]), record) for record in records]
    result = {}
    for period in PERIODS:
        since = starts.get(period)
        if period == "all":
            chosen = records
        elif since is None:  # sessão sem mapa ainda
            chosen = []
        else:
            chosen = [record for started, record in dated if started >= since]
        result[period] = group_stats(chosen, profiles, pause_hideout)
    return result


def session_stats(tracker: RunTracker, now: datetime, pause_hideout: bool) -> dict:
    """Tempo e taxas da sessão atual; a pausa só tira o Hideout do tempo total."""
    totals = coverage.totals(coverage.tracker_figures(tracker, now), pause_hideout)
    return {
        "seconds": totals["real_seconds"],
        "seconds_map": totals["map_seconds"],
        "div_per_hour_map": totals["rate_map"],
        "div_per_hour_real": totals["rate_real"],
        # O que sustenta as taxas: a marca, o tempo dos mesmos mapas (com a pausa) e quantos entraram e ficaram de fora.
        "rate_level": totals["rate_level"],
        "rate_map_seconds": totals["rate_map_seconds"],
        "rate_real_seconds": totals["rate_real_seconds"],
        "coverage": totals["coverage"],
    }


class StatsDesk:
    """Guarda a configuração e recalcula os períodos só quando uma run fecha, algo muda ou vira a hora.

    A virada da hora no cache faz "hoje" trocar à meia-noite e as janelas de 7 e
    30 dias andarem com atraso de no máximo 1 h. Os períodos são de uma sessão do
    jogador (ou de todas, com `session_id` None); o período "session" só existe
    na sessão ativa (as runs do tracker atual).
    """

    def __init__(self, store: RunStore) -> None:
        self.store = store
        self._cache: dict[tuple, tuple[tuple, dict]] = {}  # (sessão, liga) → (chave, períodos)
        self._leagues: dict[int | None, tuple[tuple, list[dict]]] = {}

    @property
    def pause_hideout(self) -> bool:
        return self.store.setting(PAUSE_SETTING) == "1"

    def set_pause_hideout(self, on: object) -> MessageText:
        if not isinstance(on, bool):
            raise ValueError(message_text("engine.stats.pause_invalid"))
        self.store.set_setting(PAUSE_SETTING, "1" if on else "0")
        self.invalidate()
        return message_text("engine.stats.hideout_paused") if on else message_text("engine.stats.hideout_counted")

    def invalidate(self) -> None:
        self._cache.clear()
        self._leagues.clear()

    def periods(self, session_id: int | None, tracker: RunTracker, now: datetime, active: bool,
                pause: bool | None = None, league: object = ANY_LEAGUE) -> dict:
        """`league`: só os mapas daquela liga (`store.league_filter`). Medianas e comparações nunca
        juntam ligas: cada uma é uma economia."""
        pause = self.pause_hideout if pause is None else pause
        closed = sum(1 for run in tracker.runs if run.ended_at is not None)
        started = tracker.session_started if active else None
        key = (id(tracker), closed, pause, started, now.strftime("%Y-%m-%d %H"))
        cached = self._cache.get((session_id, league))
        if cached is None or cached[0] != key:
            current = tracker.current
            live = (current.started_at.isoformat(), current.seed) if current is not None else None
            records = self.store.stats_records(session_id, league, live)
            groups = period_stats(records, self.store.profiles(), pause, now, started)
            cached = self._cache[(session_id, league)] = (key, groups)
        return cached[1]

    def leagues(self, session_id: int | None, tracker: RunTracker) -> list[dict]:
        """Ligas com mapas fechados na sessão (ou em todas), para a dashboard oferecer as estatísticas de cada
        uma; `league` None = mapas sem liga registrada. `runs` são os que contam e `left_out`, os de lucro "?":
        a liga que só tem mapas "?" continua na lista, com `runs` 0."""
        key = (id(tracker), sum(1 for run in tracker.runs if run.ended_at is not None))
        cached = self._leagues.get(session_id)
        if cached is None or cached[0] != key:
            rows = [{"league": league, "runs": runs, "left_out": left_out}
                    for league, runs, left_out in self.store.league_counts(session_id)]
            cached = self._leagues[session_id] = (key, rows)
        return cached[1]

    def payload(self, tracker: RunTracker, now: datetime, session_id: int | None = None,
                league: object = ANY_LEAGUE) -> dict:
        pause = self.pause_hideout
        return {"pause_hideout": pause, "session": session_stats(tracker, now, pause),
                "periods": self.periods(session_id, tracker, now, True, pause, league)}
