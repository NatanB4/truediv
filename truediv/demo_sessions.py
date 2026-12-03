"""Sessões simuladas em memória para o modo demo (`truediv/demo.py`), sem tocar em banco nenhum.

Começa com 4 sessões (a ativa, uma de nome longo, uma vazia e uma com prejuízo)
e com a pergunta da abertura pendente. Os comandos de sessão têm efeito de
verdade aqui: criar, renomear, continuar, excluir e a escolha da abertura.
"""

from datetime import datetime, timedelta
import os

from truediv.stats import group_stats

DEMO_MARK = "demo"  # marca da confirmação de excluir sessão: aqui nada chega entre a prévia e o pedido

OPEN_MODES = ("ask", "continue", "new")
EMPTY_PERIOD = group_stats([], [], False)  # o mesmo que o motor manda sem mapa nenhum


class DemoSessions:
    def __init__(self, now: datetime) -> None:
        def at(hours: float) -> str:
            return (now - timedelta(hours=hours)).isoformat()

        # `runs`: que fatia dos mapas do demo é desta sessão (None = todos; [] = nenhum).
        self.sessions = [
            {"id": 1, "name": f"{now - timedelta(hours=7):%d/%m %H:%M}", "started_at": at(7), "ended_at": None,
             "runs": slice(None)},
            {"id": 2, "name": "Liga nova: farm de breach com tablets T15 juicados", "started_at": at(30),
             "ended_at": at(26), "runs": slice(0, 3)},
            {"id": 3, "name": "Teste vazio", "started_at": at(50), "ended_at": at(49.5), "runs": slice(0, 0)},
            {"id": 4, "name": "Pit sem sorte", "started_at": at(80), "ended_at": at(78), "runs": slice(3, 5),
             "loss": True},
        ]
        self.active = 1
        self.open_mode = "ask"
        self.open_recent = 30
        self.prompt: dict | None = None
        self.resumed: dict | None = None  # "continuando a sessão…" (sessão anterior com mapa há pouco)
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
            leagues: dict[str | None, int] = {}  # ligas dos mapas da sessão, como `SessionStore.leagues`
            for run in runs:
                leagues[run.get("league")] = leagues.get(run.get("league"), 0) + 1
            rows.append({key: session[key] for key in ("id", "name", "started_at", "ended_at")}
                        | {"maps": len(runs), "unreadable": 0, "profit_divine": -abs(profit) - 1.2 if session.get("loss") else profit,
                           "leagues": [{"league": league, "maps": maps} for league, maps in leagues.items()]})
        return rows

    def open_prompt(self, everything: list[dict]) -> None:
        """A pergunta da abertura, como o motor real manda quando a sessão anterior tem mapas."""
        current = next(row for row in self.listing(everything) if row["id"] == self.active)
        if os.environ.get("TRUEDIV_DEMO_RESUMED") == "1":  # simula a continuação sem pergunta (mapa recente)
            self.resumed = {"id": current["id"], "name": current["name"], "last_at": datetime.now().astimezone().isoformat()}
            return
        self.prompt = {key: current[key] for key in ("id", "name", "maps", "profit_divine", "unreadable")}

    def info(self) -> dict:
        return {"id": self.active, "name": self._get(self.active)["name"], "open_mode": self.open_mode,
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
        self.sessions.insert(0, {"id": self._next, "name": name or f"{now:%d/%m %H:%M}", "started_at": now.isoformat(),
                                 "ended_at": None, "runs": slice(0, 0)})
        self.active, self._next = self._next, self._next + 1

    def handle(self, command: str, message: dict) -> dict | None:
        reply = self._apply(command, message)
        if reply is not None and reply["type"] == "notice":
            self.resumed = None  # como no motor: só o comando aplicado encerra o aviso de "continuando"
        return reply

    def _apply(self, command: str, message: dict) -> dict | None:
        """Aviso ou erro para a tela, como o motor real."""
        session = self._get(message.get("id"))
        name = message.get("name").strip() if isinstance(message.get("name"), str) else ""
        if command == "session_open_recent":
            if message.get("value") not in (0, 15, 30, 60):
                return {"type": "error", "message": "Escolha inválida para a abertura do app."}
            self.open_recent = message["value"]
            return {"type": "notice", "message": "Preferência de abertura salva."}
        if command == "session_new":
            self._new(name or None)
            self.prompt = None
            return {"type": "notice", "message": "Sessão nova começada. A próxima leitura do inventário vira a base."}
        if command == "session_open_choice" and message.get("choice") in ("continue", "new"):
            if self.prompt is None:  # já respondida: como o motor, não cria outra sessão
                return None
            if message.get("remember") is True:
                self.open_mode = message["choice"]
            self.prompt = None
            if message["choice"] == "new":
                self._new()
            return {"type": "notice", "message": "Escolha da abertura aplicada."}
        if command == "session_open_mode" and message.get("value") in OPEN_MODES:
            self.open_mode = message["value"]
            return {"type": "notice", "message": "Preferência de abertura salva."}
        if session is None:
            return {"type": "error", "message": "Sessão não encontrada."}
        if command == "session_rename":
            if not name or len(name) > 60:
                return {"type": "error", "message": "O nome da sessão precisa ter de 1 a 60 caracteres."}
            session["name"] = name
            return {"type": "notice", "message": "Sessão renomeada."}
        if command == "session_activate":
            self._get(self.active)["ended_at"] = datetime.now().astimezone().isoformat()
            session["ended_at"], self.active, self.prompt = None, session["id"], None
            return {"type": "notice", "message": "Sessão ativada. A próxima leitura do inventário vira a base."}
        if command == "session_delete":
            if message.get("confirm") is not True or message.get("mark") != DEMO_MARK:
                return {"type": "error", "message": "A sessão não foi excluída: falta confirmar a exclusão."}
            self.sessions.remove(session)
            if session["id"] == self.active:  # a ativa sumiu: começa outra, zerada
                self._new()
            return {"type": "notice", "message": "Sessão excluída com os mapas dela."}
        return {"type": "error", "message": "Comando de sessão desconhecido."}
