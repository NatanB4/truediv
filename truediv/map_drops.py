"""O que cada mapa dá (F6): tabela pessoal de drops por mapa e por item.

Base: runs fechadas e completas (sem `missing_segments`), com o "não foi drop"
respeitado, filtradas no banco pela sessão e pelo início do período. Por mapa:

- `frequency`: em quantos mapas o item apareceu ÷ mapas;
- `avg_quantity`: quantidade média quando aparece;
- `value_per_map`: valor total do item ÷ mapas (valor congelado na leitura);
- `share`: valor cotado do item ÷ valor cotado de todo o loot do mapa.

Só itens com pelo menos `MIN_APPEARANCES` aparições entram na lista: um item
mal lido uma vez não vira "drop do mapa". O resto vai somado em `others`, para
as fatias fecharem 100% do valor cotado.

Os mapas que ficam de fora da tabela são contados por motivo (`left_out`): sem isso,
uma sessão só de mapas parciais parecia não ter mapa fechado nenhum. Item sem cotação
fica fora dos valores. `quantity` e `unpriced` contam as unidades totais e as sem cotação,
inclusive em `others`.
"""

import json

from truediv.run_check import IN_PERIOD, LEAGUE, READABLE, as_text, drop_row
from truediv.coverage import CLOSED_CONFIRMED_SQL
from truediv.payloads import display_area
from truediv.quotes import attach
from truediv.runs import Stack, counted
from truediv.store import ANY_LEAGUE, RunStore, league_filter

MIN_APPEARANCES = 3
COMMAND = "map_drops"


def _rows(store: RunStore, since: str | None, session_id: int | None, league: object = ANY_LEAGUE) -> list[tuple]:
    return store.db.execute(
        f"""SELECT area, loot_json, excluded_json, area_level, quotes_json FROM runs
           WHERE {CLOSED_CONFIRMED_SQL}
             AND {IN_PERIOD} AND (? IS NULL OR session_id = ?)
             AND (? OR {LEAGUE} IS ?)""",
        (since, since, session_id, session_id, *league_filter(league)),
    ).fetchall()


def aggregate(rows: list[tuple]) -> list[dict]:
    """Por mapa: mapas, loot médio e os itens (sem nome nem ícone; o `Payloads` completa)."""
    maps: dict[str, dict] = {}
    for area, loot_json, excluded_json, *rest in rows:
        entry = maps.setdefault(area, {"runs": 0, "loot": 0.0, "items": {}, "levels": set(), "unpriced_runs": 0})
        entry["runs"] += 1
        if rest and rest[0] is not None:
            entry["levels"].add(rest[0])
        loot = attach(counted(json.loads(loot_json), json.loads(excluded_json)), rest[1] if len(rest) > 1 else None)
        unpriced_run = False
        for key, stack in loot.items():
            quantity, unit, unpriced = stack.quantity, stack.value_divine_unit, stack.unpriced
            value = stack.value
            item = entry["items"].setdefault(
                key, {"appearances": 0, "quantity": 0, "value": 0.0, "unit": unit, "unpriced": 0})
            item["appearances"] += 1
            item["quantity"] += quantity
            item["value"] += value
            item["unpriced"] += unpriced
            entry["loot"] += value
            unpriced_run |= unpriced > 0
        entry["unpriced_runs"] += unpriced_run
    result = []
    for area, entry in maps.items():
        runs, loot = entry["runs"], entry["loot"]
        items = []
        quantity = unpriced = 0
        other_value = 0.0
        other_quantity = other_unpriced = 0
        for key, item in entry["items"].items():
            quantity += item["quantity"]
            unpriced += item["unpriced"]
            if item["appearances"] < MIN_APPEARANCES:
                other_value += item["value"]
                other_quantity += item["quantity"]
                other_unpriced += item["unpriced"]
                continue
            items.append({
                "id": key, "appearances": item["appearances"], "frequency": item["appearances"] / runs,
                "avg_quantity": item["quantity"] / item["appearances"], "value_per_map": item["value"] / runs,
                "share": item["value"] / loot if loot > 0 else 0.0, "unit": item["unit"],
                "quantity": item["quantity"], "unpriced": item["unpriced"],
            })
        items.sort(key=lambda row: -row["value_per_map"])
        result.append({
            "area": area, "area_name": display_area(area), "runs": runs, "loot_per_map": loot / runs,
            "levels": sorted(entry["levels"]), "unpriced_runs": entry["unpriced_runs"],
            "quantity": quantity, "unpriced": unpriced,
            "items": items, "others": {
                "value_per_map": other_value / runs, "share": other_value / loot if loot > 0 else 0.0,
                "quantity": other_quantity, "unpriced": other_unpriced,
            },
        })
    return sorted(result, key=lambda row: (-row["runs"], row["area_name"]))


def map_drops(store: RunStore, describe, since: str | None, session_id: int | None,
              league: object = ANY_LEAGUE) -> list[dict]:
    """`describe(inventory)` = `Payloads.items`: nome, ícone e categoria de cada item.
    `league`: só os mapas daquela liga (valores de ligas diferentes não se somam)."""
    maps = aggregate([drop_row(*row) for row in _rows(store, since, session_id, league)])
    for entry in maps:
        named = {row["id"]: row for row in describe({item["id"]: Stack(1, item["unit"]) for item in entry["items"]})}
        for item in entry["items"]:
            row = named.get(item["id"], {})
            item.update(name=row.get("name", item["id"]), icon=row.get("icon"), category=row.get("category"))
    return maps


def left_out(store: RunStore, since: str | None, session_id: int | None, league: object = ANY_LEAGUE,
             current: tuple[str, int] | None = None) -> dict:
    """Quantos mapas da sessão e do período entram na tabela (`counted`) e quantos ficam de fora, por motivo:

    - `partial`: fechados com alguma entrada sem leitura (o loot é um piso);
    - `open`: o mapa em andamento (`current`: início e seed), que entra quando fechar;
    - `unfinished`: ficou aberto sem ser o mapa em andamento (o motor fechou sem encerrá-lo);
    - `other_league`: de outra liga; `no_league`: sem liga registrada. Valem para qualquer estado do mapa;
    - `unreadable`: registro fora das somas pela mesma regra da lista de mapas ilegíveis.

    `areas`: os parciais e inacabados por mapa, para dizer qual mapa tem dado que não entrou."""
    found = dict.fromkeys(("counted", "partial", "open", "unfinished", "unreadable", "other_league", "no_league"), 0)
    areas: dict[str, dict] = {}
    for area, started, seed, ended, complete, run_league, readable in store.db.execute(
            f"""SELECT area, started_at, seed, ended_at, missing_segments = 0, {LEAGUE}, {READABLE} FROM runs
                WHERE {IN_PERIOD} AND (? IS NULL OR session_id = ?)""",
            (since, since, session_id, session_id)):
        if league is not ANY_LEAGUE and run_league != league:
            reason = "no_league" if run_league is None else "other_league"
        elif not readable:
            reason = "unreadable"
        elif ended is not None:
            reason = "counted" if complete else "partial"
        else:
            reason = "open" if (started, seed) == current else "unfinished"
        found[reason] += 1
        area = area if isinstance(area, str) else as_text(area)  # nome ilegível: o que dá para mostrar
        if reason in ("partial", "unfinished"):
            entry = areas.setdefault(area, {"area": area, "area_name": display_area(area), "partial": 0, "unfinished": 0})
            entry[reason] += 1
    ordered = sorted(areas.values(), key=lambda row: (-row["partial"] - row["unfinished"], row["area_name"]))
    return {**found, "areas": ordered}
