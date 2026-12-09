"""The part of `Engine` that handles leagues: player choice, switching quotes, and state fields.

Rules in `truediv/league.py`. Switching leagues changes both the economy and the character.
The open map closes, the previous grid no longer qualifies as a baseline, and no quotes from
the previous league stay active. Confirming the current league does not affect any of that.
On the first choice, an unread return from a map played without a league is read later, without a quote (league_return.py).
"""

from datetime import datetime
from pathlib import Path
import time

from truediv.messages import MessageText, message_text
from truediv.engine_catalog import open_local
from truediv.league import LeagueDesk, LeagueError, label, scope_name
from truediv.league_return import carry
from truediv.price_client import FAILED, FeedCatalog, LeagueIndexClient, PriceFeedClient, legacy_auto_snapshot
from truediv.quotes import total

LEAGUE_COMMANDS = {"league_set"}


def _now() -> datetime:
    return datetime.now().astimezone()


class LeagueMixin:
    """Uses `store`, `tracker`, `price_feed`, `prices`, `sessions`, `session_id`, `stats`, `payloads`, `community`,
    `emit`, `log`, `publish`, `_persist`, `_fresh_tracker`, and `_forget_readings` from `Engine`."""

    def _open_league(self, cache: Path, prices: PriceFeedClient | None, index: LeagueIndexClient | None,
                     env_league: str) -> dict | None:
        """At startup, select the current league and point the catalog and quotes at it.

        `prices`: the feed client (offline, one that only reads the disk cache and is never started).
        Returns the cached snapshot for the league, if present (already applied to the catalog)."""
        local = open_local(self, cache)  # With no catalog, use an empty one. The engine starts in degraded mode (engine_catalog.py).
        legacy: list[dict | None] = []  # Read from disk only if needed, and only once.

        def old_snapshot() -> dict | None:
            if not legacy:
                legacy.append(legacy_auto_snapshot(prices.base, cache) if prices else None)
            return legacy[0]

        def in_use() -> str | None:  # First launch only: whatever the app was already using, or none on a new PC.
            return (old_snapshot() or {}).get("league")

        self.league = LeagueDesk(self.store, env_league, in_use)
        if self.league.ignored_env:
            self.log("TRUEDIV_PRICE_FEED_LEAGUE não é um nome de liga válido e foi ignorada.", show=False)
        self.league_index = index
        listed = index.cached() if index else None
        self.latest_app = listed.get("latest_app") if listed else None
        if listed:
            self.league.set_available(listed["leagues"], None)
            self.league.save_retirement()
        league = self.league.active_id
        self.catalog = FeedCatalog(local, league, suspended=self.league.retired)
        self.price_cache = prices
        saved = None
        if prices:
            prices.first_snapshot_published = self.league.has_snapshot_after
            prices.set_league(league)
        if prices and league:
            # No snapshot requested by this league's name yet (first launch after W7). Use what the old automatic
            # mode left if it is for the same league, until the download arrives.
            saved = prices.cached() or prices.accept(old_snapshot())
            if saved:
                self.catalog.apply(saved)
        return saved

    def _league_tag(self) -> tuple[str | None, bool]:
        self._suspend_retired_quotes()
        if self.league.retired:
            self.tracker.unprice_pending_consumption()
        before, tag = self.league.open_since, self.league.tag()
        if self.league.open_since != before:  # Changes the flag on maps already displayed, so the list and stats rebuild.
            self.quality._changed()
            self.stats.invalidate()
        return tag

    def _league_tick(self) -> None:
        """List of leagues from the server (the `LeagueIndexClient` thread)."""
        index = self.league_index
        listed = index.take() if index else None
        if listed is not None:
            self.latest_app = listed.get("latest_app")
            self.league.set_available(listed["leagues"], _now(), index.observed_order)
            self.tracker.version += 1
        self.league.save_retirement()
        if not self.tracker.waiting:
            self._suspend_retired_quotes()

    def _suspend_retired_quotes(self) -> None:
        if self.league.retired and self.catalog.snapshot().league:
            self.prices.switch(None)
            self._forget_league_readings()

    def _league_command(self, message: dict) -> None:
        try:
            notice = self._choose_league(message.get("league"), message.get("include_session") is True)
        except LeagueError as error:  # Validation message: send it to the player.
            self.emit({"type": "error", **error.args[0].fields})
            return
        observe = getattr(self, "_observe_price_reliability", None)
        if observe is not None:
            observe()
        self.emit({"type": "notice", **notice.fields})
        self.stats.invalidate()
        self.publish(force=True)

    def _choose_league(self, league: object, include_session: bool) -> MessageText:
        previous = self.league.choice
        retired = self.league.retired
        choice = self.league.choose(league, _now())
        if retired or choice.id != previous.id:
            old_economy = None if retired and self.tracker.current and self.tracker.current.league is None else previous.id
            return self._switch_league(choice.id, old_economy)
        # Confirming the league already in use applies from now on and to the open map.
        confirmed = [run for run in self.tracker.runs
                     if run.league == choice.id and not run.league_confirmed and (include_session or run.ended_at is None)]
        for run in confirmed:
            run.league_confirmed = True
            self.store.save(run, self.session_id)
        self.tracker.version += 1
        self.log(f"Liga confirmada: {choice.id}.", show=False)
        return message_text("engine.league.confirmed", league=choice.id)

    def _switch_league(self, league: str, previous: str | None) -> MessageText:
        # Switch all in-memory state before touching the database. A write failure partway through must not leave the new league
        # using the old league's quotes, baseline, or open map.
        # First selection with an unread return. Because the return is from the same character, carry it over (league_return.py).
        carried = previous is None and self.tracker.pending and not self.tracker.awaiting_character
        if not carried:
            self.tracker.close_session(_now())  # The open map belongs to the previous league. Close it and flag its entry without a return.
        tracker = self._fresh_tracker(keep_capture=carried)  # Inventory from another league cannot serve as a baseline.
        tracker.runs, tracker.session_started = self.tracker.runs, self.tracker.session_started
        tracker.version = self.tracker.version + 1
        if self.tracker._closed_for_restart:
            tracker._closed_entries = None  # A game restart cannot reuse a run from the previous league, even if unrecorded.
        if carried:
            carry(self.tracker, tracker)
        self.tracker = tracker
        if not carried:  # With the return carried over, the partial return's image still serves as its evidence.
            self._return_image = None
        self.prices.switch(league)
        self._forget_league_readings()
        self._persist()
        self._tag_session()
        self.log(f"Liga trocada: {label(previous)} → {league}.", show=False)
        if tracker.runs:
            return message_text("engine.league.active_mixed", league=league)
        return message_text("engine.league.active", league=league)

    def _forget_league_readings(self) -> None:
        forget = getattr(self, "_forget_readings", None)  # Test engines without a reader have nothing to forget.
        if forget is not None:
            forget()

    def _tag_session(self) -> None:
        """An active session with no maps yet uses the current league (at startup and when the player switches leagues).
        Once it has maps, the session keeps the league it started with, and each map stores its own."""
        league = self.league.active_id
        if self.session_id is not None and league and not self.tracker.runs:
            self.sessions.set_league(self.session_id, league)

    def _session_leagues(self) -> list[dict]:
        """Leagues for maps in the active session, in order of appearance. If there is more than one, the session combines economies."""
        counts: dict[str | None, int] = {}
        for run in self.tracker.runs:
            counts[run.league] = counts.get(run.league, 0) + 1
        return [{"league": league, "maps": maps} for league, maps in counts.items()]

    def _league_state(self) -> dict:
        """`state.league`: current league, whether it is confirmed, available choices, and leagues in the active session.
        `unconfirmed_maps`: closed maps from the session, played in this league before the player confirmed it."""
        league = self.league.choice.id
        earlier = sum(1 for run in self.tracker.runs
                      if league and run.league == league and not run.league_confirmed and run.ended_at is not None)
        index = self.league_index
        asked = self.price_feed is None or index is None or index.last_status is not None  # While offline, there is nothing to wait for.
        failed = index is not None and index.last_status == FAILED
        return {**self.league.state(), "list": self.league.list_state(asked, failed), "session": self._session_leagues(),
                "unconfirmed_maps": earlier, "latest_app": self.latest_app}

    def _stats_state(self, now: datetime) -> dict:
        """`state.stats`: active session stats using only maps from the current league."""
        scope = self.league.scope(None)
        return {**self.stats.payload(self.tracker, now, self.session_id, scope), "league": scope_name(scope),
                "leagues": self.stats.leagues(self.session_id, self.tracker)}

    def _session_loot(self) -> list[dict]:
        """Session loot by item, each portion using the quote in effect at the time (one batch per quote). Rebuilds
        only when something changes (a resumed session can have thousands of maps)."""
        tracker = self.tracker
        # The clock (every 10 s) lets an icon just downloaded for an item appear.
        key = (id(tracker), tracker.version, self.prices.version, self.community.mode, self.payloads.revision,
               int(time.monotonic() // 10))
        cached = self.__dict__.get("_session_loot_cache")
        if cached is None or cached[0] != key:
            loot = total((item, stack) for run in tracker.runs for item, stack in run.counted_loot.items())
            cached = self._session_loot_cache = (key, self.payloads.items(loot))
        return cached[1]
