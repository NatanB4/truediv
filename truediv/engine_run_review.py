"""Build the selected map's review from its stored readings and cells."""

import sqlite3
from pathlib import Path

from truediv.command_input import is_int
from truediv.confidence import Reason
from truediv.consumption_review import read_evidence
from truediv.engine_late import LateReadsMixin
from truediv.label_format import MAX_QUANTITY
from truediv.quality_store import CellStatus, RunKey, cell_label_stack

LABEL_UPLOAD = "label_upload"  # Consent for uploading labeled crops: "on" or absent.


class RunReviewMixin(LateReadsMixin):
    @staticmethod
    def _warning_items(cells: list[dict]) -> dict:
        """Stored identities with a known item and an outstanding review action."""
        items: dict[Reason, list[dict]] = {}
        for cell in cells:
            item_id, name = cell["suggested_id"], cell["suggested_name"]
            if not item_id or not name or cell["status"] not in (CellStatus.PENDING, CellStatus.DISMISSED):
                continue
            if cell["consumption_review"] is not None:
                if cell["status"] != CellStatus.PENDING:
                    continue
                reason = Reason.CONSUMPTION_PENDING
            else:
                reason = Reason.DISMISSED if cell["status"] == CellStatus.DISMISSED else Reason.UNKNOWN_CELLS
            row = {"id": item_id, "name": name}
            if cell["quantity"]:
                row["quantity"] = cell["quantity"]
            items.setdefault(reason, []).append(row)
        return items

    def _review_base_quantities(self, read_id: int) -> dict[str, int]:
        """Legible baseline quantities shown beside a pending cell count."""
        try:
            read = self.quality.read_inventory(read_id)
            if read is None:
                return {}
            pending = self.quality.pending_quantities(read_id)
        except sqlite3.DataError:
            return {}  # Unreadable baseline. The hint is optional, and review remains available.
        return {item_id: stack.quantity for item_id, stack in read[1].items()
                if item_id not in pending and is_int(stack.quantity) and stack.quantity >= 0}

    def _run_review(self, key: RunKey) -> dict:
        run_entries = self.quality.entries(key)
        base_ids = {entry.entry: entry.active_base for entry in run_entries}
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
            if cell["confidence_only"]:
                row["confidence_only"] = True
            if cell.get("stack_side"):
                row["stack_side"] = cell["stack_side"]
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
                if read_id is not None and cell["consumption_review"] is None and not cell["confidence_only"]:
                    if read_id not in base_quantities:
                        base_quantities[read_id] = self._review_base_quantities(read_id)
                    quantity = base_quantities[read_id].get(cell["suggested_id"])
                    if quantity is not None:
                        row["before_quantity"] = quantity
            elif cell["suggested_name"] and cell["status"] == CellStatus.PENDING:
                row["name"] = cell["suggested_name"]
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
                "warning_items": self._warning_items(run_cells),
                "label_upload": self.store.setting(LABEL_UPLOAD) == "on", "max_label_quantity": MAX_QUANTITY}
