"""Steam playtest fetching, verification, formatting, boards, and fallback."""

import json
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.adopt import match_message
from deals_bot.cli import run
from deals_bot.collect import STEAM_PLAYTESTS, ScanResult
from deals_bot.config import Config
from deals_bot.errors import DealsError, HttpError
from deals_bot.expiry import deal_has_ended
from deals_bot.format import (
    BANNER_PLAYTESTS_URL,
    NOTHING_ON_OFFER,
    PLAYTESTS_VIEW_ALL,
    STEAM_COLOR,
    board_payload,
    playtest_headline,
    playtest_metadata_line,
    store_heading,
)
from deals_bot.sources.playtests import (
    JOIN_PLAYTEST,
    NO_END_DATE,
    REQUEST_ACCESS,
    fetch_steam_playtests,
    looks_adult,
    parse_access_type,
    parse_playtest_end,
    parse_playtest_search_html,
    parse_playtests_api,
    parse_store_playtests,
    playtest_deal,
    is_latin_title,
    steam_playtest_search_url,
    store_playtest_is_open,
)
from deals_bot.state import load_state
from tests.conftest import FIXTURES, load_json, make_deal
from tests.test_cleanup import ENV, CleanupClient, _record, _write_tracked

PLAYTESTS_ID = "1584765740000000001"


def _playtest(**overrides):
    base = dict(
        key="steam-playtest:2638890",
        external_id="2638890",
        title="Onimusha: Way of the Sword",
        platform="Steam",
        source="steam",
        kind="playtest",
        price=JOIN_PLAYTEST,
        original_price=None,
        discount_percent=None,
        ends_at=None,
        ends_label=NO_END_DATE,
        url="https://store.steampowered.com/app/2638890",
        blurb="Instant access · CAPCOM Co., Ltd. · No end date posted",
        popularity=1,
        review_label=None,
        review_count=None,
        percent_positive=None,
    )
    base.update(overrides)
    return make_deal(**base)


class PlaytestClient:
    def __init__(self, *, search=None, items=None, pages=None, fallback=None, fail_search=False):
        self.search = search if search is not None else load_json("steam_playtest_search.json")
        self.items = items if items is not None else load_json("steam_playtest_getitems.json")
        self.pages = pages or {
            "2638890": (FIXTURES / "steam_playtest_open.html").read_text(encoding="utf-8"),
            "2593980": (FIXTURES / "steam_playtest_request.html").read_text(encoding="utf-8"),
            "2411680": (FIXTURES / "steam_playtest_closed.html").read_text(encoding="utf-8"),
        }
        self.fallback = fallback if fallback is not None else load_json("steamplaytests_api.json")
        self.fail_search = fail_search
        self.gets = []

    def pause(self, seconds):
        return None

    def get_json(self, url, headers=None):
        self.gets.append(url)
        if "store.steampowered.com/search/results" in url:
            if self.fail_search:
                raise HttpError("Steam search down")
            return self.search
        if "IStoreBrowseService/GetItems" in url:
            return self.items
        if "steamplaytests.com/api/playtests" in url:
            return self.fallback
        raise HttpError(f"unexpected GET {url}")

    def get_bytes(self, url, headers=None):
        self.gets.append(url)
        for appid, html in self.pages.items():
            if f"/app/{appid}" in url:
                return html.encode("utf-8")
        raise HttpError(f"HTTP 404 from {url}")


def test_playtest_search_url_uses_the_playtests_category():
    url = steam_playtest_search_url(Config(), 0, 50, "popularwishlist")
    assert "category1=989" in url
    assert "filter=popularwishlist" in url
    assert "cc=US" in url


def test_search_html_and_api_parsing_keep_parent_app_ids():
    rows = parse_playtest_search_html(load_json("steam_playtest_search.json")["results_html"])
    assert rows[0] == ("2638890", "Onimusha: Way of the Sword")
    parsed = parse_playtests_api(load_json("steamplaytests_api.json"))
    assert parsed[0]["appid"] == "2593980"
    assert parsed[0]["instant"] is True
    assert parsed[0]["title"] == "Trainfort"


def test_store_page_open_state_access_type_and_end_dates():
    opened = (FIXTURES / "steam_playtest_open.html").read_text(encoding="utf-8")
    requested = (FIXTURES / "steam_playtest_request.html").read_text(encoding="utf-8")
    closed = (FIXTURES / "steam_playtest_closed.html").read_text(encoding="utf-8")
    escaped = opened.replace('"', "&quot;")
    assert store_playtest_is_open(opened) is True
    assert store_playtest_is_open(escaped) is True
    assert store_playtest_is_open(closed) is False
    assert parse_store_playtests(closed)[0]["is_open"] is None
    assert parse_access_type(opened) == JOIN_PLAYTEST
    assert parse_access_type(requested) == REQUEST_ACCESS
    assert parse_playtest_end(opened) is None
    ends = parse_playtest_end(requested)
    assert ends == datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
    assert looks_adult("<a>Sexual Content</a>") is False
    assert looks_adult("Adult Only Sexual Content") is True
    assert is_latin_title("Onimusha: Way of the Sword") is True
    assert is_latin_title("Pokémon Legends") is True
    assert is_latin_title("我的钓鱼世界2") is False
    assert Config().steam_max_playtests == 4


def test_fetch_keeps_verified_open_playtests_and_drops_closed_or_placeholder():
    deals = fetch_steam_playtests(PlaytestClient(), Config())
    assert [deal.title for deal in deals] == ["Onimusha: Way of the Sword"]
    assert "我的钓鱼世界2" not in [deal.title for deal in deals]
    deal = deals[0]
    assert deal.kind == "playtest"
    assert deal.price == JOIN_PLAYTEST
    assert deal.url == "https://store.steampowered.com/app/2638890"
    assert deal.ends_label == NO_END_DATE
    assert "Instant access" in deal.blurb
    assert NO_END_DATE in deal.blurb
    assert deal.popularity == 1


def test_fetch_falls_back_to_steamplaytests_when_steam_search_fails():
    client = PlaytestClient(fail_search=True)
    deals = fetch_steam_playtests(client, Config())
    assert [deal.title for deal in deals] == ["Trainfort"]
    assert deals[0].price == REQUEST_ACCESS
    assert deals[0].ends_at == datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
    assert any("steamplaytests.com/api/playtests" in url for url in client.gets)


def test_closed_store_page_is_not_listed_even_if_getitems_says_open():
    pages = {
        "2638890": (FIXTURES / "steam_playtest_closed.html").read_text(encoding="utf-8"),
    }
    deals = fetch_steam_playtests(PlaytestClient(pages=pages), Config())
    assert deals == []


def test_playtest_embed_matches_board_style_and_end_date_wording():
    instant = _playtest()
    dated = playtest_deal(
        appid="2593980",
        title="Trainfort",
        access=REQUEST_ACCESS,
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        genre="tinyBuild",
        release="To be announced",
        popularity=2,
    )
    payload = board_payload([instant, dated], board="playtests")
    assert payload["embeds"][0] == {"image": {"url": BANNER_PLAYTESTS_URL}}
    embed = payload["embeds"][1]
    assert embed["title"] == store_heading("Steam Playtests")
    assert embed["color"] == STEAM_COLOR == 0x3C87C6
    assert embed["footer"]["text"] == "Steam"
    assert playtest_headline(instant) in embed["description"]
    assert playtest_metadata_line(instant) in embed["description"]
    assert "Join the Playtest" in embed["description"]
    assert "Request Access" in embed["description"]
    assert NO_END_DATE in embed["description"]
    assert "Ends Jan 4, 2027 at 1:00 PM ET" in embed["description"]
    assert PLAYTESTS_VIEW_ALL in embed["description"]
    assert embed["description"].endswith(PLAYTESTS_VIEW_ALL)
    empty = board_payload([], board="playtests")
    assert empty["embeds"][0]["image"]["url"] == BANNER_PLAYTESTS_URL
    assert empty["embeds"][1]["title"] == store_heading("Steam Playtests")
    assert NOTHING_ON_OFFER in empty["embeds"][1]["description"]
    assert PLAYTESTS_VIEW_ALL in empty["embeds"][1]["description"]


def test_playtests_board_is_created_under_top_deals_and_then_edited(tmp_path):
    state = tmp_path / "seen.json"
    playtest = _playtest()
    _write_tracked(state, [], [])
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [playtest]) == 0
    loaded = load_state(state)
    play_id = loaded.boards["playtests"]
    assert play_id in loaded.messages
    posted = [
        payload
        for payload in client.payloads
        if payload.get("embeds") and payload["embeds"][0].get("image", {}).get("url") == BANNER_PLAYTESTS_URL
    ]
    assert posted
    assert "Onimusha: Way of the Sword" in json.dumps(posted[0])
    client.payloads.clear()
    client.edits.clear()
    updated = _playtest(title="Onimusha Playtest")
    assert run(["--state", str(state)], ENV, client, lambda config, client: [updated]) == 0
    assert client.payloads == []
    edit = next(payload for message_id, payload in client.edits if message_id == play_id)
    assert "Onimusha Playtest" in json.dumps(edit)
    assert load_state(state).boards["playtests"] == play_id


def test_empty_playtests_board_stays_up(tmp_path):
    state = tmp_path / "seen.json"
    playtest = _playtest()
    _write_tracked(
        state,
        [_record(PLAYTESTS_ID, [playtest], BANNER_PLAYTESTS_URL)],
        [playtest],
    )
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: []) == 0
    loaded = load_state(state)
    assert loaded.boards["playtests"] == PLAYTESTS_ID
    assert loaded.messages[PLAYTESTS_ID]["deals"] == []
    edit = next(payload for message_id, payload in client.edits if message_id == PLAYTESTS_ID)
    assert NOTHING_ON_OFFER in edit["embeds"][1]["description"]
    assert PLAYTESTS_VIEW_ALL in edit["embeds"][1]["description"]


def test_failed_playtest_lookup_keeps_still_open_playtests(tmp_path):
    state = tmp_path / "seen.json"
    playtest = _playtest()
    _write_tracked(
        state,
        [_record(PLAYTESTS_ID, [playtest], BANNER_PLAYTESTS_URL)],
        [playtest],
    )
    client = CleanupClient()

    def fetch(config, client):
        return ScanResult([], failed={STEAM_PLAYTESTS})

    assert run(["--state", str(state)], ENV, client, fetch) == 0
    loaded = load_state(state)
    assert [deal["title"] for deal in loaded.messages[PLAYTESTS_ID]["deals"]] == [
        "Onimusha: Way of the Sword"
    ]
    assert loaded.last_full_check is None


def test_adopt_matches_a_playtests_board_without_editing(tmp_path):
    from tests.test_adopt import AdoptClient

    state = tmp_path / "seen.json"
    playtest = _playtest()
    state.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "seen": {
                    playtest.key: {
                        "title": playtest.title,
                        "source": playtest.source,
                        "seen_at": "2026-12-22T02:53:14Z",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    payload = board_payload([playtest], board="playtests")
    client = AdoptClient(
        {
            PLAYTESTS_ID: {
                "id": PLAYTESTS_ID,
                "embeds": payload["embeds"],
                "timestamp": "2026-12-22T02:53:14.000000+00:00",
            }
        }
    )
    assert run(["--adopt", PLAYTESTS_ID, "--state", str(state)], ENV, client, lambda config, client: []) == 0
    loaded = load_state(state)
    assert loaded.messages[PLAYTESTS_ID]["deals"][0]["title"] == playtest.title
    assert loaded.boards["playtests"] == PLAYTESTS_ID
    matched = match_message({"embeds": payload["embeds"]}, loaded)
    assert matched[0].kind == "playtest"
    assert client.payloads == []
    assert client.edits == []


def test_closed_playtest_is_removed_when_the_store_page_says_so():
    playtest = _playtest()
    client = PlaytestClient(
        pages={"2638890": (FIXTURES / "steam_playtest_closed.html").read_text(encoding="utf-8")}
    )
    assert (
        deal_has_ended(
            playtest,
            now=datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc),
            client=client,
            config=Config(),
        )
        is True
    )
    open_client = PlaytestClient()
    assert (
        deal_has_ended(
            playtest,
            now=datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc),
            client=open_client,
            config=Config(),
        )
        is False
    )


def test_playtest_lookup_failure_does_not_blank_free_or_paid(monkeypatch):
    from deals_bot.collect import collect_deals

    steam = make_deal(kind="deal", title="Steam Sale")
    monkeypatch.setattr("deals_bot.collect.fetch_steam_free", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_deals", lambda client, config: [steam])
    monkeypatch.setattr("deals_bot.collect.fetch_psplus", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_ps_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_epic", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_xbox_deals", lambda client, config: [])

    def boom(client, config):
        raise DealsError("Steam playtests were missing")

    monkeypatch.setattr("deals_bot.collect.fetch_steam_playtests", boom)
    deals = collect_deals(Config(), client=None)
    assert [deal.title for deal in deals] == ["Steam Sale"]
    assert deals.failed == {STEAM_PLAYTESTS}
