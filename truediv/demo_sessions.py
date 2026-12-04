"""Simulated in-memory sessions for demo mode (`truediv/demo.py`), without touching any database.

Starts with 4 sessions (the active one, one with a long name, an empty one, and a losing one)
and the startup prompt pending. Session commands take effect here:
create, rename, continue, delete, and the startup choice.
"""

from datetime import datetime, timedelta
import os

from truediv.messages import say
from truediv.sessions import DATE_NAME, session_identity
from truediv.stats import group_stats

DEMO_MARK = "demo"  # Session deletion confirmation marker. Here nothing arrives between preview and request.

OPEN_MODES = ("ask", "continue", "new")
EMPTY_PERIOD = group_stats([], [], False)  # Same payload the engine sends when there are no maps.


class DemoSessions:
    def __init__(self, now: datetime) -> None:
        def at(hours: float) -> str:
            return (now - timedelta(hours=hours)).isoformat()

        # `runs`: which slice of demo maps belongs to this session (None = all, [] = none).
        self.sessions = [
            {"id": 1, "name": "", "name_kind": DATE_NAME, "started_at": at(7), "ended_at": None,
             "runs": slice(None)},
            {"id": 2, "name": "Runes of Aldur · T15 Waystones · Breach Tablets", "started_at": at(30),
             "ended_at": at(26), "runs": slice(0, 3)},
            {"id": 3, "name": "T15 Waystones", "started_at": at(50), "ended_at": at(49.5), "runs": slice(0, 0)},
            {"id": 4, "name": "Pit T15", "started_at": at(80), "ended_at": at(78), "runs": slice(3, 5),
             "loss": True},
        ]
        self.active = 1
        self.open_mode = "ask"
        self.open_recent = 30
        self.prompt: dict | None = None
        self.resumed: dict | None = None  # "Continuing the session…" (previous session with a recent map).
        self._next = 5

    def _get(self, session_id: object) -> dict | None:
        return next((s for s in self.sessions if s["id"] == session_id), None)

    def runs(self, session: object, everything: list[dict]) -> list[dict]:
        if session == "all":
            return everything
        found = self._get(session if session is not None else self.active)
        return everything[found["runs"]] if found else []

    def listing(self, everything: list[dict]) -> list[dict]:
        rows = []
        for session in self.sessions:
            runs = everything[session["runs"]]
            profit = sum(run["profit_divine"] for run in runs)
            leagues: dict[str | None, int] = {}  # Leagues for the session's maps, as in `SessionStore.leagues`.
            for run in runs:
                leagues[run.get("league")] = leagues.get(run.get("league"), 0) + 1
            rows.append({**session_identity(session), "ended_at": session["ended_at"]}
                        | {"maps": len(runs), "unreadable": 0, "profit_divine": -abs(profit) - 1.2 if session.get("loss") else profit,
                           "leagues": [{"league": league, "maps": maps} for league, maps in leagues.items()]})
        return rows

    def open_prompt(self, everything: list[dict]) -> None:
        """Startup prompt, as sent by the real engine when the previous session has maps."""
        current = next(row for row in self.listing(everything) if row["id"] == self.active)
        if os.environ.get("TRUEDIV_DEMO_RESUMED") == "1":  # Simulate continuing without prompting (recent map).
            self.resumed = {**session_identity(current), "last_at": datetime.now().astimezone().isoformat()}
            return
        self.prompt = {**session_identity(current), **{key: current[key] for key in ("maps", "profit_divine", "unreadable")}}

    def info(self) -> dict:
        return {**session_identity(self._get(self.active)), "open_mode": self.open_mode,
                "open_recent": self.open_recent}

    def stats(self, session: object, periods: dict) -> dict:
        found = self._get(session)
        if found is not None and found["runs"] == slice(0, 0):
            return {key: EMPTY_PERIOD for key in periods}
        return periods

    def _new(self, name: str | None = None) -> None:
        now = datetime.now().astimezone()
        current = self._get(self.active)
        if current is not None:
            current["ended_at"] = now.isoformat()
        self.sessions.insert(0, {"id": self._next, "name": name or "", "name_kind": None if name else DATE_NAME, "started_at": now.isoformat(),
                                 "ended_at": None, "runs": slice(0, 0)})
        self.active, self._next = self._next, self._next + 1

    def handle(self, command: str, message: dict) -> dict | None:
        reply = self._apply(command, message)
        if reply is not None and reply["type"] == "notice":
            self.resumed = None  # As in the engine, only applying the command ends the "continuing" notice.
        return reply

    def _apply(self, command: str, message: dict) -> dict | None:
        """Notice or error for the UI, as in the real engine."""
        session = self._get(message.get("id"))
        name = message.get("name").strip() if isinstance(message.get("name"), str) else ""
        if command == "session_open_recent":
            if message.get("value") not in (0, 15, 30, 60):
                return {"type": "error", **say("engine.session.open_mode_invalid")}
            self.open_recent = message["value"]
            return {"type": "notice", **say("engine.session.open_preference_saved")}
        if command == "session_new":
            self._new(name or None)
            self.prompt = None
            return {"type": "notice", **say("engine.session.started")}
        if command == "session_open_choice" and message.get("choice") in ("continue", "new"):
            if self.prompt is None:  # Already answered. As in the engine, do not create another session.
                return None
            if message.get("remember") is True:
                self.open_mode = message["choice"]
            self.prompt = None
            if message["choice"] == "new":
                self._new()
            return {"type": "notice", **say("engine.session.open_choice_applied")}
        if command == "session_open_mode" and message.get("value") in OPEN_MODES:
            self.open_mode = message["value"]
            return {"type": "notice", **say("engine.session.open_preference_saved")}
        if session is None:
            return {"type": "error", **say("engine.session.missing")}
        if command == "session_rename":
            if not name or len(name) > 60:
                return {"type": "error", **say("engine.session.name_invalid", maximum=60)}
            session["name"] = name
            session["name_kind"] = None
            return {"type": "notice", **say("engine.session.renamed")}
        if command == "session_activate":
            self._get(self.active)["ended_at"] = datetime.now().astimezone().isoformat()
            session["ended_at"], self.active, self.prompt = None, session["id"], None
            return {"type": "notice", **say("engine.session.activated")}
        if command == "session_delete":
            if message.get("confirm") is not True or message.get("mark") != DEMO_MARK:
                return {"type": "error", **say("engine.session.delete_confirm")}
            self.sessions.remove(session)
            if session["id"] == self.active:  # The active session disappeared. Start a new, empty one.
                self._new()
            return {"type": "notice", **say("engine.session.deleted")}
        return {"type": "error", **say("engine.session.command_unknown")}
