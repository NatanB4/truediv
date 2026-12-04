"""Parte do `Engine` da liga: a escolha do jogador, a troca das cotações e o que vai no estado.

Regras em `truediv/league.py`. Trocar de liga é trocar de economia (e de personagem):
o mapa aberto fecha, a grade lida antes deixa de valer como base e nenhuma cotação da
liga anterior fica em uso. Confirmar a liga que já está em uso não mexe em nada disso.
Na primeira escolha, a volta ainda por ler do mapa feito sem liga é lida depois, sem cotação (league_return.py).
"""

from datetime import datetime
from pathlib import Path
import time

from truediv.messages import MessageText, message_text
from truediv.engine_catalog import open_local
from truediv.league import LeagueDesk, LeagueError, label, scope_name
from truediv.league_return import carry
from truediv.price_client import FeedCatalog, LeagueIndexClient, PriceFeedClient, legacy_auto_snapshot
from truediv.quotes import total

LEAGUE_COMMANDS = {"league_set"}


def _now() -> datetime:
    return datetime.now().astimezone()


class LeagueMixin:
    """Usa `store`, `tracker`, `price_feed`, `prices`, `sessions`, `session_id`, `stats`, `payloads`, `community`,
    `emit`, `log`, `publish`, `_persist`, `_fresh_tracker` e `_forget_readings` do `Engine`."""

    def _open_league(self, cache: Path, prices: PriceFeedClient | None, index: LeagueIndexClient | None,
                     env_league: str) -> dict | None:
        """Na partida: decide a liga em uso e aponta o catálogo e as cotações para ela.

        `prices`: o cliente do feed (no modo sem rede, um que só lê o cache em disco e nunca é iniciado).
        Devolve o snapshot em cache dessa liga, se houver (já aplicado ao catálogo)."""
        local = open_local(self, cache)  # sem catálogo, um vazio: o motor sobe degradado (engine_catalog.py)
        legacy: list[dict | None] = []  # lido do disco só se for preciso, e uma vez

        def old_snapshot() -> dict | None:
            if not legacy:
                legacy.append(legacy_auto_snapshot(prices.base, cache) if prices else None)
            return legacy[0]

        def in_use() -> str | None:  # só na primeira abertura: o que o app já vinha usando; PC novo, nenhuma
            return (old_snapshot() or {}).get("league")

        self.league = LeagueDesk(self.store, env_league, in_use)
        if self.league.ignored_env:
            self.log("TRUEDIV_PRICE_FEED_LEAGUE não é um nome de liga válido e foi ignorada.", show=False)
        self.league_index = index
        listed = index.cached() if index else None
        if listed:
            self.league.set_available(listed["leagues"], None)
        league = self.league.choice.id
        self.catalog = FeedCatalog(local, league)
        self.price_cache = prices
        saved = None
        if prices and league:
            prices.set_league(league)
            # Sem snapshot desta liga pedido pelo nome ainda (primeira abertura depois da W7): vale o que o
            # modo automático antigo deixou, se for da mesma liga, até o download chegar.
            saved = prices.cached() or prices.accept(old_snapshot())
            if saved:
                self.catalog.apply(saved)
        return saved

    def _league_tag(self) -> tuple[str | None, bool]:
        before, tag = self.league.open_since, self.league.tag()
        if self.league.open_since != before:  # muda a marca de mapas já mostrados: a lista e as estatísticas se refazem
            self.quality._changed()
            self.stats.invalidate()
        return tag

    def _league_tick(self) -> None:
        """Lista de ligas que chegou do servidor (thread do `LeagueIndexClient`)."""
        listed = self.league_index.take() if self.league_index else None
        if listed is not None:
            self.league.set_available(listed["leagues"], _now())
            self.tracker.version += 1

    def _league_command(self, message: dict) -> None:
        try:
            notice = self._choose_league(message.get("league"), message.get("include_session") is True)
        except LeagueError as error:  # validação: vai para o jogador
            self.emit({"type": "error", **error.args[0].fields})
            return
        self.emit({"type": "notice", **notice.fields})
        self.stats.invalidate()
        self.publish(force=True)

    def _choose_league(self, league: object, include_session: bool) -> MessageText:
        previous = self.league.choice
        choice = self.league.choose(league, _now())
        if choice.id != previous.id:
            return self._switch_league(choice.id, previous.id)
        # Confirmação da liga que já estava em uso: vale daqui para a frente e para o mapa aberto.
        confirmed = [run for run in self.tracker.runs
                     if run.league == choice.id and not run.league_confirmed and (include_session or run.ended_at is None)]
        for run in confirmed:
            run.league_confirmed = True
            self.store.save(run, self.session_id)
        self.tracker.version += 1
        self.log(f"Liga confirmada: {choice.id}.", show=False)
        return message_text("engine.league.confirmed", league=choice.id)

    def _switch_league(self, league: str, previous: str | None) -> MessageText:
        # A memória troca inteira antes de o banco ser tocado: uma gravação que falha no meio não pode deixar a liga
        # nova com as cotações, a base ou o mapa aberto da anterior.
        # Primeira escolha com a volta ainda por ler: a volta é do mesmo personagem e vai junto (league_return.py).
        carried = previous is None and self.tracker.pending
        if not carried:
            self.tracker.close_session(_now())  # o mapa aberto é da liga anterior: fecha, e a entrada sem volta fica marcada
        tracker = self._fresh_tracker(keep_capture=carried)  # inventário de outra liga não é base
        tracker.runs, tracker.session_started = self.tracker.runs, self.tracker.session_started
        tracker.version = self.tracker.version + 1
        if carried:
            carry(self.tracker, tracker)
        self.tracker = tracker
        if not carried:  # com a volta levada, a imagem da volta parcial continua sendo a prova dela
            self._return_image = None
        self.prices.switch(league)
        forget = getattr(self, "_forget_readings", None)  # os motores de teste sem leitor não têm o que esquecer
        if forget is not None:
            forget()
        self._persist()
        self._tag_session()
        self.log(f"Liga trocada: {label(previous)} → {league}.", show=False)
        if tracker.runs:
            return message_text("engine.league.active_mixed", league=league)
        return message_text("engine.league.active", league=league)

    def _tag_session(self) -> None:
        """Sessão ativa ainda sem mapas fica na liga em uso (na partida e quando o jogador troca de liga).
        Com mapas, a liga da sessão é a de quando ela começou, e cada mapa guarda a sua."""
        league = self.league.choice.id
        if self.session_id is not None and league and not self.tracker.runs:
            self.sessions.set_league(self.session_id, league)

    def _session_leagues(self) -> list[dict]:
        """Ligas dos mapas da sessão ativa, na ordem em que apareceram (mais de uma: a sessão soma economias)."""
        counts: dict[str | None, int] = {}
        for run in self.tracker.runs:
            counts[run.league] = counts.get(run.league, 0) + 1
        return [{"league": league, "maps": maps} for league, maps in counts.items()]

    def _league_state(self) -> dict:
        """`state.league`: a liga em uso, se foi confirmada, as que dá para escolher e as da sessão ativa.
        `unconfirmed_maps`: mapas fechados da sessão feitos nesta liga antes de o jogador confirmar."""
        league = self.league.choice.id
        earlier = sum(1 for run in self.tracker.runs
                      if league and run.league == league and not run.league_confirmed and run.ended_at is not None)
        index = self.league_index
        asked = self.price_feed is None or index is None or index.last_status is not None  # sem rede não há o que esperar
        return {**self.league.state(), "list": self.league.list_state(asked), "session": self._session_leagues(),
                "unconfirmed_maps": earlier}

    def _stats_state(self, now: datetime) -> dict:
        """`state.stats`: as estatísticas da sessão ativa só com os mapas da liga em uso."""
        scope = self.league.scope(None)
        return {**self.stats.payload(self.tracker, now, self.session_id, scope), "league": scope_name(scope),
                "leagues": self.stats.leagues(self.session_id, self.tracker)}

    def _session_loot(self) -> list[dict]:
        """Loot da sessão por item: cada parte com a cotação que valia (um lote por cotação), refeito
        só quando algo muda (uma sessão continuada pode ter milhares de mapas)."""
        tracker = self.tracker
        # O relógio (a cada 10 s) deixa entrar o ícone de um item que acabou de ser baixado.
        key = (id(tracker), tracker.version, self.prices.version, self.community.mode, self.payloads.revision,
               int(time.monotonic() // 10))
        cached = self.__dict__.get("_session_loot_cache")
        if cached is None or cached[0] != key:
            loot = total((item, stack) for run in tracker.runs for item, stack in run.counted_loot.items())
            cached = self._session_loot_cache = (key, self.payloads.items(loot))
        return cached[1]
