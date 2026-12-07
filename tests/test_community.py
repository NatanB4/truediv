from datetime import UTC, datetime, timedelta
import io
import json
from urllib.error import HTTPError, URLError
import uuid

import pytest

from truediv import community, feed_http
from truediv.community import (CommunityDesk, CommunityPriceClient, Pricing, VoteError, build_vote, install_id,
                               parse_quotes, server_ids, vote_message)
from truediv.payloads import Payloads
from truediv.quotes import stamped
from truediv.runs import Stack
from truediv.store import RunStore

URL = "https://feed.example.com"
LEAGUE = "Runes of Aldur"


def prices(items=None, league=LEAGUE):
    return {"league": league, "updated_at": datetime.now(UTC).isoformat(), "items": items if items is not None else {
        "exchange:divine": {"community_divine": 1.0, "votes": 9, "low": 0.9, "high": 1.1, "ninja_divine": 1.0,
                   "clamped": False, "only_source": False},
        "exchange:chaos": {"community_divine": 0.12, "votes": 12, "low": 0.1, "high": 0.13, "ninja_divine": 0.1,
                  "clamped": True, "only_source": False},
        "unique:inscribed-ultimatum": {"community_divine": 3.0, "votes": 8, "networks": 8, "low": 2.0, "high": 4.0,
                                       "ninja_divine": None, "clamped": False, "only_source": True},
        "broken": {"community_divine": -1, "votes": 3},
    }}


NAMES = {"unique:inscribed-ultimatum": "Inscribed Ultimatum", "unique:other": "Other"}


def pricing(mode):
    result = Pricing(mode, lambda: NAMES)
    result.set_quotes(parse_quotes(prices()))
    return result


INVENTORY = {"chaos": Stack(10, 0.1), "unique:Inscribed Ultimatum": Stack(1, 0.0), "exalted": Stack(2, 0.002)}


def test_ninja_mode_keeps_every_value_but_shows_both_quotes():
    chosen = pricing("ninja")
    repriced = chosen.reprice(INVENTORY)
    assert {k: s.value_divine_unit for k, s in repriced.items()} == {k: s.value_divine_unit for k, s in INVENTORY.items()}
    assert chosen.describe("chaos", 0.1) == {"source": "ninja", "ninja_divine": 0.1, "community_divine": 0.12,
                                             "votes": 12}
    assert chosen.describe("unique:Inscribed Ultimatum", 0.0)["source"] == "ninja"


def test_community_mode_uses_community_value_and_falls_back_to_ninja():
    chosen = pricing("community")
    repriced = chosen.reprice(INVENTORY)
    assert repriced["chaos"] == Stack(10, 0.12)
    assert repriced["exalted"] == Stack(2, 0.002)  # no vote: poe.ninja
    assert chosen.describe("chaos", 0.12) == {"source": "community", "ninja_divine": 0.1, "community_divine": 0.12,
                                              "votes": 12}
    assert chosen.describe("exalted", 0.002)["source"] == "ninja"


def test_item_without_ninja_uses_community_only_when_marked():
    chosen = pricing("community")
    repriced = chosen.reprice(INVENTORY)
    assert repriced["unique:Inscribed Ultimatum"] == Stack(1, 3.0)
    assert chosen.describe("unique:Inscribed Ultimatum", 3.0) == {
        "source": "community_only", "ninja_divine": None, "community_divine": 3.0, "votes": 8}
    unmarked = Pricing("community")
    unmarked.set_quotes(parse_quotes(prices({"exchange:x": {"community_divine": 2.0, "votes": 4, "ninja_divine": None,
                                                 "only_source": False}})))
    assert unmarked.choose("x", 0.0) == (0.0, "ninja")


def quoted(row):
    result = Pricing("community", lambda: NAMES)
    result.set_quotes(parse_quotes(prices({"exchange:chaos": row, "unique:inscribed-ultimatum": row})))
    return result


def test_community_value_never_leaves_band_around_local_official_quote():
    """The guard applies locally, even with an old server (no range) or an anchor different from ours."""
    high = quoted({"community_divine": 5.0, "votes": 40, "ninja_divine": None, "clamped": False,
                   "only_source": False})
    value, source = high.choose("chaos", 0.1)
    assert source == "community" and value == pytest.approx(0.1 * community.BAND)
    low = quoted({"community_divine": 0.0001, "votes": 40, "ninja_divine": 0.1, "clamped": False,
                  "only_source": False})
    assert low.choose("chaos", 0.1)[0] == pytest.approx(0.1 / community.BAND)
    assert high.reprice({"chaos": Stack(10, 0.1)})["chaos"].value_divine_unit == pytest.approx(0.15)


def test_only_source_needs_server_quorum_field():
    row = {"community_divine": 50_000.0, "votes": 40, "ninja_divine": None, "clamped": False, "only_source": True}
    assert quoted(row).choose("unique:Inscribed Ultimatum", 0.0) == (0.0, "ninja")  # server predating F7
    few = {**row, "community_divine": 3.0, "networks": community.ONLY_SOURCE_MIN_VOICES - 1}
    assert quoted(few).choose("unique:Inscribed Ultimatum", 0.0) == (0.0, "ninja")
    enough = {**few, "networks": community.ONLY_SOURCE_MIN_VOICES}
    assert quoted(enough).choose("unique:Inscribed Ultimatum", 0.0) == (3.0, "community_only")


def test_divine_is_never_repriced_nor_voted():
    chosen = Pricing("community")
    chosen.set_quotes(parse_quotes(prices({"exchange:divine": {"community_divine": 2.0, "votes": 50,
                                                               "ninja_divine": 1.0, "only_source": False}})))
    assert chosen.choose("divine", 1.0) == (1.0, "ninja")
    with pytest.raises(VoteError, match="Divine"):
        build_vote(str(uuid.uuid4()), LEAGUE, "exchange:divine", 2.0, "sold")


def test_malformed_entries_are_dropped():
    assert set(parse_quotes(prices())) == {"exchange:divine", "exchange:chaos", "unique:inscribed-ultimatum"}
    assert parse_quotes(prices({"a": {"community_divine": True, "votes": 1}, "b": {"community_divine": 1,
                                                                                  "votes": "3"}})) == {}


def test_app_keys_map_to_server_ids():
    names = {"unique:b": "Kaom", "unique:a": "Kaom", "tablets:x": "Kaom", "unique:z": "Other"}
    assert server_ids("chaos", names) == ["exchange:chaos"]
    assert server_ids("exchange:oisins-oath", names) == ["exchange:oisins-oath"]
    assert server_ids("unique:Kaom", names) == ["unique:a", "unique:b", "tablets:x"]
    assert server_ids("unique:Unknown", names) == []


def test_payload_rows_expose_used_value_and_source():
    """The line's source is the one saved with the stack (the `reprice` stamp). Both quotes are current."""
    chosen = pricing("community")
    at = "2026-11-27T12:00:00+00:00"
    chosen.stamp = lambda key, quantity, ninja, value, source: stamped(quantity, value, source, at, 400.0, ninja=ninja)
    payloads = Payloads(type("Empty", (), {"get": lambda self, key: None})())
    payloads.quote = chosen.describe
    row = payloads.items(chosen.reprice({"chaos": Stack(10, 0.1)}))[0]
    assert row["unit"] == 0.12 and row["total"] == pytest.approx(1.2)
    assert (row["source"], row["ninja_divine"], row["community_divine"], row["votes"]) == ("community", 0.1, 0.12, 12)
    assert row["quotes"] == [{"quantity": 10, "unit": 0.12, "source": "community", "quoted_at": at, "rate": 400.0,
                              "ninja": 0.1, "firm": True}]
    # Stack predating provenance tracking: its source is not inferred from today's pricing mode.
    old = payloads.items({"chaos": Stack(10, 0.2)})[0]
    assert (old["source"], old["recorded"], old["unit"]) == (None, False, 0.2)


class Response:
    def __init__(self, body: bytes, etag: str):
        self.body, self.headers = body, {"ETag": etag}

    def read(self, _limit):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def catalog_response():
    ids = ("exchange:chaos", "unique:inscribed-ultimatum")
    return Response(json.dumps({"schema_version": 1, "items": {key: {"id": key} for key in ids}}).encode(), '"items"')


@pytest.mark.parametrize("only_divine", [False, True])
def test_community_download_drops_bad_rows_and_refuses_an_all_bad_update(tmp_path, monkeypatch, caplog, only_divine):
    good = {"community_divine": 2.0, "votes": 40}
    items = {"exchange:chaos": good, "unique:inscribed-ultimatum": {**good, "community_divine": float("inf")},
             "exchange:unknown": good}

    etag = '"votes"'

    def answer(request, timeout):
        if request.full_url == URL + "/catalog.json":
            return catalog_response()
        return Response(json.dumps(prices(items)).encode(), etag)

    monkeypatch.setattr(feed_http, "urlopen", answer)
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    assert client.fetch() == "updated"
    assert client.take()["items"] == {"exchange:chaos": good}
    assert "unique:inscribed-ultimatum" in caplog.text and "exchange:unknown" in caplog.text
    saved = client.path.read_bytes()
    del items["exchange:chaos"]
    if only_divine:
        items["exchange:divine"] = {"community_divine": 1.0, "votes": 40}
    etag = '"rejected"'
    assert client.fetch() == "failed" and client.take() is None
    assert client.etag == '"votes"' and client.path.read_bytes() == saved
    assert client.cached()["items"] == {"exchange:chaos": good}


def test_client_caches_with_etag_and_revalidates(tmp_path, monkeypatch):
    seen = []

    def fake(request, timeout):
        if request.full_url == URL + "/catalog.json":
            return catalog_response()
        seen.append((request.full_url, request.headers.get("If-none-match"), timeout))
        if len(seen) == 2:
            raise HTTPError(request.full_url, 304, "Not Modified", {}, io.BytesIO())
        return Response(json.dumps(prices()).encode(), '"c1"')

    monkeypatch.setattr(feed_http, "urlopen", fake)
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    assert client.sync()["league"] == LEAGUE
    assert client.sync() is None
    assert seen[0][0] == f"{URL}/community/v1/prices.json?league=Runes+of+Aldur"
    assert seen[1][1] == '"c1"' and seen[0][2] == feed_http.TIMEOUT
    reopened = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    assert reopened.cached()["league"] == LEAGUE and reopened.etag == '"c1"'


def test_client_rejects_other_league_and_waits_for_known_league(tmp_path, monkeypatch):
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: Response(
        json.dumps(prices(league="Standard")).encode(), '"x"'))
    with pytest.raises(ValueError):
        CommunityPriceClient(URL, tmp_path, lambda: LEAGUE).sync()
    assert CommunityPriceClient(URL, tmp_path, lambda: "auto").sync() is None


def test_offline_keeps_ninja_values(tmp_path, monkeypatch):
    def offline(request, timeout):
        raise URLError("sem rede")

    monkeypatch.setattr(feed_http, "urlopen", offline)
    store = RunStore(tmp_path / "t.db")
    store.set_setting("price_source", "community")
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    client.stop.set()
    client._run()  # one loop iteration: only log, do not raise
    desk = CommunityDesk(store, client, lambda: LEAGUE)
    assert desk.mode == "community" and not desk.refresh()
    assert desk.pricing.reprice({"chaos": Stack(1, 0.1)}) == {"chaos": Stack(1, 0.1)}
    store.close()


def test_mode_is_persisted_and_validated(tmp_path):
    store = RunStore(tmp_path / "t.db")
    desk = CommunityDesk(store, None, lambda: LEAGUE)
    assert desk.mode == "ninja"
    assert desk.handle("price_source", {"value": "nope"})["type"] == "error"
    assert desk.handle("price_source", {"value": "community"})["type"] == "notice"
    assert CommunityDesk(store, None, lambda: LEAGUE).mode == "community"
    store.close()


def test_install_id_is_random_v4_created_once(tmp_path):
    store = RunStore(tmp_path / "t.db")
    first = install_id(store)
    assert uuid.UUID(first).version == 4 and install_id(store) == first
    store.set_setting("install_id", "not-a-uuid")
    assert install_id(store) != first and uuid.UUID(install_id(store)).version == 4
    other = RunStore(tmp_path / "other.db")
    assert install_id(other) != install_id(store)
    store.close()
    other.close()


@pytest.mark.parametrize(("item", "price", "kind"), [
    ("", 1.0, "sold"), ("x" * 201, 1.0, "sold"), ("chaos", 0, "sold"), ("chaos", -2, "sold"),
    ("chaos", float("nan"), "sold"), ("chaos", True, "sold"), ("chaos", "1", "sold"), ("chaos", 100_001, "sold"),
    ("chaos", 1.0, "buy"),
])
def test_vote_is_validated_before_sending(item, price, kind):
    with pytest.raises(VoteError):
        build_vote(str(uuid.uuid4()), LEAGUE, item, price, kind)


def test_vote_body_has_no_personal_data():
    install = str(uuid.uuid4())
    assert build_vote(install, LEAGUE, "chaos", 0.25, "estimate") == {
        "install_id": install, "league": LEAGUE, "item_id": "chaos", "price_divine": 0.25, "kind": "estimate"}
    with pytest.raises(VoteError):
        build_vote(install, "auto", "chaos", 1.0, "sold")


def test_vote_messages():
    assert vote_message(202, {}) == (True, "Sugestão enviada. Obrigado!")
    assert vote_message(429, {"Retry-After": "90"}) == (False, "Muitas sugestões agora. Tente em 2 min.")
    assert vote_message(429, {})[1] == "Muitas sugestões agora. Tente mais tarde."
    assert vote_message(400, {})[0] is False
    assert vote_message(503, {}) == (False, "Preço comunitário indisponível no momento. Tente mais tarde.")


def test_desk_sends_vote_in_background_and_reports(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "t.db")
    sent = []

    def post(url, body):
        sent.append((url, body))
        return 429, {"Retry-After": "30"}

    class Inline:  # run the thread immediately to make the test deterministic
        def __init__(self, target, args, **_):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(community, "Thread", Inline)
    desk = CommunityDesk(store, CommunityPriceClient(URL, tmp_path, lambda: LEAGUE), lambda: LEAGUE, lambda: NAMES, post)
    assert desk.handle("suggest_price", {"item_id": "unique:Unknown", "price": 1, "kind": "sold"})["ok"] is False
    assert desk.handle("suggest_price", {"item_id": "chaos", "price": 0, "kind": "sold"})["ok"] is False
    assert not sent
    desk.handle("suggest_price", {"item_id": "chaos", "price": 0.3, "kind": "sold"})
    assert sent[0][0] == f"{URL}/community/v1/votes" and sent[0][1]["install_id"] == install_id(store)
    assert sent[0][1]["item_id"] == "exchange:chaos" and set(sent[0][1]) == {
        "install_id", "league", "item_id", "price_divine", "kind"}
    assert desk.drain() == [{
        "type": "vote_result", "item_id": "chaos", "ok": False,
        "code": "engine.community.rate_limited_wait", "params": {"minutes": 1},
        "message": "Muitas sugestões agora. Tente em 1 min."
    }]

    def offline(url, body):
        raise OSError("sem rede")

    desk.post = offline
    desk.handle("suggest_price", {"item_id": "chaos", "price": 0.3, "kind": "sold"})
    assert desk.drain()[0]["message"] == "Sem conexão com o servidor. Tente mais tarde."
    store.close()


@pytest.mark.parametrize("status", [404, 503])
def test_disabled_or_unknown_league_is_quiet(tmp_path, monkeypatch, caplog, status):
    def refuse(request, timeout):
        raise HTTPError(request.full_url, status, "x", {}, io.BytesIO(b'{"error": "x"}'))

    monkeypatch.setattr(feed_http, "urlopen", refuse)
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    client.stop.set()
    with caplog.at_level("INFO"):
        client._run()
    assert client.take() is None
    assert all(record.levelname == "INFO" for record in caplog.records)


# The league can change during download. Nothing from the previous league is applied, from memory or disk.
OTHER = "Forbidden Rites"


def test_download_of_the_previous_league_never_enters_the_desk(tmp_path, monkeypatch):
    """The previous league's payload stayed queued and determined prices for the new league on the next loop iteration."""
    league = [LEAGUE]
    monkeypatch.setattr(feed_http, "urlopen", lambda request, timeout: Response(
        json.dumps(prices(league=LEAGUE if "Aldur" in request.full_url else OTHER)).encode(), '"e"'))
    store = RunStore(tmp_path / "t.db")
    client = CommunityPriceClient(URL, tmp_path, lambda: league[0])
    desk = CommunityDesk(store, client, lambda: league[0])
    assert client.fetch() == "updated"  # arrived in the map: wait in the queue
    league[0] = OTHER
    desk.reload()
    assert not desk.refresh() and desk.pricing.quotes == {} and desk.updated_at is None
    assert client.fetch() == "updated" and desk.refresh() and desk.pricing.quotes and desk.updated_at
    league[0] = LEAGUE
    desk.reload()  # on return: the on-disk cache for the league itself
    assert client.cached()["league"] == LEAGUE and desk.pricing.quotes
    store.close()


def test_league_changed_during_the_download_is_checked_against_the_one_asked(tmp_path, monkeypatch):
    league = [LEAGUE]

    def slow(request, timeout):
        league[0] = OTHER  # the player switches while the response is in flight
        return Response(json.dumps(prices(league=LEAGUE)).encode(), '"aldur"')

    monkeypatch.setattr(feed_http, "urlopen", slow)
    client = CommunityPriceClient(URL, tmp_path, lambda: league[0])
    assert client.sync()["league"] == LEAGUE
    assert client.cached() is None  # saved in the requested league's file, not the new league's file
    league[0] = LEAGUE
    assert client.cached()["league"] == LEAGUE

    def crossed(request, timeout):  # new league's response to the old league's request: rejected
        league[0] = OTHER
        return Response(json.dumps(prices(league=OTHER)).encode(), '"rites"')

    monkeypatch.setattr(feed_http, "urlopen", crossed)
    with pytest.raises(ValueError):
        client.sync()
    assert client.cached() is None
    league[0] = LEAGUE
    assert client.cached()["league"] == LEAGUE


def test_desk_dates_the_quotes_and_drops_absurd_values(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "t.db")
    client = CommunityPriceClient(URL, tmp_path, lambda: LEAGUE)
    rows = {"exchange:a": {"community_divine": 1e300, "votes": 40, "only_source": True, "networks": 40},
            "exchange:b": {"community_divine": 2.0, "votes": 40, "only_source": True, "networks": 40}}
    old = {**prices(rows), "updated_at": (datetime.now(UTC) - timedelta(days=15)).isoformat()}
    store.set_setting("price_source", "community")
    client.updates.put(old)
    desk = CommunityDesk(store, client, lambda: LEAGUE)
    assert desk.refresh() and set(desk.pricing.quotes) == {"exchange:b"}
    assert desk.pricing.expired and desk.pricing.choose("b", 0.0) == (0.0, "ninja")  # 15 days old: does not determine the price
    client.updates.put({**old, "updated_at": datetime.now(UTC).isoformat()})
    assert desk.refresh() and not desk.pricing.expired and desk.pricing.choose("b", 0.0) == (2.0, "community_only")
    store.close()


def test_etag_of_one_league_is_never_sent_for_the_other(tmp_path, monkeypatch):
    league, sent = [LEAGUE], []

    def answer(request, timeout):
        if request.full_url == URL + "/catalog.json":
            return catalog_response()
        name = LEAGUE if "Aldur" in request.full_url else OTHER
        sent.append((name, request.headers.get("If-none-match")))
        return Response(json.dumps(prices(league=name)).encode(), f'"{name}"')

    monkeypatch.setattr(feed_http, "urlopen", answer)
    client = CommunityPriceClient(URL, tmp_path, lambda: league[0])
    for name in (LEAGUE, OTHER, OTHER, LEAGUE, LEAGUE):
        league[0] = name
        client.sync()
    assert sent == [(LEAGUE, None), (OTHER, None), (OTHER, f'"{OTHER}"'), (LEAGUE, None), (LEAGUE, f'"{LEAGUE}"')]

    def switched(request, timeout):  # the league changes (and the other cache opens) while the response is in flight
        league[0] = OTHER
        client.cached()
        return answer(request, timeout)

    monkeypatch.setattr(feed_http, "urlopen", switched)
    league[0] = LEAGUE
    client.sync()
    assert client.etag == f'"{OTHER}"'  # the current league's cache, not the late response's cache
