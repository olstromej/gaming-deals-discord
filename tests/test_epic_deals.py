"""Epic paid-deal parsing, ranking, Steam overlap, and no-repeat keys."""

import json
from datetime import datetime, timezone

from deals_bot.cli import run
from deals_bot.collect import collect_deals
from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.filtering import choose_alerts, epic_deal_funnel
from deals_bot.format import paid_roundup_embeds
from deals_bot.sources.epic import parse_top_sellers
from deals_bot.state import load_state
from tests.conftest import load_json, make_deal


def _epic_deal(**overrides):
    base = dict(
        kind="deal",
        source="epic",
        platform="Epic Games Store",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        original_price_cents=5999,
        discount_percent=70,
        url="https://store.epicgames.com/en-US/p/cyberpunk-2077",
        popularity=1,
        base_game=True,
        review_label=None,
        review_count=None,
        ends_at=datetime(2027, 1, 7, 16, 0, tzinfo=timezone.utc),
        key="epic-deal:ns:offer:70:2027-01-07T16:00:00Z",
    )
    base.update(overrides)
    return make_deal(**base)


def test_top_sellers_keep_discounted_base_games_and_skip_free_dlc_and_filler():
    deals = parse_top_sellers(load_json("epic_top_sellers.json"))
    titles = [deal.title for deal in deals]
    assert "Cyberpunk 2077" in titles
    assert "Red Dead Redemption 2" in titles
    assert "Demonic Mahjong" not in titles
    assert "Cyberpunk 2077 Soundtrack" not in titles
    assert "Mature Filler Pack" not in titles
    cyberpunk = next(deal for deal in deals if deal.title == "Cyberpunk 2077")
    assert cyberpunk.kind == "deal"
    assert cyberpunk.discount_percent == 70
    assert cyberpunk.price == "$17.99"
    assert cyberpunk.original_price == "$59.99"
    assert cyberpunk.popularity == 1
    assert cyberpunk.url == "https://store.epicgames.com/en-US/p/cyberpunk-2077"
    assert cyberpunk.ends_at == datetime(2027, 1, 7, 16, 0, tzinfo=timezone.utc)
    assert cyberpunk.key.startswith("epic-deal:")
    assert "2027-01-07T16:00:00Z" in cyberpunk.key
    assert ":70:" in cyberpunk.key


def test_epic_funnel_caps_at_three_and_requires_a_strong_discount():
    deals = parse_top_sellers(load_json("epic_top_sellers.json"))
    picked, notes = epic_deal_funnel(deals, Config(), [])
    assert [deal.title for deal in picked] == [
        "Cyberpunk 2077",
        "Red Dead Redemption 2",
        "Hogwarts Legacy",
    ]
    assert "Shallow Cut" not in {deal.title for deal in picked}
    assert "Cheap Indie" not in {deal.title for deal in picked}
    assert "ranked by Epic top-seller position" in "\n".join(notes)
    capped = choose_alerts(deals, Config(enable_deals=True, epic_max_deals=3))
    assert [deal.title for deal in capped if deal.source == "epic"] == [
        "Cyberpunk 2077",
        "Red Dead Redemption 2",
        "Hogwarts Legacy",
    ]


def test_steam_overlap_keeps_epic_only_when_epic_is_cheaper():
    steam = make_deal(
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        original_price_cents=5999,
        discount_percent=70,
        popularity=8,
        review_count=409000,
        percent_positive=89,
        review_score=8,
        review_label="Very Positive",
        key="steam-deal:1091500:1",
    )
    same_price = _epic_deal(price="$17.99", key="epic-deal:same")
    cheaper = _epic_deal(price="$14.99", discount_percent=75, key="epic-deal:cheaper")
    dropped, _notes = epic_deal_funnel([same_price], Config(), [steam])
    assert dropped == []
    kept, _notes = epic_deal_funnel([cheaper], Config(), [steam])
    assert [deal.title for deal in kept] == ["Cyberpunk 2077"]
    chosen = choose_alerts([steam, same_price], Config(enable_deals=True))
    assert [deal.source for deal in chosen if deal.kind == "deal"] == ["steam"]


def test_free_giveaway_never_becomes_a_paid_epic_deal():
    free = make_deal(
        kind="free_to_keep",
        source="epic",
        platform="Epic Games Store",
        key="epic:ns-free:offer-free:2026-12-21T16:00:00Z:2026-12-22T16:00:00Z",
        title="Demonic Mahjong",
        price="Free",
        discount_percent=100,
        original_price=None,
    )
    parsed = parse_top_sellers(load_json("epic_top_sellers.json"))
    chosen = choose_alerts([free, *parsed], Config(enable_deals=True))
    assert [deal.title for deal in chosen if deal.kind == "free_to_keep"] == ["Demonic Mahjong"]
    assert all(deal.kind != "deal" or deal.title != "Demonic Mahjong" for deal in chosen)
    embeds = paid_roundup_embeds([deal for deal in chosen if deal.kind == "deal"])
    assert all("Demonic Mahjong" not in (embed.get("description") or "") for embed in embeds)


def test_same_epic_sale_does_not_post_twice_and_a_new_window_can(tmp_path):
    state = tmp_path / "seen.json"
    first = parse_top_sellers(load_json("epic_top_sellers.json"))[0]
    later_payload = load_json("epic_top_sellers.json")
    offer = later_payload["data"]["Storefront"]["collectionLayout"]["collectionOffers"][0]
    offer["price"]["lineOffers"][0]["appliedRules"][0]["endDate"] = "2027-02-01T16:00:00.000Z"
    offer["promotions"]["promotionalOffers"][0]["promotionalOffers"][0]["endDate"] = (
        "2027-02-01T16:00:00.000Z"
    )
    later = parse_top_sellers(later_payload)[0]
    assert first.key != later.key

    class Client:
        def __init__(self):
            self.payloads = []

        def post_json(self, url, payload, headers=None):
            self.payloads.append(payload)
            self.next_id = getattr(self, "next_id", 2000000000000000001)
            body = json.dumps({"id": str(self.next_id)}).encode("utf-8")
            self.next_id += 1
            from deals_bot.http_client import HttpResponse

            return HttpResponse(200, body, {})

        def patch_json(self, url, payload, headers=None):
            self.edits = getattr(self, "edits", [])
            self.edits.append((url, payload))
            from deals_bot.http_client import HttpResponse

            return HttpResponse(200, b"{}", {})

        def pause(self, seconds):
            return None

    client = Client()
    env = {
        "ENABLE_DEALS": "true",
        "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret",
    }
    assert run(["--seed", "--state", str(state)], env, client, lambda config, client: [first]) == 0
    assert run(["--state", str(state)], env, client, lambda config, client: [first]) == 0
    assert client.payloads
    client.payloads.clear()
    client.edits = []
    assert run(["--state", str(state)], env, client, lambda config, client: [first]) == 0
    assert [payload for payload in client.payloads if "embeds" in payload] == []
    assert client.edits == []
    assert run(["--state", str(state)], env, client, lambda config, client: [later]) == 0
    assert client.edits
    embed = next(
        embed
        for _url, payload in client.edits
        for embed in payload["embeds"]
        if embed.get("title") and "Epic Top Deals" in embed["title"]
    )
    assert embed["title"] and "Epic Top Deals" in embed["title"]
    seen = load_state(state).seen
    assert first.key in seen
    assert later.key in seen


def test_paid_epic_failure_does_not_drop_steam_or_playstation_alerts(monkeypatch, capsys):
    steam = make_deal(title="Steam Sale", key="steam-deal:1:1")
    playstation = make_deal(
        kind="deal",
        source="ps_store",
        platform="PS5",
        key="psn:1:80",
        title="PlayStation Sale",
        discount_percent=80,
        popularity=10,
    )

    monkeypatch.setattr("deals_bot.collect.fetch_steam_free", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_deals", lambda client, config: [steam])
    monkeypatch.setattr("deals_bot.collect.fetch_psplus", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_ps_deals", lambda client, config: [playstation])
    monkeypatch.setattr("deals_bot.collect.fetch_epic", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_xbox_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_playtests", lambda client, config: [])

    def boom(client, config):
        raise DealsError("Epic Games Store top sellers chart was missing")

    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", boom)
    deals = collect_deals(Config(), client=None)
    assert [deal.title for deal in deals] == ["Steam Sale", "PlayStation Sale"]
    err = capsys.readouterr().err
    assert "Epic Games Store paid deals were not available" in err


def test_malformed_top_sellers_raise_a_source_error():
    try:
        parse_top_sellers({"data": {}})
    except DealsError as exc:
        assert "storefront" in str(exc).casefold() or "catalog" in str(exc).casefold()
    else:
        raise AssertionError("expected a source error")
