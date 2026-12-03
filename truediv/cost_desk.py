"""Comandos de custo vindos da interface: perfis, perfil ativo, custo por run e usos dos tablets."""

import json

from truediv.command_input import is_int, strict_id
from truediv.contracts import Catalog
from truediv.costs import (MAX_QUANTITY, UNIT_CAP, CostLine, ExtraPrice, InvalidProfile, RunCost, price_profile, tablet_key,
                           validate_profile, whole_uses)
from truediv.quotes import Inventory, inventory_from_json
from truediv.runs import RunTracker
from truediv.store import RunStore

SUGGESTION = "suggestion"


def suggested_cost(consumed: Inventory, catalog: Catalog) -> RunCost:
    lines = []
    for key, stack in consumed.items():
        if not (0 < stack.quantity <= MAX_QUANTITY and 0 <= stack.value_divine_unit <= UNIT_CAP):
            raise InvalidProfile("O consumo excede o limite do custo sugerido. Escolha outro custo para este mapa.")
        item = catalog.get(key)
        lines.append(CostLine(item.name if item else key, stack.quantity, stack.value_divine_unit, key,
                              unpriced=stack.unpriced > 0))
    return RunCost(SUGGESTION, lines)


def _profile_id(value) -> int:
    """Id da estratégia: inteiro de verdade e positivo (`true` e `1.5` viravam o id 1)."""
    found = strict_id(value)
    if found is None:
        raise InvalidProfile("perfil inválido")
    return found


class CostDesk:
    def __init__(self, store: RunStore, catalog: Catalog) -> None:
        self.store = store
        self.catalog = catalog
        # Cotação do cache dos tablets e waystones (o motor liga ao leitor integrado quando ele existe).
        self.extra_price: ExtraPrice = lambda key: None
        # Comando que desfaz o último "tablet novo" (vai no aviso com "Desfazer"); o motor consome.
        self.undo: dict | None = None

    def active_id(self) -> int | None:
        value = self.store.setting("active_profile")
        return int(value) if value else None

    def active_profile(self) -> dict | None:
        active = self.active_id()
        return next((p for p in self.store.profiles() if p["id"] == active), None)

    def active_cost(self) -> RunCost | None:
        """Preço do perfil ativo agora, sem gastar uso de tablet."""
        profile = self.active_profile()
        return price_profile(profile, self.catalog, self.extra_price) if profile else None

    def entry_cost(self) -> RunCost | None:
        """Custo congelado na entrada de um mapa novo: gasta um uso de cada tablet do perfil ativo.

        Passado o último uso, o mapa seguinte começa um tablet novo (uso 1). Reentrar no mesmo
        mapa não chama isto (o RunTracker só precifica mapa novo)."""
        profile = self.active_profile()
        if not profile:
            return None
        uses = self._tablet_uses()
        spent = {}
        for component in profile["components"]:
            if component.get("kind") == "tablet" and not component.get("invalid"):  # inválido: sem cotação, sem uso
                key = tablet_key(profile["id"], component)
                used = uses.get(key, 0) + 1
                spent[key] = uses[key] = 1 if used > whole_uses(component) else used
        if spent:
            self.store.set_setting("tablet_uses", json.dumps(uses))
        return price_profile(profile, self.catalog, self.extra_price, spent)

    def _tablet_uses(self) -> dict[str, int]:
        try:
            data = json.loads(self.store.setting("tablet_uses") or "{}")
        except (TypeError, ValueError):
            return {}
        return {str(k): int(v) for k, v in data.items() if isinstance(v, int) and v >= 0} if isinstance(data, dict) else {}

    def profiles(self) -> list[dict]:
        """Perfis com o custo de agora e, em cada tablet, quantos usos o tablet atual já gastou."""
        uses = self._tablet_uses()
        out = []
        for profile in self.store.profiles():
            components = [{**c, "uses_spent": uses.get(tablet_key(profile["id"], c), 0)}
                          if c.get("kind") == "tablet" and not c.get("invalid") else c
                          for c in profile["components"]]
            priced = price_profile(profile, self.catalog, self.extra_price)
            # `cost_unpriced`: itens da estratégia sem cotação agora, fora de `cost` (não custam 0).
            out.append({**profile, "components": components, "cost": priced.total, "cost_unpriced": priced.unpriced})
        return out

    def handle(self, command: str, message: dict, tracker: RunTracker) -> str | None:
        """Executa o comando e devolve a mensagem para o usuário (ou None). Excluir uma estratégia exige `confirm: true`
        no próprio pedido: o diálogo da tela não basta, uma chamada direta o pularia."""
        if command == "profile_delete" and message.get("confirm") is not True:
            raise InvalidProfile("A estratégia não foi removida: falta confirmar a exclusão.")
        if command == "profile_save":
            profile = validate_profile(message.get("profile") or {}, self.catalog)
            raw_id = message.get("id")
            self.store.save_profile(profile, self._existing(raw_id) if raw_id is not None else None)
            return f"Perfil “{profile['name']}” salvo."
        if command == "profile_delete":
            self.store.delete_profile(self._existing(message.get("id")))
            return "Perfil removido."
        if command == "profile_activate":
            raw_id = message.get("id")
            if raw_id is None:
                self.store.set_setting("active_profile", None)
                return "Nenhum perfil ativo: mapas novos ficam sem custo."
            profile_id = self._existing(raw_id)
            self.store.set_setting("active_profile", str(profile_id))
            return "Perfil ativo trocado. Vale para os próximos mapas."
        if command == "run_cost":
            return self._run_cost(message, tracker)
        if command in ("tablet_new", "tablet_restore"):
            return self._tablet_count(command, message)
        return None

    def _existing(self, value) -> int:
        """Id de uma estratégia gravada; id que não existe é "não encontrado", nunca "salvo" ou "removido"."""
        profile_id = _profile_id(value)
        if not any(p["id"] == profile_id for p in self.store.profiles()):
            raise InvalidProfile("perfil não encontrado")
        return profile_id

    def _tablet_count(self, command: str, message: dict) -> str:
        """`tablet_new` zera a contagem do tablet (com desfazer); `tablet_restore` volta ao valor anterior."""
        profile_id = _profile_id(message.get("id"))
        profile = next((p for p in self.store.profiles() if p["id"] == profile_id), None)
        tablets = {tablet_key(profile_id, c): c for c in (profile or {}).get("components", [])
                   if c.get("kind") == "tablet" and not c.get("invalid")}
        key = str(message.get("key", ""))
        if key not in tablets:
            raise InvalidProfile("tablet não encontrado")
        uses = self._tablet_uses()
        label, undo = tablets[key]["label"], None
        if command == "tablet_new":
            undo = {"cmd": "tablet_restore", "id": profile_id, "key": key, "spent": uses.get(key, 0)}
            uses[key] = 0
            text = f"Contagem do {label} zerada."
        else:
            spent = message.get("spent")
            if not is_int(spent) or not 0 <= spent <= int(tablets[key]["uses"]):
                raise InvalidProfile("contagem inválida")
            uses[key] = spent
            text = f"Contagem do {label} restaurada."
        self.store.set_setting("tablet_uses", json.dumps(uses))
        self.undo = undo or self.undo
        return text

    def _run_cost(self, message: dict, tracker: RunTracker) -> str:
        started_at, seed = str(message.get("started_at", "")), message.get("seed")
        source = message.get("source")
        if not is_int(seed):
            raise InvalidProfile("mapa não encontrado")
        run = next((r for r in tracker.runs if r.started_at.isoformat() == started_at and r.seed == seed), None)
        record = None
        if run is None:
            record = self.store.run_record(started_at, seed)
            if record is None:
                raise InvalidProfile("mapa não encontrado")
        if source == "profile":
            profile_id = _profile_id(message.get("profile_id"))
            profile = next((p for p in self.store.profiles() if p["id"] == profile_id), None)
            if profile is None:
                raise InvalidProfile("perfil não encontrado")
            cost = price_profile(profile, self.catalog, self.extra_price)
        elif source == SUGGESTION:
            consumed = run.consumed if run else inventory_from_json(record["consumed"])
            cost = suggested_cost(consumed, self.catalog)
        elif source == "none":
            cost = RunCost("custom", [])
        else:
            raise InvalidProfile("origem de custo desconhecida")
        if run is not None:
            before, run.cost = run.cost, cost
            try:
                self.store.save(run)
            except BaseException:  # não gravou: a tela diz que nada mudou, e a próxima gravação não leva a troca
                run.cost = before
                raise
            tracker.version += 1
        else:
            self.store.set_run_cost(started_at, seed, cost)
        return "Custo do mapa atualizado."
