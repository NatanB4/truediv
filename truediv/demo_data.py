"""Settings › Data in demo mode (W4/L12): same engine functions with temporary folders."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from truediv.messages import say
from truediv import retention, support_bundle
from truediv.demo_sessions import DEMO_MARK


class DemoData:
    agreed: list = []  # Files from the accepted request, never from an unanswered preview.

    def __init__(self, crops: Path) -> None:
        self.crops = crops
        self.captures = crops.parent / "live"  # Everything is in this execution's folder (demo_folder.py).
        self.captures.mkdir(exist_ok=True)
        self.days = 0
        self.protected = True  # Capture protection is on by default, as in the engine.
        now = datetime.now(UTC)
        for hours in (1, 3, 30):  # A few return captures to demonstrate usage and retention.
            stem = self.captures / f"{now - timedelta(hours=hours):%Y%m%dT%H%M%S_%fZ}_22"
            stem.with_suffix(".png").write_bytes(b"\x89PNG" + b"0" * 4000)
            stem.with_suffix(".json").write_text("{}", encoding="utf-8")
        self.log = crops.parent / "log" / "truediv.log"
        self.log.parent.mkdir(exist_ok=True)
        self.log.write_text("Modo demo: dados simulados.\n", encoding="utf-8")

    def usage(self) -> dict:
        return {"type": "data_usage", "retention_days": self.days, "protected": self.protected,
                "choices": list(retention.RETENTION_CHOICES), **retention.usage(self.captures, self.crops)}

    def preview(self, message: dict, action: str, days: int | None, *, always: bool = False) -> list[dict]:
        """Same gate as the engine. If there is something to remove and either `confirm: true` or the preview marker is missing, returns what would be removed."""
        now = datetime.now(UTC)
        files = retention.capture_files(self.captures) if days is None else retention.older_than(self.captures, days, now)
        mark = retention.captures_mark(files, action, days, self.protected)
        if not (files or always) or (message.get("confirm") is True and message.get("mark") == mark):
            self.agreed = files
            return []
        return [{"type": "capture_preview", "action": action, "days": days, "protected": self.protected, "mark": mark,
                 **retention.capture_preview(None, self.captures, days, now, files)}]

    def remove_agreed(self) -> dict:
        """As in the engine, deletes the files shown in the confirmation and reports how many were removed in usage."""
        gone, self.agreed = retention.remove_captures(self.agreed), []
        return {**self.usage(), "removed": retention.capture_count(gone), "removed_files": len(gone)}

    def files(self, info: dict) -> dict[str, bytes]:
        crops = sorted(self.crops.glob("*.png")) if self.crops.is_dir() else []
        return support_bundle.build({**support_bundle.system_info("demo"), **info}, self.log, self.log.with_name("capture_log.jsonl"),
                                    crops, datetime.now(UTC))

    def handle(self, command: str, message: dict, info: dict) -> list[dict]:
        if command == "data_usage":
            return [self.usage()]
        if command == "data_retention_set" and message.get("days") in retention.RETENTION_CHOICES:
            pending = [] if self.protected else self.preview(message, "retention", message["days"])
            if pending:
                return pending
            self.days = message["days"]
            return [self.remove_agreed()]
        if command == "capture_protect_set" and isinstance(message.get("on"), bool):
            pending = [] if message["on"] else self.preview(message, "unprotect", self.days, always=True)
            if pending:
                return pending
            self.protected = message["on"]
            return [self.remove_agreed()]
        if command == "captures_clear":
            pending = self.preview(message, "clear", None)
            if pending:
                return pending
            usage = self.remove_agreed()
            return [{"type": "notice", **retention.removed_text(usage["removed_files"]).fields}, usage]
        if command == "session_forget_preview":
            return [{"type": "session_forget_preview", "id": message.get("id"), "runs": 0, "crops": 0,
                     "captures": len(retention.capture_files(self.captures)), "protected": self.protected,
                     "mark": DEMO_MARK}]
        if command == "support_preview":
            return [{"type": "support_preview", "files": support_bundle.preview(self.files(info))}]
        if command == "support_bundle":
            target = Path(message["path"]) if isinstance(message.get("path"), str) else None
            if target is None or target.suffix.lower() != ".zip":
                return [{"type": "support_bundle", "ok": False, **say("engine.support.zip_required")}]
            size = support_bundle.write(target, self.files(info))
            return [{"type": "support_bundle", "ok": True, "bytes": size,
                     **say("engine.support.saved", filename=target.name, kb=max(1, size // 1024))}]
        return []
