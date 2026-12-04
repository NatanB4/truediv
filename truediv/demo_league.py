"""Liga e procedência no modo demo (W7): o mesmo `state.league`, as datas por categoria e as
pilhas com preço, fonte, data e taxa que o motor grava, com dados simulados.

Mostra na tela: a liga em uso sem confirmação (até o jogador confirmar no cabeçalho), uma
categoria de cotação velha, um item sem cotação e mapas antigos com a liga não registrada.
"""

from datetime import datetime, timedelta

from truediv.messages import say
from truediv.contracts import Catalog
from truediv.demo_sessions import EMPTY_PERIOD
from truediv.league import LIST_OK, UNKNOWN
from truediv.quote_age import MAX_QUOTE_AGE, UNIT_IDS
from truediv.quotes import SOURCE_NINJA, SOURCE_NONE, Inventory, Stack, stamped, total
from truediv.runs import Location

OTHER_LEAGUE = "Forbidden Rites"
_CATEGORIES = (("Currency", "Moedas", 35), ("Fragments", "Fragmentos", 35), ("Runes", "Runas", 60 * 30))


class DemoLeague:
    def __init__(self, catalog: Catalog, now: datetime) -> None:
        self.catalog = catalog
        self.now = now
        snapshot = catalog.snapshot()
        self.id, self.rate = snapshot.league, snapshot.exalted_per_divine
        self.home = self.id  # a liga dos mapas e das estatísticas simulados: trocar de liga não muda a deles
        self.chosen_at: str | None = None  # None: em uso sem confirmação
        self.quoted_at = (now - timedelta(minutes=35)).isoformat()
        # Uma runa do catálogo faz o papel de item sem cotação nesta liga (fora da soma, não 0).
        self.unquoted = next((item.id for item in catalog.items() if item.category == "Runes"), None)

    def tag(self) -> tuple[str, bool]:
        return self.id, self.chosen_at is not None

    def stack(self, key: str, quantity: int) -> Stack:
        """Pilha lida agora: com a cotação do catálogo e a procedência, como `Pricing.reprice` no motor."""
        item = self.catalog.get(key)
        unit = item.value_divine if item and key != self.unquoted else 0.0
        if not unit:
            return stamped(quantity, None, SOURCE_NONE, None, self.rate)
        # Faixa larga de exemplo no Chaos Orb: mostra a barra baixa–média–alta e o preço "~".
        band = {"low": unit * 0.8, "high": unit * 1.35, "range_source": "ninja_confidence"} if key == "chaos" else {}
        return stamped(quantity, unit, SOURCE_NINJA, self.quoted_at, self.rate, **band)

    def rune(self, quantity: int) -> Inventory:
        """O item sem cotação do demo, para somar a uma leitura."""
        return {self.unquoted: self.stack(self.unquoted, quantity)} if self.unquoted else {}

    def reprice(self, inventory: Inventory) -> Inventory:
        return {key: self.stack(key, stack.quantity) if self.catalog.get(key) else stack
                for key, stack in inventory.items()}

    def handle(self, message: dict, tracker) -> dict:
        league = message.get("league")
        if league not in (self.id, OTHER_LEAGUE):
            return {"type": "error", **say("engine.league.choose")}
        changed = league != self.id
        now = datetime.now().astimezone()
        self.id, self.chosen_at = league, now.isoformat()
        if changed:  # como no motor: o mapa aberto é da liga anterior e fecha; o tracker recomeça fora do mapa
            tracker.close_session(now)
            tracker.location, tracker.area, tracker.since = Location.UNKNOWN, None, None
            tracker.version += 1
            return {"type": "notice", **say("engine.league.demo_active", league=league)}
        for run in tracker.runs:  # como no motor: vale para o mapa aberto e, se o jogador pedir, para os da sessão
            if run.league == league and (run.ended_at is None or message.get("include_session") is True):
                run.league_confirmed = True
        tracker.version += 1
        return {"type": "notice", **say("engine.league.confirmed", league=league)}

    def state(self, runs: list) -> dict:
        counts: dict[str | None, int] = {}
        for run in runs:
            counts[run.league] = counts.get(run.league, 0) + 1
        available = [{"id": name, "name": name, "fetched_at": self.quoted_at} for name in dict.fromkeys((self.id, OTHER_LEAGUE))]
        earlier = sum(1 for run in runs if run.league == self.id and not run.league_confirmed and run.ended_at)
        return {"id": self.id, "name": self.id, "confirmed": self.chosen_at is not None,
                "chosen_by": "player" if self.chosen_at else None, "chosen_at": self.chosen_at, "listed": True,
                "available": available, "available_at": self.quoted_at, "unconfirmed_maps": earlier,
                "list": LIST_OK, "can_confirm": self.chosen_at is None,
                "session": [{"league": league, "maps": maps} for league, maps in counts.items()]}

    def buckets(self) -> list[dict]:
        """`stats.leagues` do demo: os mapas recentes na liga em que o demo abriu e os antigos sem liga
        registrada. Depois de uma troca, a liga nova aparece sem mapas (a dashboard põe a aba dela)."""
        return [{"league": league, "runs": 6, "left_out": 0} for league in (self.home, None)]

    def periods(self, asked: object, periods: dict) -> dict:
        """Estatísticas da liga pedida (sem pedido, a em uso): só a liga dos mapas simulados e a
        "não registrada" têm o que mostrar; outra liga ainda não tem mapa nenhum."""
        shown = asked or self.id
        return periods if shown in (self.home, UNKNOWN) else {key: EMPTY_PERIOD for key in periods}

    def prices(self) -> dict:
        """`state.prices` do demo: uma categoria (Runas) ficou velha e a data geral não mostraria isso."""
        categories = [{"category": category, "label": label, "quotes": 40,
                       "fetched_at": (self.now - timedelta(minutes=minutes)).isoformat()}
                      for category, label, minutes in _CATEGORIES]
        total = sum(1 for item in self.catalog.items() if item.id not in UNIT_IDS)
        missing = int(self.unquoted is not None)  # a runa sem cotação do demo
        quotes = {"state": "partial" if missing else "ok", "total": total, "valid": total - missing, "expired": 0,
                  "missing": missing, "unverified": 0, "expired_since": None, "newest_at": self.quoted_at,
                  "max_age_days": MAX_QUOTE_AGE.days, "rate": "ok", "rate_at": self.quoted_at}
        return {"quotes": quotes, "community_expired": False, "league": self.id, "loaded": True, "categories": categories,
                "ninja_at": self.quoted_at,
                "ninja_cached": False, "community_at": None, "community_cached": True, "enabled": False,
                "updates": {"ninja": None, "community": None},
                "refreshing": False, "refresh_wait": 0}

    @staticmethod
    def session_loot(runs: list, describe) -> list[dict]:
        """Loot da sessão por item, um lote por cotação (como `LeagueMixin._session_loot`)."""
        return describe(total((key, stack) for run in runs for key, stack in run.counted_loot.items()))
