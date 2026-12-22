"""Embed shape, mention suppression, batching, and the split-by-store roundup."""

from datetime import datetime, timezone

from deals_bot.format import (
    PLAYSTATION_COLOR,
    STEAM_COLOR,
    embed_for,
    markdown_title_link,
    message_payloads,
    paid_roundup_embeds,
    render_deal,
    render_roundup,
)
from deals_bot.schedule import format_sale_end_eastern
from tests.conftest import make_deal


def _steam_deal(**overrides):
    base = dict(
        kind="deal",
        source="steam",
        platform="Steam",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        discount_percent=70,
        url="https://store.steampowered.com/app/1091500",
        percent_positive=89,
        review_label="Very Positive",
        review_count=409000,
        popularity=8,
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
    )
    base.update(overrides)
    return make_deal(**base)


def _ps_deal(**overrides):
    base = dict(
        kind="deal",
        source="ps_store",
        platform="PS5",
        title="FINAL FANTASY VII REBIRTH",
        price="$7.49",
        original_price="$49.99",
        discount_percent=85,
        url="https://store.playstation.com/en-us/product/UP0082-PPSA01556_00-FF7REBIRTH000000",
        review_label=None,
        review_count=None,
        percent_positive=None,
        popularity=25,
        ends_at=None,
    )
    base.update(overrides)
    return make_deal(**base)


def test_embed_has_the_fields_a_channel_needs():
    deal = make_deal(
        title="Portal",
        platform="Steam",
        price="$0.99",
        original_price="$9.99",
        discount_percent=90,
        ends_at=datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc),
        url="https://store.steampowered.com/app/400",
        image_url="https://cdn.example/header.jpg",
    )
    embed = embed_for(deal)
    assert embed["title"] == "Portal"
    assert embed["url"] == "https://store.steampowered.com/app/400"
    assert embed["image"]["url"] == "https://cdn.example/header.jpg"
    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Platform"] == "Steam"
    assert fields["Price"] == "$0.99 (was $9.99, 90% off)"
    assert fields["Ends"] == "Dec 16, 2026 at 1:00 PM ET"
    assert "@" not in embed["title"]


def test_missing_end_time_omits_the_field_and_insecure_images_are_dropped():
    deal = make_deal(ends_at=None, ends_label=None, image_url="http://insecure.example/a.jpg")
    embed = embed_for(deal)
    assert "Ends" not in {field["name"] for field in embed["fields"]}
    assert "image" not in embed

    labeled = make_deal(
        ends_label="Tuesday, December 1 to Monday January 4",
        kind="psplus",
        source="psplus",
        review_label=None,
        review_count=None,
    )
    fields = {field["name"]: field["value"] for field in embed_for(labeled)["fields"]}
    assert fields["Ends"].startswith("Tuesday, December 1")


def test_messages_batch_embeds_and_disable_mentions():
    deals = [
        make_deal(kind="free_to_keep", key=f"steam:{index}:100:0", title=f"Game {index}", discount_percent=100, price="Free")
        for index in range(11)
    ]
    payloads = message_payloads(deals, batch_size=10)
    assert len(payloads) == 2
    assert len(payloads[0]["embeds"]) == 10
    assert len(payloads[1]["embeds"]) == 1
    for payload in payloads:
        assert payload["allowed_mentions"] == {"parse": []}
        assert "content" not in payload
    assert message_payloads([], 10) == []


def test_dry_run_text_includes_link_price_and_platform():
    text = render_deal(
        make_deal(
            title="Portal",
            platform="Steam",
            url="https://store.steampowered.com/app/400",
            image_url="https://cdn.example/header.jpg",
        ),
        1,
    )
    assert "Portal" in text
    assert "platform: Steam" in text
    assert "price:" in text
    assert "https://store.steampowered.com/app/400" in text
    assert "https://cdn.example/header.jpg" in text


def test_paid_roundup_splits_steam_and_playstation_into_two_embeds():
    steam = _steam_deal()
    playstation = _ps_deal()
    payloads = message_payloads([steam, playstation], batch_size=10)
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["allowed_mentions"] == {"parse": []}
    embeds = payload["embeds"]
    assert [embed["title"] for embed in embeds] == [
        "Steam Top Deals",
        "PlayStation 5 Top Deals",
    ]
    assert embeds[0]["color"] == STEAM_COLOR == 0x66C0F4
    assert embeds[1]["color"] == PLAYSTATION_COLOR == 0x0070D1
    assert "image" not in embeds[0]
    assert "image" not in embeds[1]


def test_paid_roundup_omits_a_store_with_no_qualifying_deals():
    steam_only = paid_roundup_embeds([_steam_deal()])
    assert [embed["title"] for embed in steam_only] == ["Steam Top Deals"]
    ps_only = paid_roundup_embeds([_ps_deal()])
    assert [embed["title"] for embed in ps_only] == ["PlayStation 5 Top Deals"]
    assert paid_roundup_embeds([]) == []


def test_paid_deals_use_masked_markdown_title_links_instead_of_bare_urls():
    steam = _steam_deal()
    playstation = _ps_deal()
    embeds = paid_roundup_embeds([steam, playstation])
    steam_text = embeds[0]["description"]
    ps_text = embeds[1]["description"]
    assert markdown_title_link(steam.title, steam.url) in steam_text
    assert markdown_title_link(playstation.title, playstation.url) in ps_text
    assert f"]({steam.url})" in steam_text
    assert f"]({playstation.url})" in ps_text
    for text, url in ((steam_text, steam.url), (ps_text, playstation.url)):
        without_links = text.replace(f"]({url})", "]")
        assert url not in without_links
        assert "https://" not in without_links
    assert "[Cyberpunk 2077](https://store.steampowered.com/app/1091500) — **$17.99** ~~$59.99~~ `-70%`" in steam_text
    assert "89% Very Positive (409k) · #8 Top Seller" in steam_text
    assert "Deals Rank #25" in ps_text
    assert embeds[1]["footer"]["text"] == "PlayStation Store (US · PS5)"


def test_shared_steam_end_time_moves_to_the_footer():
    first = _steam_deal(key="steam-deal:1:1", title="Cyberpunk 2077")
    second = _steam_deal(
        key="steam-deal:2:1",
        title="Red Dead Redemption 2",
        url="https://store.steampowered.com/app/1174180",
        price="$14.99",
        original_price="$59.99",
        discount_percent=75,
        popularity=11,
        review_count=332000,
        percent_positive=92,
    )
    embed = paid_roundup_embeds([first, second])[0]
    assert embed["footer"]["text"] == "Steam · All 2 end Jan 4, 2027 at 1:00 PM ET"
    assert "Ends " not in embed["description"]
    assert "Jan 4, 2027" not in embed["description"]


def test_mixed_steam_end_times_stay_on_each_metadata_line():
    first = _steam_deal(
        key="steam-deal:1:1",
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
    )
    second = _steam_deal(
        key="steam-deal:2:1",
        title="It Takes Two",
        url="https://store.steampowered.com/app/1426210",
        ends_at=datetime(2027, 1, 6, 18, 0, tzinfo=timezone.utc),
        popularity=21,
    )
    embed = paid_roundup_embeds([first, second])[0]
    assert embed["footer"]["text"] == "Steam"
    assert "Ends Jan 4, 2027 at 1:00 PM ET" in embed["description"]
    assert "Ends Jan 6, 2027 at 1:00 PM ET" in embed["description"]


def test_steam_sale_end_times_use_eastern_time():
    winter = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
    summer = datetime(2026, 7, 4, 17, 0, tzinfo=timezone.utc)
    assert format_sale_end_eastern(winter) == "Jan 4, 2027 at 1:00 PM ET"
    assert format_sale_end_eastern(summer) == "Jul 4, 2026 at 1:00 PM ET"
    deal = _steam_deal(ends_at=winter)
    assert deal.ends_text == "Jan 4, 2027 at 1:00 PM ET"
    assert "UTC" not in deal.ends_text


def test_epic_free_alerts_stay_standalone_cover_art_embeds():
    deal = make_deal(
        kind="free_to_keep",
        source="epic",
        platform="Epic Games Store",
        key="epic:ns:offer:2026-12-21T16:00:00Z:2026-12-22T16:00:00Z",
        title="Demonic Mahjong",
        discount_percent=100,
        price="Free",
        original_price=None,
        url="https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d",
        image_url="https://cdn.example/epic.jpg",
        ends_at=datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc),
        review_label=None,
        review_count=None,
    )
    embed = embed_for(deal)
    assert embed["footer"]["text"] == "Epic Games Store US"
    assert embed["image"]["url"] == "https://cdn.example/epic.jpg"
    text = render_deal(deal, 1)
    assert "[Epic free] Demonic Mahjong" in text
    payloads = message_payloads([deal], batch_size=10)
    assert payloads[0]["embeds"][0]["title"] == "Demonic Mahjong"
    assert paid_roundup_embeds([deal]) == []


def test_free_and_ps_plus_alerts_stay_standalone_cover_art_embeds():
    free = make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="Free Keep",
        discount_percent=100,
        price="Free",
        image_url="https://cdn.example/free.jpg",
    )
    monthly = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
        image_url="https://cdn.example/psplus.jpg",
        review_label=None,
        review_count=None,
    )
    paid = _steam_deal()
    payloads = message_payloads([free, monthly, paid], batch_size=10)
    assert len(payloads) == 2
    free_embeds = payloads[0]["embeds"]
    assert [embed["title"] for embed in free_embeds] == [
        "Free Keep",
        "PlayStation Plus Essential — December 2026",
    ]
    assert free_embeds[0]["image"]["url"] == "https://cdn.example/free.jpg"
    assert free_embeds[1]["image"]["url"] == "https://cdn.example/psplus.jpg"
    assert payloads[1]["embeds"][0]["title"] == "Steam Top Deals"
    for payload in payloads:
        assert payload["allowed_mentions"] == {"parse": []}


def test_paid_embeds_stay_within_discord_limits():
    deals = [
        _steam_deal(
            key=f"steam-deal:{index}:1",
            title=f"Steam Game {index} " + ("X" * 80),
            url=f"https://store.steampowered.com/app/{index}",
        )
        for index in range(5)
    ]
    deals.extend(
        _ps_deal(
            key=f"psn:{index}:80",
            title=f"PlayStation Game {index} " + ("Y" * 80),
            url=f"https://store.playstation.com/en-us/product/{index}",
            popularity=20 + index,
        )
        for index in range(3)
    )
    embeds = paid_roundup_embeds(deals)
    total = 0
    for embed in embeds:
        assert len(embed["title"]) <= 256
        assert len(embed["description"]) <= 4096
        assert len(embed["footer"]["text"]) <= 2048
        total += len(embed["title"]) + len(embed["description"]) + len(embed["footer"]["text"])
    assert total <= 6000
    rendered = render_roundup(deals)
    assert "Steam Top Deals" in rendered
    assert "PlayStation 5 Top Deals" in rendered
