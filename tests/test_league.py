"""Player-selected league (W7/L8): never guessed silently, saved on every map and session, and changeable
mid-session. Per-league stats, receipts, and unpriced costs are in test_league_stats.py with the same test
engine (`LeagueEngine`)."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import queue
from urllib.error import HTTPError

import pytest

from truediv import feed_http
from truediv.community import CommunityDesk
from truediv.engine_commands import CommandsMixin
from truediv.engine_league import LeagueMixin
from truediv.engine_quality import QualityMixin
from truediv.engine_receipts import ReceiptMixin
from truediv.engine_sessions import SessionsMixin
from truediv.history_cache import HistoryCache
from truediv.league import BY_ENV, BY_PLAYER, LeagueDesk, LeagueError
from truediv.log_watcher import AreaGenerated, AreaLoaded
from truediv.payloads import Payloads
from truediv.price_client import LeagueIndexClient, PriceFeedClient
from truediv.price_cycle import ManualRefresh, PriceCycle
from truediv.quality_store import QualityStore
from truediv.quote_book import QuoteBook
from truediv.quote_ranges import QuoteRanges
from truediv.runs import Location, RunTracker, Stack
from truediv.stats import StatsDesk
from truediv.store import RunStore

URL = "https://feed.example.com"
ALDUR, RITES = "Runes of Aldur", "Forbidden Rites"
NOW = datetime.now(UTC)
T0 = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
HIDEOUT = "HideoutRemidusMonastery_"
CHAOS = {ALDUR: 0.07, RITES: 0.2}  # the same currency has a different value in each economy


def snapshot(league):
    at = NOW.isoformat()
    return {"schema_version": 1, "league": league, "source": "poe.ninja", "fetched_at": at,
            "exalted_per_divine": 400.0 if league == ALDUR else 100.0,
            "quotes": {"a": {"item_id": "exchange:chaos", "value_divine": CHAOS[league], "fetched_at": at}},
            "categories": {"Currency": {"fetched_at": at, "quotes": 1}}}


def write_catalog(cache, league=ALDUR):
    """Bundled catalog: one league only, with already expired quotes (like the repository's)."""
    cache.mkdir(parents=True, exist_ok=True)
    old = (NOW - timedelta(days=30)).isoformat()
    (cache / "catalog.json").write_text(json.dumps({
        "snapshot": {"league": league, "fetched_at": old, "exalted_per_divine": 500.0, "source": "poe.ninja"},
        "items": [{"id": "chaos", "name": "Chaos Orb", "category": "Currency", "icon_path": "icons/c.png",
                   "value_divine": 0.13, "price_updated_at": old},
                  {"id": "junk", "name": "Junk Rune", "category": "Runes", "icon_path": "icons/j.png",
                   "value_divine": 0.0, "price_updated_at": old}],
    }), encoding="utf-8")
    return cache


class Response(io.BytesIO):
    def __init__(self, body):
        super().__init__(json.dumps(body).encode())
        self.headers = {"ETag": '"v1"'}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Server:
    """Fake quote server: one snapshot per league and an index of its leagues."""

    def __init__(self, leagues=(RITES, ALDUR)):
        self.leagues = list(leagues)
        self.asked: list[str] = []

    def __call__(self, request, timeout):
        self.asked.append(request.full_url)
        if request.full_url.endswith("/leagues.json"):
            return Response({"schema_version": 1, "source": "poe.ninja", "leagues": [
                {"id": league, "name": league, "fetched_at": NOW.isoformat(), "quotes": 1} for league in self.leagues]})
        league = next((name for name in self.leagues if name.replace(" ", "+") in request.full_url), None)
        if league is None:
            raise HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO())
        return Response(snapshot(league))


class _Costs:
    @staticmethod
    def entry_cost():
        return None


class LeagueEngine(CommandsMixin, SessionsMixin, QualityMixin, ReceiptMixin, LeagueMixin):
    """The league-related parts of `Engine`, with a database, catalog on disk, and real feed clients."""

    def __init__(self, tmp_path, env_league="", listed=True):
        self.store = RunStore(tmp_path / "truediv.db")
        self.log_path = tmp_path / "truediv.log"
        self.emitted, self.logs = [], []
        cache = write_catalog(tmp_path / "cache")
        self.feed = PriceFeedClient(URL, None, cache)
        self.index = LeagueIndexClient(URL, cache)
        if listed:
            self.index.fetch()
        self.price_feed = self.feed
        self._open_league(cache, self.feed, self.index, env_league)
        self.costs = _Costs()
        self.stats = StatsDesk(self.store)
        self.payloads = Payloads(self.catalog)
        self.quality = QualityStore(self.store.db)
        self.community = CommunityDesk(self.store, None, lambda: self.catalog.snapshot().league)
        self.ranges = QuoteRanges()
        self.book = QuoteBook(self.catalog, ranges=self.ranges.describe)
        self.book.attach(self.community.pricing)
        self.prices = PriceCycle(self.catalog, self.ranges, self.community, self.feed, None, None,
                                 lambda text, **_: self.logs.append(text), self.book.set_feed,
                                 manual=ManualRefresh({"ninja": self.feed}, lambda: 0.0, lambda target: target()))
        self.tracker = RunTracker(self.costs.entry_cost, self._league_tag)
        self._league_tick()  # the index thread's downloaded list arrives through the loop
        self.history = HistoryCache(self.store, lambda record: self._with_quality(self.payloads.record(record)),
                                    lambda: (self.prices.version, self.quality.version))
        self.commands = queue.Queue()
        self.clock = T0
        self._open_sessions()

    def emit(self, message):
        self.emitted.append(message)

    def log(self, message, *, show=True):
        self.logs.append(message)

    def publish(self, *, force=False):
        pass

    def _persist(self):
        for run in self.tracker.runs[-2:]:
            self.store.save(run, self.session_id)

    def send(self, **message):
        self.emitted.clear()
        self.commands.put(message)
        assert self._handle_commands() is False
        return self.emitted

    def download(self):
        """One loop iteration: download the current league and activate its quotes (outside a map)."""
        self.feed.fetch()
        self.prices.tick(in_map=False)

    def read(self, **quantities):
        """Full inventory read in the Hideout, with current prices and provenance."""
        inventory = {key: Stack(qty, self.catalog.get(key).value_divine) for key, qty in quantities.items()}
        return self.tracker.snapshot(self.community.pricing.reprice(inventory), self.clock)

    def play(self, seed, before, after, area="MapIceCave"):
        """Read the baseline, enter the map, return, and read the return."""
        self.read(**before)
        self.enter(seed, area)
        loot = self.leave(**after)
        self._persist()
        return loot

    def enter(self, seed, area="MapIceCave"):
        self.clock += timedelta(minutes=1)
        self.tracker.feed(AreaGenerated(self.clock, area, seed))
        self.tracker.feed(AreaLoaded(self.clock, area, seed))

    def leave(self, **after):
        self.clock += timedelta(minutes=5)
        self.tracker.feed(AreaGenerated(self.clock, HIDEOUT, 1))
        self.tracker.feed(AreaLoaded(self.clock, HIDEOUT, 1))
        return self.read(**after)

    def rows(self, columns):
        return self.store.db.execute(f"SELECT {columns} FROM runs ORDER BY started_at").fetchall()


def serve(monkeypatch):
    """Replace the network with the fake server (each test module wraps it in a fixture)."""
    found = Server()
    monkeypatch.setattr(feed_http, "urlopen", found)
    return found


@pytest.fixture
def server(monkeypatch):
    return serve(monkeypatch)


def seed_legacy_cache(cache, league):
    """Snapshot left by the old automatic mode: `/prices.json` with no league in the request, using the server's choice."""
    path = cache / ".cache" / f"feed-{sha256((URL + '/prices.json').encode()).hexdigest()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"etag": None, "payload": snapshot(league)}), encoding="utf-8")


# Selection
def test_first_open_shows_the_league_in_use_and_asks_for_confirmation(tmp_path, server):
    """L8: players in Aldur received Forbidden Rites from automatic mode without any warning. Now the app
    continues using the same league, visibly labeled as unconfirmed."""
    seed_legacy_cache(write_catalog(tmp_path / "cache"), RITES)
    engine = LeagueEngine(tmp_path)
    state = engine._league_state()
    assert (state["id"], state["name"], state["confirmed"], state["chosen_by"]) == (RITES, RITES, False, None)
    assert [row["id"] for row in state["available"]] == [RITES, ALDUR] and state["listed"] is True
    assert engine.feed.league == RITES and engine.catalog.snapshot().league == RITES
    assert not any("prices.json?" not in url and "prices.json" in url for url in server.asked)  # always with the league

    again = LeagueEngine(tmp_path)  # reopening changes nothing: still the same league, still unconfirmed
    assert again.league.choice.id == RITES and not again.league.choice.confirmed


def test_upgrade_keeps_the_quotes_the_app_was_using_until_the_first_download(tmp_path, monkeypatch):
    """First startup after W7, offline: quotes left in cache by automatic mode stay valid (they are from the active
    league), and everything is marked as unconfirmed league."""
    def offline(request, timeout):
        raise OSError("sem rede")

    monkeypatch.setattr(feed_http, "urlopen", offline)
    seed_legacy_cache(write_catalog(tmp_path / "cache"), RITES)
    engine = LeagueEngine(tmp_path, listed=False)
    assert engine.league.tag() == (RITES, False)
    assert engine.catalog.get("chaos").value_divine == CHAOS[RITES] and engine.prices.status()["league"] == RITES
    engine.play(1, {"chaos": 1}, {"chaos": 3})
    assert engine.rows("league, league_confirmed") == [(RITES, 0)]
    assert engine.tracker.runs[0].loot["chaos"].lots[0].unit == CHAOS[RITES]
    # If the player says they play another league, Rites quotes are dropped immediately. Only the bundled Aldur
    # catalog is available and its quotes have expired: the item is unpriced and the displayed date is the catalog's.
    engine.league.set_available([{"id": ALDUR, "name": ALDUR, "fetched_at": None}], T0)
    engine.send(cmd="league_set", league=ALDUR)
    assert engine.catalog.quote("chaos").value is None and engine.catalog.snapshot().league == ALDUR
    assert engine.prices.status()["ninja_at"] < (NOW - timedelta(days=29)).isoformat()


def unconfirmed(tmp_path, league=ALDUR, **options):
    """Engine for an existing user: the old automatic mode's league is active but unconfirmed."""
    seed_legacy_cache(write_catalog(tmp_path / "cache"), league)
    return LeagueEngine(tmp_path, **options)


def test_prices_of_the_league_in_use_come_with_the_date_of_each_category(tmp_path, server):
    engine = unconfirmed(tmp_path)
    assert engine.league.tag() == (ALDUR, False)
    engine.download()
    assert engine.prices.status()["loaded"] and engine.prices.status()["league"] == ALDUR
    assert engine.prices.status()["categories"] == [
        {"category": "Currency", "fetched_at": NOW.isoformat(), "quotes": 1}]


def test_player_choice_is_saved_and_wins_over_the_environment(tmp_path, server):
    engine = LeagueEngine(tmp_path, env_league=RITES)
    assert (engine.league.choice.id, engine.league.choice.chosen_by, engine.league.choice.confirmed) == (RITES, BY_ENV, True)
    [notice] = engine.send(cmd="league_set", league=ALDUR)
    assert notice["type"] == "notice" and ALDUR in notice["message"]
    reopened = LeagueEngine(tmp_path, env_league=RITES)
    assert (reopened.league.choice.id, reopened.league.choice.chosen_by) == (ALDUR, BY_PLAYER)
    assert reopened.league.choice.chosen_at is not None
    assert LeagueEngine(tmp_path / "other", env_league="auto").league.choice.chosen_by is None  # "auto" is no league


@pytest.mark.parametrize("league", ["Liga Inventada", "auto", "", None, 7, "x" * 200])
def test_only_a_listed_league_can_be_chosen(tmp_path, server, league):
    engine = unconfirmed(tmp_path)
    [error] = engine.send(cmd="league_set", league=league)
    assert error["type"] == "error" and engine.league.tag() == (ALDUR, False)
    assert engine.store.setting("league_chosen_by") is None


def test_without_the_server_list_nothing_can_be_chosen_nor_confirmed(tmp_path, monkeypatch):
    """Confirming without a list only cleared the badge. Nobody knows whether the current league still exists."""
    def offline(request, timeout):
        raise OSError("sem rede")

    monkeypatch.setattr(feed_http, "urlopen", offline)
    engine = unconfirmed(tmp_path, listed=False)
    assert engine._league_state()["available"] == [] and engine._league_state()["listed"] is None
    for league in (RITES, ALDUR):
        [error] = engine.send(cmd="league_set", league=league)
        assert error["type"] == "error" and "lista de ligas" in error["message"].lower()
    assert engine.league.tag() == (ALDUR, False) and engine.store.setting("league_chosen_by") is None


def test_league_desk_never_guesses(tmp_path):
    store = RunStore(tmp_path / "t.db")
    desk = LeagueDesk(store)  # no catalog, cache, or variable: no league
    assert desk.tag() == (None, False) and desk.state()["id"] is None
    with pytest.raises(LeagueError):
        desk.choose("Qualquer", T0)
    desk.set_available([{"id": ALDUR, "name": "Aldur", "fetched_at": None}], T0)
    assert desk.choose(ALDUR, T0).confirmed and desk.state()["name"] == "Aldur"
    assert desk.scope(None) == ALDUR and desk.scope("unknown") is None and desk.scope(RITES) == RITES
    assert desk.scope("all") == "all"  # there is no "all leagues": it would just be a league with that name
    # An environment variable that is not a league name does not become the active league, and the engine log says so.
    assert [LeagueDesk(store, value).ignored_env for value in ("", " auto ", "x" * 200, RITES)] == [False, False, True, False]
    assert LeagueDesk(store, "x" * 200).choice.id == ALDUR


# Maps and session
def test_each_map_and_the_session_record_the_league_and_whether_it_was_confirmed(tmp_path, server):
    engine = unconfirmed(tmp_path)
    engine.download()
    assert engine.sessions.get(engine.session_id)["league"] == ALDUR
    engine.play(1, {"chaos": 10}, {"chaos": 14})  # before the player confirms
    engine.play(2, {"chaos": 14}, {"chaos": 20})  # same; map 1 closed when this one started
    engine.send(cmd="league_set", league=ALDUR)  # confirm with map 2 still open in the Hideout
    engine.play(3, {"chaos": 20}, {"chaos": 21})
    assert engine.rows("league, league_confirmed") == [(ALDUR, 0), (ALDUR, 1), (ALDUR, 1)]
    first, second, _ = [engine._with_quality(engine.payloads.run(run, 0.0, False)) for run in engine.tracker.runs]
    assert (first["league"], first["league_confirmed"]) == (ALDUR, False)
    # Profit in an unconfirmed league does not show as firm: prices could belong to another economy.
    assert [r["code"] for r in first["confidence"]["reasons"]] == ["league_unconfirmed", "range_unknown"]
    assert [r["code"] for r in second["confidence"]["reasons"]] == ["range_unknown"]
    assert first["confidence"]["level"] == second["confidence"]["level"] == "approx"
    assert engine._runs_confidence(engine.tracker.runs)["reasons"] == [
        {"code": "league_unconfirmed", "count": 1}, {"code": "range_unknown", "count": 3},
    ]


def test_confirming_covers_the_open_map_and_only_on_request_the_earlier_ones(tmp_path, server):
    engine = unconfirmed(tmp_path)
    engine.download()
    engine.play(1, {"chaos": 10}, {"chaos": 14})
    engine.read(chaos=14)
    engine.enter(2)  # map open, still unconfirmed
    engine.send(cmd="league_set", league=ALDUR)
    assert engine.rows("league_confirmed") == [(0,), (1,)]  # closed map stays as saved
    engine.send(cmd="league_set", league=ALDUR, include_session=True)  # the player says it applies to the session
    assert engine.rows("league_confirmed") == [(1,), (1,)]
    assert engine.tracker.current is not None and engine.tracker.location is Location.MAP  # confirming closes nothing


def test_league_changed_in_the_middle_of_the_session(tmp_path, server):
    """Changing league changes economy and character. The open map closes, the prior grid read cannot become
    the baseline, no previous-league quotes remain active, and each map keeps the league it was run in."""
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.play(1, {"chaos": 10}, {"chaos": 20})  # 10 chaos at 0.07
    engine.read(chaos=20)
    engine.enter(2)
    engine.leave(chaos=25)  # return read: 5 chaos; map 2 stays open in the Hideout
    engine.enter(2)  # re-entry, and the player changes league while the map is open

    [notice] = engine.send(cmd="league_set", league=RITES)
    assert notice["type"] == "notice" and "sessão nova" in notice["message"]
    assert engine.league.tag() == (RITES, True) and engine.feed.league == RITES
    # Nothing from the previous league remains valid, even briefly. Without a Rites snapshot yet, everything is unpriced.
    assert engine.catalog.get("chaos").value_divine == 0.0 and engine.catalog.quote("chaos").value is None
    assert engine.prices.status()["loaded"] is False and engine.prices.status()["league"] == RITES
    assert engine.tracker.current is None and engine.tracker.last_inventory is None
    closed = engine.tracker.runs[1]
    assert closed.ended_at is not None and closed.missing_segments == 1  # the entry without a return is flagged
    assert closed.loot["chaos"].quantity == 5 and closed.league == ALDUR

    assert engine.leave(chaos=3) is None  # return to Hideout: unpriced read becomes the baseline rather than loot
    assert engine.tracker.last_inventory["chaos"].unpriced == 3
    engine.prices.tick(in_map=False)  # the download triggered by the switch is applied outside the map
    assert engine.catalog.get("chaos").value_divine == CHAOS[RITES]
    engine.enter(3)
    loot = engine.leave(chaos=8)
    engine._persist()
    assert loot["chaos"].quantity == 5 and loot["chaos"].lots[0].unit == CHAOS[RITES]
    assert loot["chaos"].lots[0].rate == 100.0  # the Ex/Div rate is from Rites

    assert engine.rows("league, league_confirmed") == [(ALDUR, 1), (ALDUR, 1), (RITES, 1)]
    quotes = [json.loads(row[0])["chaos"][0] for row in engine.rows("quotes_json")]
    assert [(quote["u"], quote["r"]) for quote in quotes] == [(0.07, 400.0), (0.07, 400.0), (0.2, 100.0)]
    # The session began in Aldur and now has maps from both leagues. State and list say so.
    assert engine._league_state()["session"] == [{"league": ALDUR, "maps": 2}, {"league": RITES, "maps": 1}]
    meta = engine.sessions.get(engine.session_id)
    assert meta["league"] == ALDUR and meta["leagues"] == [{"league": ALDUR, "maps": 2}, {"league": RITES, "maps": 1}]


def test_download_of_the_previous_league_never_enters_after_the_change(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.feed.fetch()  # Aldur download in the queue
    stale = engine.feed.take()
    engine.send(cmd="league_set", league=RITES)
    fresh = engine.feed.take()  # the Rites download triggered by switching
    engine.feed.updates.put(stale)  # a thread delivers the Aldur download after the switch
    engine.prices.tick(in_map=False)
    assert engine.catalog.snapshot().league == RITES and engine.catalog.quote("chaos").value is None
    engine.feed.updates.put(fresh)
    engine.prices.tick(in_map=False)
    assert engine.catalog.get("chaos").value_divine == CHAOS[RITES]


def test_changing_league_before_any_map_moves_the_empty_session_to_it(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    [notice] = engine.send(cmd="league_set", league=RITES)
    assert "sessão nova" not in notice["message"]
    assert engine.sessions.get(engine.session_id)["league"] == RITES
    engine.send(cmd="session_new")
    assert engine.sessions.get(engine.session_id)["league"] == RITES


def test_coming_back_to_a_league_uses_its_cached_snapshot_at_once(tmp_path, server):
    engine = LeagueEngine(tmp_path)
    engine.send(cmd="league_set", league=ALDUR)
    engine.download()
    engine.send(cmd="league_set", league=RITES)
    engine.prices.tick(in_map=False)
    server.leagues = []  # server down
    engine.send(cmd="league_set", league=ALDUR)
    assert engine.catalog.get("chaos").value_divine == CHAOS[ALDUR]  # from Aldur's disk cache
    assert engine.prices.status()["loaded"]
