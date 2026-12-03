"""Liga em que o jogador joga: escolhida por ele, nunca adivinhada em silêncio (W7, L8).

A liga em uso decide de qual economia vêm as cotações e fica gravada em cada mapa e na
sessão. Ela é, nesta ordem:

1. a que o jogador escolheu ou confirmou na dashboard (fica no banco);
2. sem escolha na dashboard, a da variável `TRUEDIV_PRICE_FEED_LEAGUE` (configuração explícita);
3. sem nenhuma das duas, a liga cujas cotações o app já vinha usando: a do snapshot que o
   modo automático antigo deixou em cache. Ela fica em uso como **não confirmada**: a dashboard
   mostra qual é e pede a confirmação, e os mapas feitos nesse meio tempo ficam marcados
   (`league_confirmed` 0);
4. num PC novo, **nenhuma**: a liga do catálogo que vem com o app é a de quem o gerou (e pode já
   ter acabado), não a do jogador. Até ele escolher, os itens ficam sem cotação.

As ligas para escolher vêm do servidor de cotações (`leagues.json`). A liga nunca é lida da
memória do jogo nem deduzida do que o jogador está fazendo. Escolher e confirmar exigem a lista:
sem ela (ou com a liga fora dela, que é a liga encerrada), o motor diz por que não dá, e a marca
de "não confirmada" fica.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3
from typing import Callable

from truediv import quote_age
from truediv.league_open import SETTING_OPEN_SINCE, instant as _instant, made_without_league
from truediv.price_client import league_name
from truediv.store import ANY_LEAGUE, RunStore

SETTING = "league"  # liga em uso
SETTING_BY = "league_chosen_by"  # quem escolheu; ausente = em uso sem confirmação
SETTING_AT = "league_chosen_at"
_OPEN_SLACK = timedelta(days=1)  # o mapa leva a hora do Client.txt, que pode ser bem antes de o motor o ver (PC suspenso)
BY_PLAYER = "player"
BY_ENV = "env"
# `state.league.list`: de onde veio a lista de ligas (o que dizer ao jogador quando ela falta).
LIST_OK = "ok"  # do servidor, nesta execução
LIST_CACHED = "cached"  # a última que o servidor mandou, em disco
LIST_EMPTY = "empty"  # o servidor respondeu sem nenhuma liga
LIST_WAITING = "waiting"  # o pedido ainda não voltou
LIST_UNAVAILABLE = "unavailable"  # sem rede, servidor fora do ar ou sem lista
NO_LIST = ("A lista de ligas do servidor de cotações não chegou: sem ela não dá para escolher nem confirmar a liga. "
           "Confira a conexão e tente de novo.")
NOT_LISTED = ("Essa liga não está na lista do servidor de cotações (a liga acabou?). Escolha a liga em que você "
              "joga agora.")
UNKNOWN = "unknown"  # no protocolo: o grupo dos mapas sem liga registrada (antes da W7)


class LeagueError(ValueError):
    """Pedido inválido: a mensagem vai para o jogador."""


def _clean(league: object) -> str | None:
    try:
        return league_name(league)
    except ValueError:
        return None


@dataclass(frozen=True)
class Choice:
    id: str | None  # None = nenhuma liga conhecida (sem preços)
    chosen_by: str | None = None
    chosen_at: str | None = None

    @property
    def confirmed(self) -> bool:
        return self.id is not None and self.chosen_by is not None


class LeagueDesk:
    """Guarda a escolha, a lista de ligas do servidor e monta o `state.league`."""

    def __init__(self, store: RunStore, env_league: str = "", in_use: Callable[[], str | None] = lambda: None) -> None:
        self.store = store
        self.available: list[dict] = []  # ligas com cotação no servidor: {id, name, fetched_at}
        self.available_at: str | None = None
        self.open_since = _instant(store.setting(SETTING_OPEN_SINCE))
        self._open_saved = self.open_since is not None
        store.db.level.open_since = lambda: self.open_since  # o nível nas taxas (run_level.py) segue a mesma marca do selo
        saved, by = _clean(store.setting(SETTING)), store.setting(SETTING_BY)
        env = _clean(env_league)
        # Variável preenchida com algo que não é nome de liga ("auto" é o padrão antigo e não conta): quem
        # abre o motor avisa no log, em vez de a configuração sumir calada.
        self.ignored_env = env is None and env_league.strip() not in ("", "auto")
        if saved and by == BY_PLAYER:
            self.choice = Choice(saved, BY_PLAYER, store.setting(SETTING_AT))
        elif env:
            self.choice = Choice(env, BY_ENV)
        else:
            if not saved:  # primeira abertura: fica a que o app já usava, à espera da confirmação (ou nenhuma)
                saved = _clean(in_use())
                if saved:
                    store.set_setting(SETTING, saved)
            self.choice = Choice(saved)

    def tag(self) -> tuple[str | None, bool]:
        """(liga em uso, confirmada?) para gravar no mapa que começa agora."""
        if self.choice.id is None:
            since = quote_age.now() - _OPEN_SLACK
            if self.open_since is None or since < self.open_since:  # relógio para trás: vale a mais antiga
                self.open_since, self._open_saved = since, False
            self._save_open_since()
        return self.choice.id, self.choice.confirmed

    def _save_open_since(self) -> None:
        if not self._open_saved:
            try:
                self.store.set_setting(SETTING_OPEN_SINCE, self.open_since.isoformat())
                self._open_saved = True
            except sqlite3.Error:  # o mapa começa do mesmo jeito; tenta de novo no próximo
                self.store.db.rollback()

    def unchosen(self, league: object, started_at: str, recorded: bool = False) -> bool:
        """O mapa foi feito sem liga escolhida? (Não o mapa antigo, de antes do registro da liga.) Duas provas, e uma
        basta: ele começou depois de `open_since`, ou todo o loot dele tem a procedência gravada (`recorded`), que nasceu
        junto com o registro da liga. A segunda vale quando a data falta, não se lê ou não o alcança (PC suspenso)."""
        return made_without_league(league, started_at, self.open_since, recorded)

    def set_available(self, leagues: list[dict], at: datetime | None) -> None:
        """`at`: quando a lista chegou do servidor nesta execução; None = veio do cache em disco."""
        self.available, self.available_at = leagues, at.isoformat() if at else None

    def choose(self, league: object, at: datetime) -> Choice:
        """Escolha ou confirmação do jogador. Só vale liga da lista do servidor, mesmo que seja a que já está em
        uso: sem a lista não há como saber se ela existe, e a confirmação só tiraria a marca."""
        name = _clean(league)
        if name is None:
            raise LeagueError("Escolha uma liga da lista.")
        again = name == self.choice.id and self.choice.confirmed  # já confirmada: repetir não muda nada
        if not again and not self._listed(name):
            raise LeagueError(NOT_LISTED if self.available else NO_LIST)
        choice = Choice(name, BY_PLAYER, at.isoformat())
        rows = ((SETTING, name), (SETTING_BY, BY_PLAYER), (SETTING_AT, choice.chosen_at))
        with self.store.db as db:  # grava antes, tudo ou nada: se o banco recusa, a liga em uso continua a de antes
            db.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", rows)
        self.choice = choice
        return choice

    def _listed(self, league: str | None) -> bool:
        return any(row["id"] == league for row in self.available)

    def list_state(self, asked: bool) -> str:
        """De onde veio a lista de ligas. `asked`: o servidor já foi consultado (ou não há como consultar)."""
        if self.available:
            return LIST_OK if self.available_at else LIST_CACHED
        if self.available_at:
            return LIST_EMPTY
        return LIST_UNAVAILABLE if asked else LIST_WAITING

    def scope(self, value: object) -> object:
        """`league` de um pedido de estatísticas → filtro do banco: ausente = a liga em uso;
        "unknown" = mapas sem liga registrada. Não existe "todas": medianas e médias nunca juntam economias."""
        if value == UNKNOWN:
            return None
        return _clean(value) or self.choice.id

    def state(self) -> dict:
        """`state.league` (contrato com a dashboard e a verificação ao abrir)."""
        choice = self.choice
        names = {row["id"]: row["name"] for row in self.available}
        return {
            "id": choice.id,
            "name": names.get(choice.id, choice.id),
            "confirmed": choice.confirmed,
            "chosen_by": choice.chosen_by,
            "chosen_at": choice.chosen_at,
            # False = a liga em uso saiu da lista do servidor (liga encerrada); None = sem lista para conferir.
            "listed": (choice.id in names) if self.available else None,
            # A liga em uso ainda não foi confirmada e dá para confirmar (está na lista do servidor).
            "can_confirm": choice.id is not None and not choice.confirmed and self._listed(choice.id),
            "available": self.available,
            "available_at": self.available_at,
        }


def label(league: str | None) -> str:
    return league if league else "Liga não registrada"


def scope_name(scope: object) -> str | None:
    """Filtro do banco → valor do protocolo (`league` das respostas); None = sem filtro de liga."""
    if scope is ANY_LEAGUE:
        return None
    return UNKNOWN if scope is None else scope
