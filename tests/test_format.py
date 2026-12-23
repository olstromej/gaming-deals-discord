"""Embed shape, mention suppression, batching, and the split-by-store roundup."""

from datetime import datetime, timezone

from deals_bot.format import (
    BANNER_FREE_URL,
    BANNER_PAID_URL,
    EPIC_COLOR,
    HEADING_PREFIX,
    XBOX_COLOR,
    HEADING_SUFFIX,
    PLAYSTATION_COLOR,
    PSPLUS_COLOR,
    STEAM_COLOR,
    markdown_title_link,
    message_payloads,
    paid_roundup_embeds,
    render_alerts,
    render_roundup,
    store_heading,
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


def _free_game(**overrides):
    base = dict(
        kind="free_to_keep",
        source="steam",
        platform="Steam",
        title="Free Keep",
        price="Free",
        original_price="$19.99",
        discount_percent=100,
        url="https://store.steampowered.com/app/9",
        image_url="https://cdn.example/free.jpg",
        review_label=None,
        review_count=None,
        percent_positive=None,
        popularity=None,
    )
    base.update(overrides)
    return make_deal(**base)


def test_messages_batch_embeds_and_disable_mentions():
    deals = [
        _free_game(key=f"steam:{index}:100:0", title=f"Game {index} " + ("X" * 180), url=f"https://store.steampowered.com/app/{index}")
        for index in range(30)
    ]
    payloads = message_payloads(deals, batch_size=1)
    assert len(payloads) == 1
    for payload in payloads:
        assert payload["allowed_mentions"] == {"parse": []}
        assert "content" not in payload
        assert 1 <= len(payload["embeds"]) <= 10
        assert sum(
            len(str(embed.get("title") or ""))
            + len(str(embed.get("description") or ""))
            + len(str((embed.get("footer") or {}).get("text") or ""))
            for embed in payload["embeds"]
        ) <= 6000
    posted_titles = "\n".join(
        embed.get("description") or ""
        for payload in payloads
        for embed in payload["embeds"]
    )
    assert "Game 0" in posted_titles
    assert message_payloads([], 10) == []


def test_dry_run_text_includes_link_price_and_store_heading():
    text = render_alerts(
        [
            _free_game(
                title="Portal",
                url="https://store.steampowered.com/app/400",
            )
        ]
    )
    assert f"[{store_heading('Steam Free Games')}]" in text
    assert f"[banner] {BANNER_FREE_URL}" in text
    assert "[Portal](https://store.steampowered.com/app/400)" in text
    assert "**Free**" in text
    assert "~~$19.99~~" in text
    assert "`-100%`" in text
    assert "Steam" in text


def test_paid_roundup_splits_steam_and_playstation_into_two_embeds():
    steam = _steam_deal()
    playstation = _ps_deal()
    payloads = message_payloads([steam, playstation], batch_size=10)
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["allowed_mentions"] == {"parse": []}
    embeds = payload["embeds"]
    assert embeds[0] == {"image": {"url": BANNER_PAID_URL}}
    assert [embed["title"] for embed in embeds[1:]] == [
        store_heading("Steam Top Deals"),
        store_heading("PlayStation 5 Top Deals"),
    ]
    assert embeds[1]["color"] == STEAM_COLOR == 0x3C87C6
    assert embeds[2]["color"] == PLAYSTATION_COLOR == 0xD22314
    assert "image" not in embeds[1]
    assert "image" not in embeds[2]


def test_paid_roundup_omits_a_store_with_no_qualifying_deals():
    steam_only = paid_roundup_embeds([_steam_deal()])
    assert [embed["title"] for embed in steam_only] == [store_heading("Steam Top Deals")]
    ps_only = paid_roundup_embeds([_ps_deal()])
    assert [embed["title"] for embed in ps_only] == [store_heading("PlayStation 5 Top Deals")]
    assert paid_roundup_embeds([]) == []
    assert message_payloads([], 10) == []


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
    assert "89% Very Positive (409k) · #8 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET" in steam_text
    assert "Deals Rank #25" in ps_text
    assert embeds[0]["footer"]["text"] == "Steam"
    assert embeds[1]["footer"]["text"] == "PlayStation Store (US · PS5)"


def test_shared_steam_end_time_stays_on_each_deal_line():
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
    assert embed["footer"]["text"] == "Steam"
    assert embed["description"].count("Ends Jan 4, 2027 at 1:00 PM ET") == 2
    assert "All 2 end" not in embed["footer"]["text"]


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


def test_epic_free_alerts_use_the_compact_store_list():
    deal = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:ns:offer:2026-12-21T16:00:00Z:2026-12-22T16:00:00Z",
        title="Demonic Mahjong",
        original_price=None,
        url="https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d",
        image_url="https://cdn.example/epic.jpg",
        ends_at=datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc),
    )
    payloads = message_payloads([deal], batch_size=10)
    embeds = payloads[0]["embeds"]
    assert embeds[0] == {"image": {"url": BANNER_FREE_URL}}
    embed = embeds[1]
    assert embed["title"] == store_heading("Epic Free Games")
    assert embed["color"] == EPIC_COLOR == 0xEDE1C1
    assert "image" not in embed
    assert "fields" not in embed
    assert "[Demonic Mahjong](https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d) — **Free** `-100%`" in embed["description"]
    assert "~~" not in embed["description"]
    assert embed["footer"]["text"] == "Epic Games Store US · Ends Dec 22, 2026 at 11:00 AM ET"
    text = render_alerts([deal])
    assert f"[{store_heading('Epic Free Games')}]" in text
    assert paid_roundup_embeds([deal]) == []


def test_free_and_ps_plus_alerts_use_compact_store_lists():
    free = _free_game()
    monthly = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
        image_url="https://cdn.example/psplus.jpg",
        review_label=None,
        review_count=None,
        url="https://blog.playstation.com/2026/11/25/playstation-plus-monthly-games-for-december/",
        blurb="• Tony Hawk’s Pro Skater 3+4 (PS5, PS4)\n• Dragon Ball Xenoverse 2 (PS5, PS4)",
        ends_label="Tuesday, December 1 to Monday January 4",
        platform="PS5, PS4",
    )
    paid = _steam_deal()
    payloads = message_payloads([free, monthly, paid], batch_size=10)
    assert len(payloads) == 2
    free_embeds = payloads[0]["embeds"]
    assert free_embeds[0] == {"image": {"url": BANNER_FREE_URL}}
    assert [embed["title"] for embed in free_embeds[1:]] == [
        store_heading("PlayStation Plus Essential — December 2026"),
        store_heading("Steam Free Games"),
    ]
    assert free_embeds[1]["url"] == monthly.url
    assert free_embeds[1]["color"] == PSPLUS_COLOR == 0xD22314
    assert "**Tony Hawk’s Pro Skater 3+4**" in free_embeds[1]["description"]
    assert "PS5, PS4" in free_embeds[1]["description"]
    assert "Tuesday, December 1 to Monday January 4" in free_embeds[1]["footer"]["text"]
    assert "image" not in free_embeds[1]
    assert "fields" not in free_embeds[1]
    assert "image" not in free_embeds[2]
    assert "fields" not in free_embeds[2]
    assert payloads[1]["embeds"][0] == {"image": {"url": BANNER_PAID_URL}}
    assert payloads[1]["embeds"][1]["title"] == store_heading("Steam Top Deals")
    for payload in payloads:
        assert payload["allowed_mentions"] == {"parse": []}


def test_single_free_game_and_missing_original_price():
    deal = _free_game(original_price=None, title="Mystery Freebie")
    embed = message_payloads([deal], 10)[0]["embeds"][1]
    assert embed["title"] == store_heading("Steam Free Games")
    assert "**Free** `-100%`" in embed["description"]
    assert "~~" not in embed["description"]
    assert "Mystery Freebie" in embed["description"]


def test_multiple_free_games_share_one_store_embed():
    first = _free_game(key="steam:1:100:0", title="One", url="https://store.steampowered.com/app/1")
    second = _free_game(key="steam:2:100:0", title="Two", url="https://store.steampowered.com/app/2")
    embeds = message_payloads([first, second], 10)[0]["embeds"]
    assert len(embeds) == 2
    assert embeds[0] == {"image": {"url": BANNER_FREE_URL}}
    assert embeds[1]["title"] == store_heading("Steam Free Games")
    assert "[One]" in embeds[1]["description"]
    assert "[Two]" in embeds[1]["description"]
    assert "\n\n" in embeds[1]["description"]


def test_shared_free_end_time_moves_to_the_footer():
    ends = datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc)
    first = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:1",
        title="One",
        url="https://store.epicgames.com/en-US/p/one",
        ends_at=ends,
        original_price="$9.99",
    )
    second = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:2",
        title="Two",
        url="https://store.epicgames.com/en-US/p/two",
        ends_at=ends,
        original_price="$14.99",
    )
    embed = message_payloads([first, second], 10)[0]["embeds"][1]
    assert embed["footer"]["text"] == "Epic Games Store US · All 2 end Dec 22, 2026 at 11:00 AM ET"
    assert "Ends " not in embed["description"]


def test_mixed_free_end_times_stay_on_each_metadata_line():
    first = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:1",
        title="One",
        url="https://store.epicgames.com/en-US/p/one",
        ends_at=datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc),
    )
    second = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:2",
        title="Two",
        url="https://store.epicgames.com/en-US/p/two",
        ends_at=datetime(2026, 12, 25, 16, 0, tzinfo=timezone.utc),
    )
    embed = message_payloads([first, second], 10)[0]["embeds"][1]
    assert embed["footer"]["text"] == "Epic Games Store US"
    assert "Ends Dec 22, 2026 at 11:00 AM ET" in embed["description"]
    assert "Ends Dec 25, 2026 at 11:00 AM ET" in embed["description"]


def test_long_free_lists_stay_in_one_message_and_trim_overflow():
    deals = [
        _free_game(
            key=f"steam:{index}:100:0",
            title=f"Long Free Game {index} " + ("Z" * 90),
            url=f"https://store.steampowered.com/app/{index}",
        )
        for index in range(40)
    ]
    payloads = message_payloads(deals, batch_size=10)
    assert len(payloads) == 1
    payload = payloads[0]
    descriptions = []
    message_chars = 0
    assert len(payload["embeds"]) <= 10
    for embed in payload["embeds"]:
        if "title" not in embed:
            assert embed == {"image": {"url": BANNER_FREE_URL}}
            continue
        assert len(embed["title"]) <= 256
        assert len(embed["description"]) <= 4096
        assert "image" not in embed
        assert "fields" not in embed
        descriptions.append(embed["description"])
        message_chars += len(embed["title"]) + len(embed["description"]) + len(embed["footer"]["text"])
    assert message_chars <= 6000
    joined = "\n".join(descriptions)
    assert "Long Free Game 0" in joined
    kept = sum(1 for index in range(40) if f"Long Free Game {index}" in joined)
    assert 1 <= kept < 40


def test_paid_deals_show_each_store_end_date_on_the_line_under_the_game():
    steam = _steam_deal()
    playstation = _ps_deal(
        title="It Takes Two PS4™ & PS5™",
        popularity=27,
        ends_at=datetime(2027, 1, 9, 7, 59, tzinfo=timezone.utc),
        url="https://store.playstation.com/en-us/product/UP0006-PPSA02342_00-ITTAKESTWORETAIL",
        price="$7.99",
        original_price="$39.99",
        discount_percent=80,
    )
    epic = make_deal(
        kind="deal",
        source="epic",
        platform="Epic Games Store",
        title="Hello Neighbor",
        price="$5.99",
        original_price="$29.99",
        discount_percent=80,
        url="https://store.epicgames.com/en-US/p/hello-neighbor",
        popularity=9,
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        review_label=None,
        review_count=None,
    )
    embeds = paid_roundup_embeds([steam, playstation, epic])
    steam_text = embeds[0]["description"]
    ps_text = embeds[1]["description"]
    epic_text = embeds[2]["description"]
    assert "89% Very Positive (409k) · #8 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET" in steam_text
    assert "Deals Rank #27 · Ends Jan 9, 2027 at 2:59 AM ET" in ps_text
    assert "#9 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET" in epic_text
    assert embeds[0]["footer"]["text"] == "Steam"
    assert "All " not in embeds[0]["footer"]["text"]
    assert embeds[2]["footer"]["text"] == "Epic Games Store US"


def test_playstation_paid_deal_omits_an_end_date_that_could_not_be_read():
    deal = _ps_deal(ends_at=None, popularity=27)
    embed = paid_roundup_embeds([deal])[0]
    assert "Deals Rank #27" in embed["description"]
    assert "Ends " not in embed["description"]
    assert "Jan " not in embed["description"]


def test_epic_paid_roundup_uses_its_own_embed():
    deal = make_deal(
        kind="deal",
        source="epic",
        platform="Epic Games Store",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        discount_percent=70,
        url="https://store.epicgames.com/en-US/p/cyberpunk-2077",
        popularity=6,
        ends_at=datetime(2027, 1, 7, 16, 0, tzinfo=timezone.utc),
        review_label=None,
        review_count=None,
    )
    embeds = paid_roundup_embeds([deal])
    assert [embed["title"] for embed in embeds] == [store_heading("Epic Top Deals")]
    embed = embeds[0]
    assert embed["color"] == EPIC_COLOR == 0xEDE1C1
    assert "image" not in embed
    assert "[Cyberpunk 2077](https://store.epicgames.com/en-US/p/cyberpunk-2077) — **$17.99** ~~$59.99~~ `-70%`" in embed["description"]
    assert "#6 Top Seller · Ends Jan 7, 2027 at 11:00 AM ET" in embed["description"]
    assert embed["footer"]["text"] == "Epic Games Store US"


def test_paid_embeds_stay_within_discord_limits():
    ends = datetime(2027, 1, 9, 7, 59, tzinfo=timezone.utc)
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
            ends_at=ends,
        )
        for index in range(3)
    )
    deals.extend(
        make_deal(
            kind="deal",
            source="epic",
            platform="Epic Games Store",
            key=f"epic-deal:{index}",
            title=f"Epic Game {index} " + ("Z" * 80),
            url=f"https://store.epicgames.com/en-US/p/epic-{index}",
            popularity=index + 1,
            ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
            review_label=None,
            review_count=None,
        )
        for index in range(3)
    )
    deals.extend(
        make_deal(
            kind="deal",
            source="xbox",
            platform="Xbox",
            key=f"xbox-deal:{index}",
            title=f"Xbox Game {index} " + ("W" * 80),
            url=f"https://www.xbox.com/en-US/games/store/xbox-{index}/BX3M8L83BBRW",
            popularity=index + 1,
            ends_at=datetime(2027, 1, 7, 9, 59, 59, tzinfo=timezone.utc),
            review_label=None,
            review_count=None,
        )
        for index in range(3)
    )
    embeds = paid_roundup_embeds(deals)
    total = 0
    for embed in embeds:
        assert len(embed["title"]) <= 256
        assert embed["title"].startswith(HEADING_PREFIX)
        assert embed["title"].endswith(HEADING_SUFFIX)
        assert len(embed["description"]) <= 4096
        assert len(embed["footer"]["text"]) <= 2048
        total += len(embed["title"]) + len(embed["description"]) + len(embed["footer"]["text"])
    assert total <= 6000
    payload = message_payloads(deals, 10)[0]
    assert len(payload["embeds"]) <= 10
    assert payload["embeds"][0] == {"image": {"url": BANNER_PAID_URL}}
    message_chars = sum(_embed_chars(embed) for embed in payload["embeds"])
    assert message_chars <= 6000
    rendered = render_roundup(deals)
    assert f"[banner] {BANNER_PAID_URL}" in rendered
    assert "Steam Top Deals" in rendered
    assert "PlayStation 5 Top Deals" in rendered
    assert "Epic Top Deals" in rendered
    assert "Xbox Top Deals" in rendered
    assert "Ends Jan 9, 2027 at 2:59 AM ET" in rendered


def _embed_chars(embed):
    total = len(embed.get("title") or "")
    total += len(embed.get("description") or "")
    footer = embed.get("footer") or {}
    total += len(footer.get("text") or "")
    return total


def test_store_headings_keep_emoji_markup_when_truncated():
    heading = store_heading("PlayStation Plus Essential — " + ("December " * 40))
    assert heading.startswith(HEADING_PREFIX)
    assert heading.endswith(HEADING_SUFFIX)
    assert len(heading) <= 256
    assert "<:reddot:1570533045914570853>" in heading
    assert "<:star:1570533079636775105>" in heading


def test_xbox_paid_roundup_uses_its_own_embed():
    deal = make_deal(
        kind="deal",
        source="xbox",
        platform="Xbox",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        discount_percent=70,
        url="https://www.xbox.com/en-US/games/store/cyberpunk-2077/BX3M8L83BBRW",
        popularity=3,
        ends_at=datetime(2027, 1, 7, 9, 59, 59, tzinfo=timezone.utc),
        review_label=None,
        review_count=None,
    )
    embeds = paid_roundup_embeds([deal])
    assert [embed["title"] for embed in embeds] == [store_heading("Xbox Top Deals")]
    embed = embeds[0]
    assert embed["color"] == XBOX_COLOR == 0x107C10
    assert "image" not in embed
    assert "[Cyberpunk 2077](https://www.xbox.com/en-US/games/store/cyberpunk-2077/BX3M8L83BBRW) — **$17.99** ~~$59.99~~ `-70%`" in embed["description"]
    assert "#3 Game Deal · Ends Jan 7, 2027 at 4:59 AM ET" in embed["description"]
    assert embed["footer"]["text"] == "Xbox Store US"


def test_ps_plus_comes_before_epic_free_games_and_paid_order_stays_steam_ps5_epic():
    monthly = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
        review_label=None,
        review_count=None,
        url="https://blog.playstation.com/2026/11/25/playstation-plus-monthly-games-for-december/",
        blurb="• Tony Hawk’s Pro Skater 3+4 (PS5, PS4)",
    )
    epic_free = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:free:1",
        title="Demonic Mahjong",
        url="https://store.epicgames.com/en-US/p/demonic-mahjong-b2778d",
    )
    free_payload = message_payloads([epic_free, monthly], 10)[0]
    assert [embed.get("title") for embed in free_payload["embeds"]] == [
        None,
        store_heading("PlayStation Plus Essential — December 2026"),
        store_heading("Epic Free Games"),
    ]
    paid = message_payloads(
        [
            make_deal(
                kind="deal",
                source="epic",
                platform="Epic Games Store",
                title="Epic Sale",
                url="https://store.epicgames.com/en-US/p/epic-sale",
                popularity=1,
            ),
            _ps_deal(),
            _steam_deal(),
            make_deal(
                kind="deal",
                source="xbox",
                platform="Xbox",
                title="Xbox Sale",
                url="https://www.xbox.com/en-US/games/store/xbox-sale/BX3M8L83BBRW",
                popularity=1,
            ),
        ],
        10,
    )[0]
    assert [embed.get("title") for embed in paid["embeds"]] == [
        None,
        store_heading("Steam Top Deals"),
        store_heading("PlayStation 5 Top Deals"),
        store_heading("Epic Top Deals"),
        store_heading("Xbox Top Deals"),
    ]
    assert paid["embeds"][1]["color"] == STEAM_COLOR
    assert paid["embeds"][2]["color"] == PLAYSTATION_COLOR
    assert paid["embeds"][3]["color"] == EPIC_COLOR
    assert paid["embeds"][4]["color"] == XBOX_COLOR


def test_free_board_keeps_one_banner_and_does_not_split():
    steam = _free_game(key="steam:1:100:0", title="Steam Free", url="https://store.steampowered.com/app/1")
    epic = _free_game(
        source="epic",
        platform="Epic Games Store",
        key="epic:free:2",
        title="Epic Free",
        url="https://store.epicgames.com/en-US/p/epic-free",
    )
    payloads = message_payloads([steam, epic], batch_size=2)
    assert len(payloads) == 1
    payload = payloads[0]
    assert payload["embeds"][0] == {"image": {"url": BANNER_FREE_URL}}
    titles = [embed.get("title") for embed in payload["embeds"][1:]]
    assert store_heading("Steam Free Games") in titles
    assert store_heading("Epic Free Games") in titles
    assert 1 <= len(payload["embeds"]) <= 10
    assert sum(_embed_chars(embed) for embed in payload["embeds"]) <= 6000


def test_empty_deal_lists_never_post_a_banner_alone():
    assert message_payloads([], 10) == []
    assert render_alerts([]) == ""
    assert render_roundup([]) == ""
    paid_only_banner = [
        payload
        for payload in message_payloads([], 10)
        if payload.get("embeds") == [{"image": {"url": BANNER_PAID_URL}}]
    ]
    assert paid_only_banner == []


def test_dry_run_handles_banner_embeds_without_a_title():
    text = render_alerts([_free_game(title="Readable Free")])
    assert text.startswith(f"[banner] {BANNER_FREE_URL}")
    assert f"[{store_heading('Steam Free Games')}]" in text
    assert "Readable Free" in text
    paid = render_roundup([_steam_deal(), _ps_deal()])
    assert paid.startswith(f"[banner] {BANNER_PAID_URL}")
    assert f"[{store_heading('Steam Top Deals')}]" in paid
    assert f"[{store_heading('PlayStation 5 Top Deals')}]" in paid
