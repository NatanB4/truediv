"""Cost commands from the UI: profiles, active profile, cost per run, and tablet uses."""

import json

from truediv.messages import MessageText, message_text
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
            raise InvalidProfile(message_text("engine.cost.suggestion_limit"))
        item = catalog.get(key)
        lines.append(CostLine(item.name if item else key, stack.quantity, stack.value_divine_unit, key,
                              unpriced=stack.unpriced > 0))
    return RunCost(SUGGESTION, lines)


def _profile_id(value) -> int:
    """Strategy ID: an actual positive integer (`true` and `1.5` used to become ID 1)."""
    found = strict_id(value)
    if found is None:
        raise InvalidProfile(message_text("engine.cost.profile_invalid"))
    return found


class CostDesk:
    def __init__(self, store: RunStore, catalog: Catalog) -> None:
        self.store = store
        self.catalog = catalog
        # Quotes from the tablet and waystone cache (the engine hooks this up to the integrated reader when present).
        self.extra_price: ExtraPrice = lambda key: None
        # Command to undo the last "new tablet" (included in the notice with "Undo"). The engine consumes it.
        self.undo: dict | None = None

    def active_id(self) -> int | None:
        value = self.store.setting("active_profile")
        return int(value) if value else None

    def active_profile(self) -> dict | None:
        active = self.active_id()
        return next((p for p in self.store.profiles() if p["id"] == active), None)

    def active_cost(self) -> RunCost | None:
        """Current cost of the active profile, without consuming a tablet use."""
        profile = self.active_profile()
        return price_profile(profile, self.catalog, self.extra_price) if profile else None

    def entry_cost(self) -> RunCost | None:
        """Cost frozen on entering a new map. Consumes one use of each tablet in the active profile.

        After the last use, the next map begins a new tablet (use 1). Reentering the same
        map does not call this (RunTracker only prices new maps)."""
        profile = self.active_profile()
        if not profile:
            return None
        uses = self._tablet_uses()
        spent = {}
        for component in profile["components"]:
            if component.get("kind") == "tablet" and not component.get("invalid"):  # Invalid: no quote, no use.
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
        """Profiles with their current costs and, for each tablet, how many uses it has spent."""
        uses = self._tablet_uses()
        out = []
        for profile in self.store.profiles():
            components = [{**c, "uses_spent": uses.get(tablet_key(profile["id"], c), 0)}
                          if c.get("kind") == "tablet" and not c.get("invalid") else c
                          for c in profile["components"]]
            priced = price_profile(profile, self.catalog, self.extra_price)
            # `cost_unpriced`: strategy items with no current quote, excluded from `cost` instead of costing 0.
            out.append({**profile, "components": components, "cost": priced.total, "cost_unpriced": priced.unpriced})
        return out

    def handle(self, command: str, message: dict, tracker: RunTracker) -> MessageText | None:
        """Runs the command and returns the user message (or None). Deleting a strategy requires `confirm: true`
        on the request itself, since a direct call would bypass the UI dialog."""
        if command == "profile_delete" and message.get("confirm") is not True:
            raise InvalidProfile(message_text("engine.cost.delete_confirm"))
        if command == "profile_save":
            data = message.get("profile") or {}
            raw_id = message.get("id")
            creation_id = message.get("profile_creation_id")
            if raw_id is None and creation_id is not None:
                if not isinstance(creation_id, str) or len(creation_id) != 36:
                    raise InvalidProfile(message_text("engine.cost.profile_invalid"))
                profile = self.store.create_profile_once(
                    creation_id, lambda is_new: validate_profile(data, self.catalog if is_new else None))
                if profile is None:
                    raise InvalidProfile(message_text("engine.cost.profile_retry_changed"))
            else:
                profile = validate_profile(data, self.catalog)
                self.store.save_profile(profile, self._existing(raw_id) if raw_id is not None else None)
            return message_text("engine.cost.profile_saved", name=profile['name'])
        if command == "profile_delete":
            self.store.delete_profile(self._existing(message.get("id")))
            return message_text("engine.cost.profile_deleted")
        if command == "profile_activate":
            raw_id = message.get("id")
            if raw_id is None:
                self.store.set_setting("active_profile", None)
                return message_text("engine.cost.profile_disabled")
            profile_id = self._existing(raw_id)
            self.store.set_setting("active_profile", str(profile_id))
            return message_text("engine.cost.profile_active")
        if command == "run_cost":
            return self._run_cost(message, tracker)
        if command in ("tablet_new", "tablet_restore"):
            return self._tablet_count(command, message)
        return None

    def _existing(self, value) -> int:
        """ID of a saved strategy. A nonexistent ID always gets "not found", never "saved" or "removed"."""
        profile_id = _profile_id(value)
        if not any(p["id"] == profile_id for p in self.store.profiles()):
            raise InvalidProfile(message_text("engine.cost.profile_missing"))
        return profile_id

    def _tablet_count(self, command: str, message: dict) -> MessageText:
        """`tablet_new` resets the tablet count (with undo). `tablet_restore` restores its previous value."""
        profile_id = _profile_id(message.get("id"))
        profile = next((p for p in self.store.profiles() if p["id"] == profile_id), None)
        tablets = {tablet_key(profile_id, c): c for c in (profile or {}).get("components", [])
                   if c.get("kind") == "tablet" and not c.get("invalid")}
        key = str(message.get("key", ""))
        if key not in tablets:
            raise InvalidProfile(message_text("engine.cost.tablet_missing"))
        uses = self._tablet_uses()
        label, undo = tablets[key]["label"], None
        if command == "tablet_new":
            undo = {"cmd": "tablet_restore", "id": profile_id, "key": key, "spent": uses.get(key, 0)}
            uses[key] = 0
            text = message_text("engine.cost.tablet_reset", label=label)
        else:
            spent = message.get("spent")
            if not is_int(spent) or not 0 <= spent <= int(tablets[key]["uses"]):
                raise InvalidProfile(message_text("engine.cost.count_invalid"))
            uses[key] = spent
            text = message_text("engine.cost.tablet_restored", label=label)
        self.store.set_setting("tablet_uses", json.dumps(uses))
        self.undo = undo or self.undo
        return text

    def _run_cost(self, message: dict, tracker: RunTracker) -> MessageText:
        started_at, seed = str(message.get("started_at", "")), message.get("seed")
        source = message.get("source")
        if not is_int(seed):
            raise InvalidProfile(message_text("engine.cost.run_missing"))
        run = next((r for r in tracker.runs if r.started_at.isoformat() == started_at and r.seed == seed), None)
        record = None
        if run is None:
            record = self.store.run_record(started_at, seed)
            if record is None:
                raise InvalidProfile(message_text("engine.cost.run_missing"))
        if source == "profile":
            profile_id = _profile_id(message.get("profile_id"))
            profile = next((p for p in self.store.profiles() if p["id"] == profile_id), None)
            if profile is None:
                raise InvalidProfile(message_text("engine.cost.profile_missing"))
            cost = price_profile(profile, self.catalog, self.extra_price)
        elif source == SUGGESTION:
            consumed = run.consumed if run else inventory_from_json(record["consumed"])
            cost = suggested_cost(consumed, self.catalog)
        elif source == "none":
            cost = RunCost("custom", [])
        else:
            raise InvalidProfile(message_text("engine.cost.source_unknown"))
        if run is not None:
            before, run.cost = run.cost, cost
            try:
                self.store.save(run)
            except BaseException:  # The save failed. The UI says nothing changed, and the next save will not include the change.
                run.cost = before
                raise
            tracker.version += 1
        else:
            self.store.set_run_cost(started_at, seed, cost)
        return message_text("engine.cost.run_updated")
