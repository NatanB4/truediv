"""Converte runs, itens e custos para o JSON que o overlay e a dashboard leem."""

from datetime import UTC, datetime
import re
from typing import Callable

from truediv.contracts import Catalog
from truediv.costs import RunCost, check_cost, price_now
from truediv.coverage import RunState, run_state
from truediv.quotes import attach, describe, fully_recorded, inventory_from_json
from truediv.runs import Inventory, Run, RunTracker, counted, value_of


def baseline_read_at(tracker: RunTracker) -> str | None:
    """`state.baseline_read_at`: primeira grade lida na sessão ativa, ISO em UTC; None antes dela."""
    at: datetime | None = tracker.first_inventory_at
    return at.astimezone(UTC).isoformat() if at else None


def free_cells_state(tracker: RunTracker) -> tuple[int | None, str | None]:
    """`state.free_cells` e `state.free_cells_at` (ISO em UTC) da última leitura da sessão ativa."""
    at = tracker.free_cells_at
    return tracker.free_cells, at.astimezone(UTC).isoformat() if at else None


def display_area(area: str | None) -> str:
    """'MapIceCave' → 'Ice Cave'; 'HideoutRemidusMonastery_' → 'Hideout'."""
    if not area:
        return ""
    if area.startswith("Hideout"):
        return "Hideout"
    name = area.removeprefix("Map").strip("_")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)


def stacks(raw: dict, quotes: str | None = None) -> Inventory:
    """Pilhas de um JSON do banco; `quotes` é a procedência gravada junto (`runs.quotes_json`)."""
    return attach(raw, quotes)


Description = tuple[str, str, str | None]


class Payloads:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        # Ícone e descrição já achados, por chave. Resolver o caminho do ícone no disco custa
        # ~0,4 ms no Windows por item, e o histórico tem milhares de itens. Só guarda o que
        # achou ícone: um ícone baixado depois ainda aparece.
        self.revision = 0
        self._icons: dict[str, str] = {}
        self._described: dict[str, Description] = {}
        self._describe: Callable[[str], Description | None] = lambda key: None
        # Itens do leitor integrado fora do catálogo de moedas (UniqueReader.label_items), para a conferência.
        self.label_items: Callable[[], list[tuple[str, str, str, str | None, float | None, bool]]] = list
        # As duas cotações de AGORA de um item (poe.ninja e comunitária), para comparar e sugerir preço.
        # O valor, a fonte e a faixa do loot vêm sempre do que foi gravado com a pilha (truediv/quotes.py).
        self.quote: Callable[[str, float], dict] = lambda key, unit: {
            "ninja_divine": unit or None, "community_divine": None, "votes": 0}

    @property
    def describe(self) -> Callable[[str], Description | None]:
        """Itens fora do catálogo de moedas (únicos): devolve (nome, categoria, ícone) ou None."""
        return self._cached_describe

    @describe.setter
    def describe(self, function: Callable[[str], Description | None]) -> None:
        self._describe = function
        self.revision += 1  # nomes e ícones dos únicos mudam: caches de payload refazem
        self._described.clear()
        self._icons.clear()

    def _cached_describe(self, key: str) -> Description | None:
        found = self._described.get(key)
        if found is None:
            found = self._describe(key)
            if found is not None and found[2] is not None:
                self._described[key] = found
        return found

    def name(self, key: str) -> str:
        """Nome do item de uma chave do app (o do catálogo de moedas vence, como na faixa de preço)."""
        item = self.catalog.get(key)
        extra = None if item else self.describe(key)
        return item.name if item else extra[0] if extra else key

    def icon(self, key: str) -> str | None:
        extra = self.describe(key)
        if extra:
            return extra[2]
        found = self._icons.get(key)
        if found is None:
            item = self.catalog.get(key)
            found = item.icon_path.resolve().as_uri() if item and item.icon_path.exists() else None
            if found is not None:
                self._icons[key] = found
        return found

    def excluded(self, keys: list) -> list[dict]:
        rows = []
        for key in dict.fromkeys(k for k in keys if isinstance(k, str)):
            item, extra = self.catalog.get(key), self.describe(key)
            rows.append({"id": key, "name": extra[0] if extra else item.name if item else key, "icon": self.icon(key)})
        return rows

    def items(self, inventory: Inventory) -> list[dict]:
        """Linhas de loot. `unit` (None = sem cotação), `total`, `source`, `quotes` e a faixa são os
        gravados com a pilha, não o estado de agora; pilha de antes da procedência vem com
        `recorded` falso. O lucro soma `total`; o que está sem cotação fica fora e conta em `unpriced`."""
        rows = []
        for key, stack in inventory.items():
            item = self.catalog.get(key)
            extra = self.describe(key)
            now = self.quote(key, stack.value_divine_unit)
            rows.append({
                "id": key,
                "name": extra[0] if extra else item.name if item else key,
                "icon": self.icon(key),
                "category": extra[1] if extra else item.category if item else "Outros",
                "quantity": stack.quantity,
                **describe(stack),
                "ninja_divine": now.get("ninja_divine"),
                "community_divine": now.get("community_divine"),
                "votes": now.get("votes", 0),
            })
        return sorted(rows, key=lambda row: -row["total"])

    def revelation(self, run: Run, loot: Inventory, reference_divine: float, median: dict | None = None) -> dict:
        """`median`: o lucro do mapa contra a sua mediana (truediv/map_median.py), ou None sem amostra."""
        return {"type": "loot_revelation", "items": self.items(loot),
                "profit_divine": run.profit_divine, "reference_divine": reference_divine, "median": median}

    def cost(self, cost: RunCost | None) -> dict | None:
        if cost is None:
            return None
        data = cost.to_dict()
        for line in data["lines"]:
            line["icon"] = self.icon(line["item_id"]) if line["item_id"] else None
        return data

    def _common(self, *, started_at: str, area: str, seed: int, entries: int, deaths: int, seconds: float,
                loot: Inventory, missing: int, cost: RunCost | None, consumed: Inventory,
                stale: list[int], level: int | None = None, league: str | None = None,
                confirmed: bool = False, state: RunState = RunState.CONFIRMED, excluded: list | None = None,
                damaged: bool = False, recorded: bool = False, consumption_pending: bool = False) -> dict:
        """`loot` já sem os itens "não foi drop". `league` None = mapa de antes do registro da liga.
        `state`: aguardando, parcial ou confirmado (coverage.py)."""
        loot_divine = value_of(loot)
        cost_divine = cost.total if cost else 0.0
        return {
            "league": league,
            "league_confirmed": confirmed,
            "loot_recorded": recorded,  # todo o loot gravado, com o "não foi drop", tem a procedência por inteiro
            # Itens do loot com unidades sem cotação: ficaram fora de `loot_divine` (não entram como 0).
            "unpriced_items": sum(1 for stack in loot.values() if stack.unpriced),
            "started_at": started_at,
            "area": area,
            "name": display_area(area),
            "area_level": level,
            "seed": seed,
            "entries": entries,
            "deaths": deaths,
            "seconds": seconds,
            "loot_divine": loot_divine,
            "cost_divine": cost_divine,
            "profit_divine": loot_divine - cost_divine,
            "incomplete": missing > 0,
            "damaged": damaged,  # campo secundário ilegível no banco, lido neutro (run_check.py)
            "state": state.value,
            # Entradas cuja base não foi lida no Hideout antes do mapa.
            "stale_entries": list(stale),
            "loot": self.items(loot),
            # Itens marcados como "não foi drop": a dashboard lista e devolve depois que o aviso some.
            "excluded": self.excluded(excluded or []),
            "cost": self.cost(cost),
            "cost_unpriced": cost.unpriced if cost else 0,  # linhas do custo sem cotação: fora de `cost_divine`
            "consumed": self.items(consumed),
            "consumption_pending": consumption_pending,
            "cost_check": check_cost(cost, {key: stack.quantity for key, stack in consumed.items()}),
        }

    def run(self, run: Run, seconds: float, active: bool, waiting: bool = False) -> dict:
        """`active`: é o mapa aberto do tracker; `waiting`: a entrada em andamento dele espera a volta."""
        return {"number": run.number, "active": active, **self._common(
            started_at=run.started_at.isoformat(), area=run.area, seed=run.seed, entries=run.entries,
            deaths=run.deaths, seconds=seconds, loot=run.counted_loot, missing=run.missing_segments,
            cost=run.cost, consumed=run.consumed, stale=run.stale_baseline_entries, level=run.area_level,
            league=run.league, confirmed=run.league_confirmed, excluded=list(run.excluded or []), damaged=run.damaged,
            recorded=fully_recorded(run.loot), consumption_pending=run.consumption_pending,
            state=run_state(run.missing_segments, closed=run.ended_at is not None, live=active, waiting=waiting),
        )}

    def record(self, record: dict) -> dict:
        """Run lida do SQLite (histórico)."""
        return self._common(
            started_at=record["started_at"], area=record["area"], seed=record["seed"],
            entries=record["entries"], deaths=record["deaths"], seconds=record["map_seconds"],
            loot=stacks(counted(record["loot"], record.get("excluded") or []), record.get("quotes")),
            missing=record["missing_segments"], cost=record["cost"],
            consumed=inventory_from_json(record["consumed"]), stale=record.get("stale_baseline_entries", []),
            level=record.get("area_level"), league=record.get("league"),
            confirmed=bool(record.get("league_confirmed")), excluded=record.get("excluded") or [],
            damaged=bool(record.get("damaged")), recorded=fully_recorded(stacks(record["loot"], record.get("quotes"))),
            consumption_pending=bool(record.get("consumption_pending")),
            state=run_state(record["missing_segments"], closed=record["ended_at"] is not None),
        )

    def catalog_items(self, label: bool = False) -> list[dict]:
        """Catálogo do seletor. `label`: o da conferência, ampliado com o que o leitor integrado reconhece
        (únicos e monetários extras), para corrigir uma leitura errada de qualquer item que ele lê.
        `value_divine` None = sem cotação agora (não é valer 0)."""
        rows = [{"id": item.id, "name": item.name, "category": item.category, "icon": self.icon(item.id),
                 "value_divine": price_now(self.catalog, item), "stackable": True}
                for item in self.catalog.items() if not label or (item.id.strip() and item.name.strip())]
        if label:
            known = {row["id"] for row in rows}
            rows += [{"id": key, "name": name, "category": category, "icon": icon, "value_divine": value,
                      "stackable": stackable}
                     for key, name, category, icon, value, stackable in self.label_items()
                     if key.strip() and name.strip() and key not in known]
        return sorted(rows, key=lambda row: row["name"])
