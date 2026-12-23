"""Epic Games Store free-game parsing, isolation, and no-repeat posting."""

import json
from datetime import datetime, timezone

import pytest

from dataclasses import replace

from deals_bot.cli import run
from deals_bot.collect import collect_deals
from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.filtering import choose_alerts
from deals_bot.format import message_payloads, paid_roundup_embeds, render_alerts, store_heading
from deals_bot.sources.epic import epic_free_games_url, parse_free_promotions, parse_top_sellers
from deals_bot.state import load_state
from tests.conftest import load_json, make_deal

ACTIVE_NOW = datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)
AFTER_HOLIDAY_WINDOW = datetime(2026, 12, 22, 17, 0, tzinfo=timezone.utc)
CASES_NOW = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)


class _QuietClient:
    def post_json(self, url, payload, headers=None):
        raise AssertionError("dry-run must not post")

    def pause(self, seconds):
        return None


class _RecordingClient:
    def __init__(self):
        self.payloads = []
        self.edits = []
        self.next_id = 2000000000000000001

    def post_json(self, url, payload, headers=None):
        self.payloads.append(payload)
        body = json.dumps({"id": str(self.next_id)}).encode("utf-8")
        self.next_id += 1
        from deals_bot.http_client import HttpResponse

        return HttpResponse(200, body, {})

    def patch_json(self, url, payload, headers=None):
        self.edits.append((url, payload))
        from deals_bot.http_client import HttpResponse

        return HttpResponse(200, b"{}", {})

    def pause(self, seconds):
        return None


def test_free_promotions_url_is_the_public_us_feed():
    url = epic_free_games_url(Config())
    assert url.startswith("https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?")
    assert "locale=en-US" in url
    assert "country=US" in url
    assert "allowCountries=US" in url


def test_live_fixture_keeps_the_active_giveaway_and_skips_the_mystery_placeholder():
    deals = parse_free_promotions(load_json("epic_free_promotions.json"), now=ACTIVE_NOW)
    assert [deal.title for deal in deals] == ["Demonic Mahjong"]
    deal = deals[0]
    assert deal.kind == "free_to_keep"
    assert deal.source == "epic"
    assert deal.platform == "Epic Games Store"
    assert deal.price == "Free"
    assert deal.original_price is None
    assert deal.price_line == "Free (100% off)"
    assert deal.url == "https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d"
    assert "holidaysale-mysterygame" not in deal.url
    assert deal.image_url.startswith("https://")
    assert deal.ends_at == datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)
    assert deal.ends_text == "Dec 22, 2026 at 11:00 AM ET"
    assert deal.key == (
        "epic:d5241c76f178492ea1540fce45616757:74af9838712c44f7a8c3fd70a42b8acb:"
        "2026-12-21T16:00:00Z:2026-12-22T16:00:00Z"
    )
    assert "Mystery Game" not in deal.title


def test_upcoming_mystery_placeholder_is_not_posted_even_after_its_window_starts():
    payload = load_json("epic_free_promotions.json")
    during_next = parse_free_promotions(payload, now=AFTER_HOLIDAY_WINDOW)
    assert during_next == []


def test_cases_fixture_keeps_only_the_current_giveaway():
    deals = parse_free_promotions(load_json("epic_cases.json"), now=CASES_NOW)
    assert [deal.title for deal in deals] == ["Weekly Freebie"]
    deal = deals[0]
    assert deal.original_price == "$19.99"
    assert deal.price_line == "Free (was $19.99, 100% off)"
    assert deal.url == "https://store.epicgames.com/en-US/p/weekly-freebie"
    assert deal.ends_text == "Dec 25, 2026 at 11:00 AM ET"


def test_ordinary_discount_expired_upcoming_and_permanently_free_are_ignored():
    titles = {
        deal.title
        for deal in parse_free_promotions(load_json("epic_cases.json"), now=CASES_NOW)
    }
    assert "Ordinary Discount" not in titles
    assert "Expired Giveaway" not in titles
    assert "Coming Next Week" not in titles
    assert "Always Freebie" not in titles
    assert "Mystery Game 8 - Holiday Sale 2026" not in titles
    assert "Leftover Catalog Row" not in titles


def test_malformed_payloads_raise_a_source_error():
    with pytest.raises(DealsError, match="JSON object"):
        parse_free_promotions(["not", "an", "object"])
    with pytest.raises(DealsError, match="offer elements"):
        parse_free_promotions(load_json("epic_malformed.json"))
    with pytest.raises(DealsError, match="catalog data"):
        parse_free_promotions({"data": {}})


def test_epic_alerts_use_the_compact_store_list_and_stay_out_of_paid_picks():
    deal = parse_free_promotions(load_json("epic_free_promotions.json"), now=ACTIVE_NOW)[0]
    embeds = message_payloads([deal], batch_size=10)[0]["embeds"]
    embed = embeds[1]
    assert embed["title"] == store_heading("Epic Free Games")
    assert embed["footer"]["text"] == "Epic Games Store US · Ends Dec 22, 2026 at 11:00 AM ET"
    assert "image" not in embed
    assert "fields" not in embed
    assert "[Demonic Mahjong](https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d)" in embed["description"]
    assert "**Free**" in embed["description"]
    text = render_alerts([deal])
    assert f"[{store_heading('Epic Free Games')}]" in text
    paid = make_deal(title="Paid Steam Sale")
    chosen = choose_alerts([deal, paid], Config(enable_deals=True))
    assert [item.title for item in chosen if item.kind == "free_to_keep"] == ["Demonic Mahjong"]
    assert paid_roundup_embeds([item for item in chosen if item.kind == "deal"])[0]["title"] == (
        store_heading("Steam Top Deals")
    )
    assert all(item.source != "epic" or item.kind == "free_to_keep" for item in chosen)


def test_same_giveaway_window_does_not_post_twice_and_a_new_window_can(tmp_path, capsys):
    state = tmp_path / "seen.json"
    first = parse_free_promotions(load_json("epic_free_promotions.json"), now=ACTIVE_NOW)[0]
    first = replace(first, ends_at=datetime(2027, 1, 4, 16, 0, tzinfo=timezone.utc))
    later_payload = json.loads(json.dumps(load_json("epic_free_promotions.json")))
    demonic = later_payload["data"]["Catalog"]["searchStore"]["elements"][1]
    demonic["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["startDate"] = (
        "2027-03-01T16:00:00.000Z"
    )
    demonic["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["endDate"] = (
        "2027-03-08T16:00:00.000Z"
    )
    later = parse_free_promotions(
        later_payload,
        now=datetime(2027, 3, 2, 12, 0, tzinfo=timezone.utc),
    )[0]
    assert first.key != later.key
    assert first.external_id == later.external_id

    client = _RecordingClient()
    env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret"}
    assert run(["--seed", "--state", str(state)], {}, client, lambda config, client: [first]) == 0
    assert run(["--state", str(state)], env, client, lambda config, client: [first]) == 0
    assert client.payloads
    client.payloads.clear()
    client.edits.clear()
    assert run(["--state", str(state)], env, client, lambda config, client: [first]) == 0
    assert [payload for payload in client.payloads if "embeds" in payload] == []
    assert client.edits == []

    assert run(["--state", str(state)], env, client, lambda config, client: [later]) == 0
    assert client.edits
    embed = next(
        embed
        for _url, payload in client.edits
        for embed in payload["embeds"]
        if embed.get("title") == store_heading("Epic Free Games")
    )
    assert "Demonic Mahjong" in embed["description"]
    assert embed["footer"]["text"].startswith("Epic Games Store US")
    seen = load_state(state).seen
    assert first.key in seen
    assert later.key in seen


def test_existing_state_file_still_loads_and_live_epic_giveaways_look_new(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "last_deals_post": "2026-12-20T00:00:00Z",
                "seen": {
                    "steam:1:100:0": {
                        "title": "Kept",
                        "source": "steam",
                        "seen_at": "2026-12-13T00:00:00Z",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    state = load_state(path)
    deal = parse_free_promotions(load_json("epic_free_promotions.json"), now=ACTIVE_NOW)[0]
    assert state.seeded is True
    assert state.unseen([deal]) == [deal]


def test_epic_failure_does_not_drop_steam_or_playstation_alerts(monkeypatch, capsys):
    steam = make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="Steam Keep",
        discount_percent=100,
        price="Free",
    )
    playstation = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
    )

    monkeypatch.setattr("deals_bot.collect.fetch_steam_free", lambda client, config: [steam])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_psplus", lambda client, config: [playstation])
    monkeypatch.setattr("deals_bot.collect.fetch_ps_deals", lambda client, config: [])

    def boom(client, config):
        raise DealsError("Epic Games Store response was missing offer elements")

    monkeypatch.setattr("deals_bot.collect.fetch_epic", boom)
    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", boom)
    monkeypatch.setattr("deals_bot.collect.fetch_xbox_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_playtests", lambda client, config: [])
    deals = collect_deals(Config(), client=None)
    assert [deal.title for deal in deals] == [
        "Steam Keep",
        "PlayStation Plus Essential — December 2026",
    ]
    err = capsys.readouterr().err
    assert "Epic Games Store free games were not available" in err


def test_dry_run_lists_epic_free_games_without_writing_state(tmp_path, capsys):
    state = tmp_path / "seen.json"
    deal = parse_free_promotions(load_json("epic_free_promotions.json"), now=ACTIVE_NOW)[0]
    deal = replace(deal, ends_at=datetime(2027, 3, 8, 16, 0, tzinfo=timezone.utc))
    assert run(["--dry-run", "--state", str(state)], {}, _QuietClient(), lambda config, client: [deal]) == 0
    out = capsys.readouterr().out
    assert "Epic Games Store free to keep: 1" in out
    assert f"[{store_heading('Epic Free Games')}]" in out
    assert "Demonic Mahjong" in out
    assert "Mar 8, 2027 at 11:00 AM ET" in out
    assert not state.exists()
