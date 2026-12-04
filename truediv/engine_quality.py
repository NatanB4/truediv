"""Profit confidence part of `Engine`: recorded readings, unrecognized cells, labels,
manually selected baselines, and confidence badges for each map and the session."""

from datetime import datetime, timedelta
from pathlib import Path
import sqlite3

from truediv.messages import message_text, say
from truediv import base_choice, label_bridge
from truediv.command_input import is_int, strict_id
from truediv.confidence import combine, confidence
from truediv.consumption_review import read_evidence
from truediv.cost_desk import SUGGESTION, suggested_cost
from truediv.coverage import RunState, in_seal
from truediv.engine_guard import message_for, validation_message
from truediv.engine_late import LateReadsMixin
from truediv.engine_start import waits
from truediv.money_reader import WAYSTONE
from truediv.quality_store import BaseKind, CellStatus, RunKey, cell_label_stack
from truediv.log_watcher import is_map
from truediv.runs import REENTRY_WINDOW, Run, Stack

QUALITY_COMMANDS = {"run_check", "cell_label", "cell_dismiss", "cell_restore", "run_base_set", "run_base_reset",
                    "label_upload_set"}
CELL_ACTIONS = {"cell_label", "cell_dismiss", "cell_restore"}
LABEL_UPLOAD = "label_upload"  # Consent for uploading labeled crops: "on" or absent.
MAX_LABEL_QUANTITY = 100_000
# A map left open while the engine was closed longer than this no longer has an instance, so
# close it at the last observed instant (the same limit as for reentering a map closed with the app).
OPEN_RUN_KEPT = REENTRY_WINDOW


def _key(run: Run) -> RunKey:
    return run.started_at.isoformat(), run.seed


def cell_reply_fields(command: str, message: dict) -> dict:
    request_id = message.get("cell_request_id")
    if command in CELL_ACTIONS and isinstance(request_id, str) and len(request_id) == 36:
        return {"cell_request_id": request_id}
    return {}


class QualityMixin(LateReadsMixin):
    """Uses `self.quality` (QualityStore), `self.recent_unknowns`, and `self.crops` initialized by `Engine`. Saving
    readings and writes waiting for the database are handled in engine_late.py."""

    def _settle_open_run(self, runs: list[Run], session_id: int, keep: bool = True, *, strict: bool = False) -> None:
        """When a session becomes active (or app startup ends it) and a map is still open, the engine
        closed without ending the map.

        The entry that was in progress or waiting for a return was left unread. Without evidence, it is
        marked unread instead of producing loot or disappearing silently. Mark only what remains unmarked
        (entries − reads with a baseline − already marked), so repeating does not mark again. Close the map
        at the last instant the engine saw it. Time while the engine was closed is excluded from both the map window
        and session time. With `keep` (the session stays active), it remains open if the player
        is now inside it (the entry continues via `RunTracker.resume` and is flagged on return), or if the
        engine was closed for less than `OPEN_RUN_KEPT` and the player is not in another map (reentering
        continues the map)."""
        opening = getattr(self, "opening", False)
        if opening and runs:
            self._resume_clock(runs[-1])
        run = runs[-1] if runs and runs[-1].ended_at is None else None
        if run is None:
            return
        shift = self.tail.times.shift if opening else timedelta(0)  # Clock jump with this map open.
        watcher = self.tail.watcher
        # In a map subarea, the instance (the map) indicates where the player is (log_watcher.is_subarea).
        here = (getattr(watcher, "instance", None) or watcher.area) if watcher.loaded else None
        if keep and here == (run.area, run.seed):
            return
        was, checked = (run.missing_segments, run.ended_at), False
        try:
            entries = self.quality.entries(_key(run))
            based = sum(1 for e in entries if e.base_kind is not BaseKind.NONE or e.manual_read_id is not None)
            if run.entries - based - run.missing_segments > 0 and all(e.entry != run.entries for e in entries):
                run.missing_segments += 1
            seen = run.started_at + timedelta(seconds=run.map_seconds + run.hideout_seconds + (run.loading_seconds or 0.0))
            if not shift:  # With a clock jump, the readings carry timestamps from another timeline.
                seen = max(seen, self.quality.last_read_at(session_id, run.started_at) or seen)
            elsewhere = here is not None and is_map(here[0])
            if not keep or elsewhere or datetime.now().astimezone() - shift - seen > OPEN_RUN_KEPT:
                run.ended_at = seen.astimezone(run.started_at.tzinfo)  # Same time zone as the start, as for other maps.
            checked = True
            if (run.missing_segments, run.ended_at) != was:
                self.store.save(run, session_id)
                note = (f"Mapa que ficou aberto na sessão #{session_id}: entradas sem volta lida marcadas agora "
                        f"{run.missing_segments - was[0]}, fim {run.ended_at or 'em aberto'}.")
                self.store.after_commit(lambda: self.log(note, show=False))
        except (sqlite3.Error, OverflowError) as error:
            if strict:
                raise  # On a switch, roll back the entire command and keep the previous session active.
            self._undo()
            if opening and waits(error) is not None:
                raise  # On startup the engine waits for the database and rebuilds. The flag is always the verified one.
            if not checked and run.entries > run.missing_segments:  # Without access to the readings, use the flagged state, never confirmed.
                run.missing_segments += 1
            if not checked and not keep:
                try:
                    run.ended_at = run.started_at + timedelta(
                        seconds=run.map_seconds + run.hideout_seconds + (run.loading_seconds or 0.0))
                except OverflowError:
                    run.ended_at = run.started_at
            self.__dict__.setdefault("_unsaved", {})[(run.started_at, run.seed)] = (run, session_id)  # Save later.
            self.log(f"Mapa aberto marcado sem conferir o banco: {type(error).__name__}. Grava quando ele liberar.", show=False)
            trouble = getattr(self, "db_trouble", None)
            if trouble is not None:
                trouble(error)

    # Confidence.
    def _confidence(self, payload: dict, manual: set[RunKey] | None = None, counts: dict | None = None) -> dict:
        """`manual` and `counts` (cells by state) come from the database when not supplied (the offline-from-database UI provides them)."""
        key = (payload["started_at"], payload["seed"])
        counts = self.quality.counts().get(key, {}) if counts is None else counts
        manual = self.quality.manual_bases() if manual is None else manual
        # A partial map (unread entry, or left open and no longer current) is never firm.
        unread = payload["incomplete"] or payload.get("state") == RunState.PARTIAL
        return confidence(payload["loot"], missing=payload.get("missing_segments", int(unread)),
                          tooltip_partial=payload.get("tooltip_partial_segments", 0), damaged=bool(payload.get("damaged")),
                          stale=len(payload["stale_entries"]), pending=counts.get(CellStatus.PENDING, 0),
                          dismissed=counts.get(CellStatus.DISMISSED, 0), manual_base=key in manual,
                          league_unconfirmed=self._league_open(payload),
                          cost_unpriced=payload.get("cost_unpriced") or 0,
                          consumption_pending=bool(payload.get("consumption_pending")))

    def _league_open(self, payload: dict) -> bool:
        """A map played in an unconfirmed league, or without a selected league, is never firm."""
        if payload.get("league"):
            return not payload.get("league_confirmed")
        desk = getattr(self, "league", None)
        return desk is not None and desk.unchosen(None, payload["started_at"], payload["loot_recorded"])

    def _with_quality(self, payload: dict) -> dict:
        counts = self.quality.counts().get((payload["started_at"], payload["seed"]), {})
        extra = {"unidentified": self._unidentified(payload)} if getattr(self, "picks", None) is not None else {}
        return {**payload, "confidence": self._confidence(payload), "unknown_pending": counts.get(CellStatus.PENDING, 0),
                **extra}

    def _confidence_version(self) -> tuple:
        return self.quality.version, self.prices.version, self.community.mode, self.payloads.revision

    def _confidence_signature(self, run: Run, version: tuple) -> tuple:
        return (_key(run), id(run.loot), tuple(run.excluded), run.missing_segments, run is self.tracker.current,
                run.tooltip_partial_segments,
                tuple(run.stale_baseline_entries), run.league_confirmed, id(run.cost), run.consumption_pending, version)

    def _runs_confidence(self, runs: list[Run]) -> dict | None:
        """Session confidence (tracker maps). Recompute a map only when something about it changes. A map waiting for its
        return is excluded only from the firm count (`coverage.in_seal`)."""
        current = self.tracker.current
        waiting = current if self.tracker.waiting else None
        cache = self.__dict__.setdefault("_confidence_cache", {})
        version = self._confidence_version()
        manual, parts = None, []
        for run in runs:
            signature = self._confidence_signature(run, version)
            found = cache.get(run.number)
            if found is None or found[0] != signature:
                manual = self.quality.manual_bases() if manual is None else manual
                found = (signature, self._confidence(self.payloads.run(run, 0.0, run is current), manual))
                cache[run.number] = found
            if in_seal(RunState.WAITING if run is waiting else RunState.CONFIRMED, found[1]["level"]):
                parts.append(found[1])
        for number in [n for n in cache if n > len(runs)]:
            del cache[number]
        # Session maps that never reached the tracker, and session cells whose maps cannot be read.
        lost, cells = self.tracker.unreadable, self.quality.lost_cells(self.session_id)
        return combine(parts, lost, cells) if parts or lost or cells else None

    # Commands.
    def _quality_command(self, command: str, message: dict) -> None:
        reply = cell_reply_fields(command, message)
        try:
            notice = getattr(self, f"_q_{command}")(message)
        except ValueError as error:  # Invalid input. The error message is expected and goes to the player.
            self._undo()
            text = validation_message(error, message_text("engine.quality.invalid_data"), self.log)
            self.emit({"type": "error", **text.fields, **reply})
            return
        except (sqlite3.Error, OSError) as error:
            self._undo()  # Unconfirmed changes do not go into the next save (crop upload, for example).
            trouble = getattr(self, "db_trouble", None)
            if trouble is not None and isinstance(error, sqlite3.Error):
                trouble(error)
            self.log(f"Conferência falhou: {type(error).__name__}.", show=False)
            text = message_for(error, message_text("engine.quality.save_failed"), command=True)
            self.emit({"type": "error", **text.fields, **reply})
            return
        if notice:
            self.emit({**notice, **reply})
        if command != "run_check":
            self.stats.invalidate()
            self.tracker.version += 1
            self.publish(force=True)

    @staticmethod
    def _run_key(message: dict) -> RunKey:
        started_at, seed = message.get("started_at"), message.get("seed")
        if not isinstance(started_at, str) or not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError(message_text("engine.run.invalid"))
        return started_at, seed

    def _cell(self, message: dict) -> dict:
        cell_id = message.get("id")
        cell = self.quality.cell(cell_id) if isinstance(cell_id, int) and not isinstance(cell_id, bool) else None
        if cell is None:
            raise ValueError(message_text("engine.quality.cell_missing"))
        return cell

    def _change_run(self, key: RunKey, change, evidence, *, consumption_cell: dict | None = None) -> None:
        """Applies `change(loot, missing, stale) -> (loot, missing, stale)` to the run in the tracker or database.

        `evidence(write_run)` saves the correction evidence and calls `write_run` in the same transaction
        (`QualityStore._correct`). The run and evidence are saved together or neither is saved."""
        run = next((r for r in self.tracker.runs if _key(r) == key), None)
        def write():
            consumption = None
            cost = None
            if consumption_cell is not None:
                saved, old, new, pending = self.quality.consumption_change(key, consumption_cell)
                consumed = base_choice.swap_entry_loot(run.consumed if run is not None else saved, old, new)
                consumption = consumed, pending
                previous_cost = run.cost if run is not None else self.quality.run_cost(key)
                if previous_cost is not None and previous_cost.source == SUGGESTION:
                    cost = suggested_cost(consumed, self.catalog)
            if run is None:
                state = self.quality.run_state(key)
                if state is None:
                    return False
                changed = change(*state) if consumption is None else state
                return self.quality.update_run(key, *changed, consumption=consumption, cost=cost)
            if consumption is None:
                run.loot, run.missing_segments, run.stale_baseline_entries = change(
                    run.loot, run.missing_segments, list(run.stale_baseline_entries))
            else:
                run.consumed, pending = consumption
                run.consumption_pending = pending or bool(run.consumption_reviews)
                if cost is not None:
                    run.cost = cost
            self._save_reviewable_run(run, self.session_id)
            return True

        before = ((run.loot, run.missing_segments, run.stale_baseline_entries, run.consumed, run.consumption_pending, run.cost)
                  if run is not None else None)
        try:
            evidence(write)
        except BaseException:  # Nothing was saved, so restore the run in memory as well.
            if before is not None:
                (run.loot, run.missing_segments, run.stale_baseline_entries, run.consumed, run.consumption_pending,
                 run.cost) = before
            raise

    def _review_base_quantities(self, read_id: int) -> dict[str, int]:
        """Integer baseline quantities that can guide the delta label."""
        try:
            read = self.quality.read_inventory(read_id)
            if read is None:
                return {}
            pending = self.quality.pending_quantities(read_id)
        except sqlite3.DataError:
            return {}  # Unreadable baseline. The hint is optional, and review remains available.
        return {item_id: stack.quantity for item_id, stack in read[1].items()
                if item_id not in pending and is_int(stack.quantity) and stack.quantity >= 0}

    def _q_run_check(self, message: dict) -> dict:
        key = self._run_key(message)
        run_entries = self.quality.entries(key)
        base_ids = {entry.entry: entry.manual_read_id if entry.manual_read_id is not None else entry.base_read_id
                    for entry in run_entries}
        base_quantities: dict[int, dict[str, int]] = {}
        cells = []
        run_cells = self.quality.cells(key)
        reviews = {cell["id"]: read_evidence(cell["consumption_review"]) for cell in run_cells
                   if cell["consumption_review"] is not None}
        labeled: dict[tuple, int] = {}
        for cell in run_cells:
            evidence = reviews.get(cell["id"])
            if evidence and evidence[2] is not None and cell["status"] == CellStatus.LABELED:
                side_key = (cell["entry"], cell["suggested_id"], evidence[0])
                labeled[side_key] = labeled.get(side_key, 0) + cell["label_quantity"]
        for cell in run_cells:
            row = {"id": cell["id"], "entry": cell["entry"], "quantity": cell["quantity"] or None, "status": cell["status"],
                   "image": Path(cell["image"]).resolve().as_uri() if cell["image"] and Path(cell["image"]).is_file() else None}
            if cell["waystone"]:
                row["waystone"] = True
                if cell["status"] == CellStatus.PENDING:
                    row["unit"] = None
            if cell["id"] in reviews:
                side, peer, read = reviews[cell["id"]]
                row["consumption_side"] = side
                if read is None:
                    row["consumption_legacy"] = True
                else:
                    row["consumption_read_quantity"] = read.quantity
                    row["consumption_labeled_quantity"] = labeled.get((cell["entry"], cell["suggested_id"], side), 0)
                if peer is not None:
                    row["consumption_peer_quantity"] = peer.quantity
            if cell["suggested_id"] and cell["status"] == CellStatus.PENDING:
                row.update(item_id=cell["suggested_id"], name=cell["suggested_name"], unit=None)
                read_id = base_ids.get(cell["entry"])
                if read_id is not None and cell["consumption_review"] is None:
                    if read_id not in base_quantities:
                        base_quantities[read_id] = self._review_base_quantities(read_id)
                    quantity = base_quantities[read_id].get(cell["suggested_id"])
                    if quantity is not None:
                        row["before_quantity"] = quantity
            if cell["status"] == CellStatus.LABELED:
                item = self.payloads.items({cell["item_id"]: cell_label_stack(cell)})[0]
                row["label"] = {k: item[k] for k in ("id", "name", "icon", "quantity", "total")}
                if cell["waystone"]:
                    row["label"]["unit"] = item["unit"]
            cells.append(row)
        entries = []
        for entry in run_entries:
            used = base_ids[entry.entry]
            entries.append({
                "entry": entry.entry, "kind": entry.base_kind.value, "manual": entry.manual_read_id is not None,
                "base_read_id": used, "loot_divine": sum(s.quantity * s.value_divine_unit for s in entry.current_loot.values()),
                "candidates": [{"read_id": c["read_id"], "at": c["at"], "source": c["source"],
                                "value_divine": c["value_divine"],
                                "top": [{k: i[k] for k in ("name", "icon", "quantity")}
                                        for i in self.payloads.items(c["inventory"])[:3]]}
                               for c in self.quality.candidates(entry, key)],
            })
        return {"type": "run_check", "started_at": key[0], "seed": key[1], "cells": cells, "entries": entries,
                "label_upload": self.store.setting(LABEL_UPLOAD) == "on", "max_label_quantity": MAX_LABEL_QUANTITY}

    def _q_cell_label(self, message: dict) -> dict:
        item_id, quantity = message.get("item_id"), message.get("quantity")
        if not is_int(quantity) or not 1 <= quantity <= MAX_LABEL_QUANTITY:
            raise ValueError(message_text("engine.quality.quantity_invalid", maximum=MAX_LABEL_QUANTITY))
        cell = self._cell(message)
        found = self._label_target(item_id) if isinstance(item_id, str) and item_id.strip() else None
        if found is None:
            raise ValueError(message_text("engine.quality.choose_item"))
        item_id, name, unit, stackable = found
        if cell["waystone"] and (stackable or not WAYSTONE.fullmatch(name)):
            raise ValueError(message_text("engine.quality.choose_waystone_level"))
        if not stackable and quantity != 1:  # Unique, tablet, and waystone: the crop's stack count does not multiply the value.
            raise ValueError(message_text("engine.quality.item_not_stackable", name=name))
        if cell["status"] != CellStatus.PENDING:
            raise ValueError(message_text("engine.quality.cell_already_checked"))
        consumption = cell["consumption_review"] is not None
        if consumption and item_id != cell["suggested_id"]:
            raise ValueError(message_text("engine.quality.confirm_consumed_item"))
        self._check_consumption_evidence(cell)
        stack = self.community.pricing.reprice({item_id: Stack(quantity, unit)})[item_id]
        unpriced = bool(cell["waystone"] and stack.unpriced)
        label_unit = None if unpriced else stack.value_divine_unit
        key, at = (cell["started_at"], cell["seed"]), datetime.now().astimezone()
        self._change_run(
            key, lambda loot, missing, stale: (base_choice.swap_entry_loot(loot, {}, {item_id: stack}), missing, stale),
            lambda write: self.quality.label_cell(cell["id"], at, item_id, quantity, label_unit, write,
                                                  stack=stack if cell["waystone"] or consumption else None),
            consumption_cell=cell if consumption else None)
        if not cell["suggested_id"]:  # The loot label is a delta, not the quantity shown in the crop.
            self._offer_upload(cell, item_id, quantity)
        text = message_text("engine.quality.cell_added", name=name, quantity=quantity)
        if unpriced:
            text = message_text("engine.quality.cell_unpriced", name=name)
        if consumption:
            text = message_text("engine.quality.consumption_confirmed", name=name)
        return {"type": "notice", **text.fields,
                "undo": {"cmd": "cell_restore", "id": cell["id"]}}

    def _label_target(self, item_id: str) -> tuple[str, str, float, bool] | None:
        """(key, name, value, stackable?) for a label, from the currency catalog or, outside it, from what the
        integrated reader recognizes (uniques and extra valuables, `UniqueReader.label_item`). None if neither recognizes it."""
        item = self.catalog.get(item_id)
        if item is not None:
            return (item.id, item.name, item.value_divine, True) if item.id.strip() and item.name.strip() else None
        reader = getattr(self, "unique_reader", None)
        found = reader.label_item(item_id) if reader is not None else None
        return (item_id, *found) if found is not None and found[0].strip() else None

    def _q_cell_dismiss(self, message: dict) -> dict:
        cell = self._cell(message)
        if cell["status"] != CellStatus.PENDING:
            raise ValueError(message_text("engine.quality.cell_already_checked"))
        if cell["consumption_review"] is not None:
            raise ValueError(message_text("engine.quality.confirm_consumption"))
        if message.get("confirm") is not True:
            raise ValueError(message_text("engine.quality.confirm_dismiss"))
        self.quality.dismiss_cell(cell["id"], datetime.now().astimezone())
        return {"type": "notice", **say("engine.quality.cell_dismissed"),
                "undo": {"cmd": "cell_restore", "id": cell["id"]}}

    def _q_cell_restore(self, message: dict) -> dict:
        cell, at = self._cell(message), datetime.now().astimezone()
        self._check_consumption_evidence(cell)
        if cell["status"] == CellStatus.PENDING:
            raise ValueError(message_text("engine.quality.cell_already_pending"))
        key = cell["started_at"], cell["seed"]
        if cell["status"] == CellStatus.LABELED:
            consumption = cell["consumption_review"] is not None
            stack = {cell["item_id"]: cell_label_stack(cell)}
            self._change_run(
                key,
                lambda loot, missing, stale: (base_choice.swap_entry_loot(loot, stack, {}), missing, stale),
                lambda write: self.quality.restore_cell(cell["id"], cell["status"], at, write, run=key,
                                                       consumption=consumption),
                consumption_cell=cell if consumption else None)
        else:
            self.quality.restore_cell(cell["id"], cell["status"], at, run=key)
        return {"type": "notice", **say("engine.quality.cell_restored")}

    @staticmethod
    def _check_consumption_evidence(cell: dict) -> None:
        if cell["consumption_review"] is not None and read_evidence(cell["consumption_review"])[2] is None:
            raise ValueError(message_text("engine.quality.subtotal_missing"))

    def _entry(self, message: dict):
        key = self._run_key(message)
        number = strict_id(message.get("entry"))  # M3: `true` is not entry 1.
        entry = next((e for e in self.quality.entries(key) if e.entry == number), None) if number else None
        if entry is None:
            raise ValueError(message_text("engine.quality.entry_read_missing"))
        return key, entry

    def _set_entry_base(self, key: RunKey, entry, read_id: int | None) -> None:
        """Entry baseline: choose a reading (`read_id`) or return to the automatic baseline (None)."""
        review = {}
        if read_id is None:
            new = entry.automatic_loot
        else:
            found = self.quality.read_inventory(read_id)
            if found is None:
                raise ValueError(message_text("engine.quality.read_missing"))
            pending = self.quality.pending_quantities(read_id) | self.quality.pending_quantities(entry.read_id)
            review = {item_id: name for item_id, name in pending.items() if item_id not in entry.reviewed_quantities}
            new = base_choice.entry_loot(entry, found[1], review)
        was, now = entry.manual_read_id is not None, read_id is not None

        def change(loot, missing, stale):
            if getattr(self, "picks", None) is not None:  # Previously chosen unique names apply to both baselines.
                old, fresh = (self._through_names(key, entry.entry, part) for part in (entry.current_loot, new))
            else:
                old, fresh = entry.current_loot, new
            loot = base_choice.swap_entry_loot(loot, old, fresh)
            if was != now:
                missing, stale = base_choice.marks_after(entry, missing, stale, now)
            return loot, missing, stale

        self._change_run(key, change, lambda write: self.quality.set_manual_base(
            entry.read_id, read_id, new if now else None, entry.manual_read_id, write,
            run=key, entry=entry.entry, review=review))

    def _q_run_base_set(self, message: dict) -> dict:
        key, entry = self._entry(message)
        read_id = strict_id(message.get("read_id"))  # M3 and B1: `true` is not reading 1, and a list does not cause an error.
        allowed = {c["read_id"] for c in self.quality.candidates(entry, key)}
        if read_id is None or read_id not in allowed:
            raise ValueError(message_text("engine.quality.choose_previous_read"))
        self._set_entry_base(key, entry, read_id)
        return {"type": "notice", **say("engine.quality.base_set"),
                "undo": {"cmd": "run_base_reset", "started_at": key[0], "seed": key[1], "entry": entry.entry}}

    def _q_run_base_reset(self, message: dict) -> dict:
        key, entry = self._entry(message)
        if entry.manual_read_id is None:
            raise ValueError(message_text("engine.quality.base_already_automatic"))
        self._set_entry_base(key, entry, None)
        text = (message_text("engine.quality.base_cleared") if entry.base_kind is BaseKind.NONE
                else message_text("engine.quality.base_reset"))
        return {"type": "notice", **text.fields}

    def _q_label_upload_set(self, message: dict) -> dict:
        on = message.get("on")
        if not isinstance(on, bool):
            raise ValueError(message_text("engine.quality.upload_invalid"))
        self.store.set_setting(LABEL_UPLOAD, "on" if on else None)
        self.label_upload_on = on  # Read by the client thread without touching SQLite outside the main thread.
        self.store.set_setting(f"{LABEL_UPLOAD}_at", datetime.now().astimezone().isoformat() if on else None)
        text = say("engine.quality.upload_enabled") if on else say("engine.quality.upload_disabled")
        return {"type": "notice", **text}

    def _offer_upload(self, cell: dict, item_id: str, quantity: int) -> None:
        """With consent, enqueue the labeled crop for upload to the server without waiting."""
        uploader = getattr(self, "label_uploader", None)
        if uploader is None or not self.label_upload_on:
            return
        sample = label_bridge.sample(Path(cell["image"]), item_id, quantity, self.catalog.snapshot().fetched_at,
                                     cell.get("grid_height") or 0)
        if sample is not None:
            uploader.submit(sample)
