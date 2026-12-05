"""Part of `Engine` for local data: problem reports (W4) and retention/deletion (L12)."""

from datetime import UTC, datetime
from pathlib import Path

from truediv.messages import message_text, say
from truediv import retention, support_bundle
from truediv.app_version import APP_VERSION
from truediv.capture_health import health
from truediv.db_trouble import disk_full
from truediv.quality_store import CellStatus

DATA_COMMANDS = {"support_preview", "support_bundle", "data_usage", "data_retention_set", "captures_clear",
                 "session_forget_preview", "capture_protect_set"}
MODELS = Path("data/models")
# Installed app: Electron writes engine stderr to logs/engine.log in the data folder, where the engine runs (F9).
ENGINE_LOG = Path("logs/engine.log")
DISK_FULL_REPORT = message_text("engine.support.disk_full")
SEED_STATE = Path("data/.seed-state.json")  # Seed stamp (tools/packaging/seed_sync.py).


class DataMixin:
    """Uses `store`, `quality`, `tracker`, `catalog`, `out` (captures), `crops`, `log_path`, `capture_log_path`,
    `capture_status`, `emit`, and `log` from `Engine`."""

    def _retention_days(self) -> int:
        return retention.retention_days(self.store.setting(retention.RETENTION_SETTING))

    def _capture_protected(self) -> bool:
        return retention.is_protected(self.store.setting(retention.PROTECT_SETTING))

    def _prune_captures(self) -> None:
        removed = retention.prune_captures(self.out, self._retention_days(), datetime.now(UTC), protect=self._capture_protected())
        if removed:
            self.log(f"Capturas antigas apagadas pela retenção: {removed} arquivos.", show=False)

    _preview_retry_at = 0.0
    reading_previews_pending = 0

    def _retry_preview_deletions(self) -> None:
        records = getattr(self, "reading_records", None)
        if records is None or self.mono() < self._preview_retry_at:
            return
        self._preview_retry_at = self.mono() + 30
        self.reading_previews_pending = retention.retry_preview_deletions(self.store.db, records)

    def _forget_session(self, session_id: int, mark: object = retention.UNCHECKED) -> dict | None:
        """Deletes the session (one database transaction), then crops and captures for its maps
        (captures are kept if blind-test protection is on). None: the deletion set no longer matches `mark`."""
        active = self.session_id == session_id
        result = retention.forget_session(self.store.db, session_id, self.crops, self.out, protect=self._capture_protected(),
                                          mark=mark, unsaved=self._unsaved_maps(session_id),
                                          list_sessions=self.sessions.list if active else None,
                                          reading_records=getattr(self, "reading_records", None))
        if result is None:
            return None
        if "previews_pending" in result:
            self.reading_previews_pending = result["previews_pending"]
        forget = getattr(self, "_forget_waiting", None)  # Writes that were waiting for the database in that session will not be retried.
        if forget is not None:
            forget(session_id)
        if active:
            self.session_id = None
            self.tracker = self._fresh_tracker()
            self.tracker.unreadable = 0
            self.session_prompt = self.session_resumed = None
        failed = f", {result['failed']} itens não puderam ser apagados" if result["failed"] else ""
        self.log(f"Sessão excluída: {result['captures']} capturas, {result['crops']} recortes e "
                 f"{result.get('previews', 0)} prévias apagados{failed}.", show=False)
        self.quality._changed()  # Its maps' readings and cells were removed, so `manual_bases` and `counts` rebuild.
        return result

    def _unsaved_maps(self, session_id: int) -> set:
        """Session maps that may not be in the database yet: the two the engine rewrites and those that failed to save."""
        runs = [(run, self.session_id) for run in self.tracker.runs[-2:]] + list((self.__dict__.get("_unsaved") or {}).values())
        return {(run.started_at.isoformat(), run.seed) for run, owner in runs if owner == session_id}

    def _forget_preview(self, session_id: int) -> dict:
        found = retention.session_targets(self.store.db, session_id, self.crops, self.out, protect=self._capture_protected(),
                                          unsaved=self._unsaved_maps(session_id),
                                          reading_records=getattr(self, "reading_records", None))
        return {**found.counts, "mark": found.mark}

    def _data_usage(self) -> dict:
        try:
            previews = self._preview_inventory()
            count, size = len(previews), sum(previews.values())
        except OSError:
            count = size = None
        return {"type": "data_usage", "retention_days": self._retention_days(), "protected": self._capture_protected(),
                "choices": list(retention.RETENTION_CHOICES), "previews": count, "preview_bytes": size,
                **retention.usage(self.out, self.crops)}

    def _preview_inventory(self) -> dict[str, int]:
        records = getattr(self, "reading_records", None)
        return records.preview_inventory() if records is not None else {}

    def _agreed(self, message: dict, action: str, days: int | None, files: list, *, always: bool = False, previews=()) -> bool:
        """Whether the request is valid. With no files to delete, no confirmation is required (`always` requires it anyway). With files,
        requires `confirm: true` and a marker for the current deletion set. Otherwise, returns a preview and changes nothing."""
        protected = self._capture_protected()
        mark = retention.captures_mark(files, action, days, protected, previews)
        if not files and not previews and not always and message.get("confirm", True) is True:
            return True
        if message.get("confirm") is True and message.get("mark") == mark:
            return True
        self.emit({"type": "capture_preview", "action": action, "days": days, "protected": protected, "mark": mark,
                   "previews": len(previews),
                   **retention.capture_preview(self.store.db, self.out, days, datetime.now(UTC), files)})
        return False

    def _remove_agreed(self, files: list) -> dict:
        """Deletes the files shown by confirmation and returns usage along with what was actually removed (`removed`: captures)."""
        gone = retention.remove_captures(files)
        if gone:
            self.log(f"Capturas apagadas a pedido: {len(gone)} de {len(files)} arquivos.", show=False)
        return {**self._data_usage(), "removed": retention.capture_count(gone), "removed_files": len(gone)}

    def _clear_captures(self, message: dict) -> None:
        try:
            previews = self._preview_inventory().keys()
        except OSError:
            self.log("Reading previews unavailable while preparing capture deletion.", show=False)
            self.emit({"type": "error", **say("engine.data.previews_unavailable")})
            return
        files = retention.capture_files(self.out)
        if not self._agreed(message, "clear", None, files, previews=previews):
            return
        removed = 0
        if previews:
            removed, self.reading_previews_pending = retention.remove_reading_previews(self.store.db, self.reading_records, set(previews))
        usage = self._remove_agreed(files)
        if usage["removed_files"] or not previews:
            self.emit({"type": "notice", **retention.removed_text(usage["removed_files"]).fields})
        self.emit({**usage, "removed_previews": removed})

    def _data_command(self, command: str, message: dict) -> None:
        if command == "data_usage":
            self.emit(self._data_usage())
        elif command == "data_retention_set":
            days = message.get("days")
            if type(days) is not int or days not in retention.RETENTION_CHOICES:
                self.emit({"type": "error", **say("engine.data.retention_invalid")})
                return
            files = [] if self._capture_protected() else retention.older_than(self.out, days, datetime.now(UTC))
            if not self._agreed(message, "retention", days, files):
                return
            self.store.set_setting(retention.RETENTION_SETTING, str(days))
            self.emit(self._remove_agreed(files))
        elif command == "capture_protect_set":
            on = message.get("on")
            if not isinstance(on, bool):
                return
            # Turning protection off with 7/14/30-day retention deletes older captures immediately. Even with no retention, disabling protection requires confirmation.
            days = self._retention_days()
            files = [] if on else retention.older_than(self.out, days, datetime.now(UTC))
            if not on and not self._agreed(message, "unprotect", days, files, always=True):
                return
            self.store.set_setting(retention.PROTECT_SETTING, "1" if on else "0")
            self.emit(self._remove_agreed(files))
        elif command == "captures_clear":
            self._clear_captures(message)
        elif command == "session_forget_preview":
            session_id = message.get("id")
            if isinstance(session_id, int) and not isinstance(session_id, bool):
                self.emit({"type": "session_forget_preview", "id": session_id, **self._forget_preview(session_id)})
        elif command == "support_preview":
            self.emit({"type": "support_preview", "files": support_bundle.preview(self._support_files())})
        elif command == "support_bundle":
            self._write_support_bundle(message.get("path"))

    def _write_support_bundle(self, path: object) -> None:
        """Only the main process sends this command, with the path chosen in "Save as"."""
        target = Path(path) if isinstance(path, str) else None
        if target is None or not target.is_absolute() or target.suffix.lower() != ".zip":
            self.emit({"type": "support_bundle", "ok": False, **say("engine.support.zip_required")})
            return
        try:
            size = support_bundle.write(target, self._support_files())
        except OSError as error:
            text = DISK_FULL_REPORT if disk_full(error) else message_text("engine.support.save_failed")
            self.emit({"type": "support_bundle", "ok": False, **text.fields})
            return
        self.emit({"type": "support_bundle", "ok": True, "bytes": size,
                   **say("engine.support.saved", filename=target.name, kb=max(1, size // 1024))})

    def _support_files(self) -> dict[str, bytes]:
        crops = []
        for run in self.tracker.runs:
            for cell in self.quality.cells((run.started_at.isoformat(), run.seed)):
                if cell["status"] == CellStatus.PENDING:
                    crops.append(Path(cell["image"]))
        return support_bundle.build(self._support_info(), self.log_path, self.capture_log_path, crops, datetime.now(UTC),
                                    engine_log=ENGINE_LOG)

    def _support_info(self) -> dict:
        snapshot = self.catalog.snapshot()
        runs = self.tracker.runs
        last = runs[-1] if runs else None
        last_info = None
        if last is not None:
            payload = self._run(last, datetime.now().astimezone())
            confidence = payload.get("confidence") or {}
            last_info = {"area": last.area, "entries": last.entries, "deaths": last.deaths,
                         "missing_segments": last.missing_segments, "map_seconds": round(payload["seconds"]),
                         "loot_divine": round(payload["loot_divine"], 4), "confidence": confidence.get("level"),
                         "reasons": [r["code"] for r in confidence.get("reasons", [])]}
        return {
            **support_bundle.system_info(APP_VERSION),
            "catalog": {"league": snapshot.league, "fetched_at": snapshot.fetched_at, "source": snapshot.source},
            "models": support_bundle.models_info(MODELS, getattr(self, "unique_reader", None) is not None),
            "seed": support_bundle.seed_info(SEED_STATE),
            "settings": support_bundle.settings_info(self.store.setting),
            "session": {"maps": len(runs), "map_seconds": round(sum(r.map_seconds for r in runs)),
                        "deaths": sum(r.deaths for r in runs)},
            "last_map": last_info,
            # Fraction of returns read and failure reasons (W1), numbers and codes only.
            "capture_health": health(self.capture_log_path, None, None, datetime.now(UTC)),
            "capture": self.capture_status,
        }
