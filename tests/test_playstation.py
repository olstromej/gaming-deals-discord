"""PlayStation Blog RSS and PlayStation Store deal fixtures."""

import copy
from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlparse

from deals_bot.config import Config
from deals_bot.filtering import choose_alerts, passes_discount
from deals_bot.filtering import AlertSelection
from deals_bot.format import render_alerts
from deals_bot.sources.playstation import (
    enrich_playstation_sale_ends,
    parse_deal_products,
    parse_psplus_feed,
    ps_deals_url,
    ps_headers,
)
from tests.test_cleanup import CleanupClient, _ps
from tests.conftest import FIXTURES, load_json


def test_deals_request_targets_the_us_all_deals_grid():
    config = Config()
    url = ps_deals_url(config, 0)
    query = parse_qs(urlparse(url).query)
    assert query["operationName"] == ["categoryGridRetrieve"]
    variables = parse_qs(urlparse(url).query)["variables"][0]
    assert "3f772501-f6f8-49b7-abac-874a88ca4897" in variables
    assert "sales30" in variables
    assert "targetPlatforms:PS5" in variables
    assert config.ps_graphql_sha256 in query["extensions"][0]
    headers = ps_headers(config)
    assert headers["x-psn-store-locale-override"] == "en-us"
    assert config.ps_feed_url == "https://blog.playstation.com/category/ps-plus/feed/"


def test_monthly_games_from_saved_feed_are_one_post_for_the_current_month():
    deals = parse_psplus_feed(
        (FIXTURES / "psplus_feed.xml").read_bytes(),
        today=date(2026, 12, 13),
    )
    assert len(deals) == 1
    month = deals[0]
    assert month.kind == "psplus"
    assert month.title == "PlayStation Plus Essential — December 2026"
    assert month.key == "psplus:2026-12"
    assert "Tony Hawk’s Pro Skater 3+4 (PS5, PS4)" in month.blurb
    assert "Dragon Ball Xenoverse 2 (PS5, PS4)" in month.blurb
    assert "Amnesia: The Bunker (PS4)" in month.blurb
    assert "Sniper Elite" not in month.blurb
    assert "Astro Bot" not in month.blurb
    assert "game-catalog" not in month.url
    assert "PS5" in month.platform and "PS4" in month.platform
    assert "December 1" in month.ends_text
    assert "January 4" in month.ends_text
    assert "393a7151" in month.image_url
    assert month.url.startswith("https://blog.playstation.com/")
    assert passes_discount(month, 99)


def test_upcoming_month_is_kept_and_the_month_after_is_not():
    feed = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>PlayStation Plus Monthly Games for January: Next Game</title>
        <link>https://blog.playstation.com/2026/12/20/january/</link>
        <pubDate>Sun, 20 Dec 2026 16:00:00 +0000</pubDate>
        <description>Available from Tuesday January 5 to Monday February 1.</description>
      </item>
      <item>
        <title>PlayStation Plus Monthly Games for February: Later Game</title>
        <link>https://blog.playstation.com/2026/12/28/february/</link>
        <pubDate>Mon, 28 Dec 2026 16:00:00 +0000</pubDate>
        <description>Available from Tuesday February 2 to Monday March 1.</description>
      </item>
      <item>
        <title>PlayStation Plus Monthly Games for November: Old Game</title>
        <link>https://blog.playstation.com/2026/10/28/november/</link>
        <pubDate>Wed, 28 Oct 2026 16:00:00 +0000</pubDate>
        <description>from Tuesday November 3 to Monday November 30.</description>
      </item>
    </channel></rss>
    """.encode()
    deals = parse_psplus_feed(feed, today=date(2026, 12, 13))
    assert [deal.key for deal in deals] == ["psplus:2027-01"]
    assert "Next Game" in deals[0].blurb


def _overlap_feed() -> bytes:
    return (FIXTURES / "psplus_overlap_feed.xml").read_bytes()


def test_overlap_keeps_december_games_through_the_january_claim_window():
    deals = parse_psplus_feed(
        _overlap_feed(),
        now=datetime(2027, 1, 1, 0, 48, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in deals] == ["psplus:2026-12", "psplus:2027-01"]
    december, january = deals
    assert "Tony Hawk’s Pro Skater 3+4" in december.blurb
    assert "Dragon Ball Xenoverse 2" in december.blurb
    assert "Amnesia: The Bunker" in december.blurb
    assert "January 4" in december.ends_label
    assert "Ghost of Yōtei Legends" in january.blurb
    assert "January 5" in january.ends_label
    assert "February 1" in january.ends_label
    rendered = render_alerts(choose_alerts(deals, Config()))
    assert "PlayStation Plus Essential — December 2026" in rendered
    assert "PlayStation Plus Essential — January 2027" in rendered
    assert "Monday January 4" in rendered
    assert "Tuesday, January 5" in rendered


def test_december_games_leave_after_the_us_store_cutoff():
    still_open = parse_psplus_feed(
        _overlap_feed(),
        now=datetime(2027, 1, 5, 16, 59, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in still_open] == ["psplus:2026-12", "psplus:2027-01"]

    ended = parse_psplus_feed(
        _overlap_feed(),
        now=datetime(2027, 1, 5, 17, 0, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in ended] == ["psplus:2027-01"]
    rendered = render_alerts(choose_alerts(ended, Config()))
    assert "PlayStation Plus Essential — January 2027" in rendered
    assert "December 2026" not in rendered
    assert "Tony Hawk" not in rendered
    assert "Tuesday, January 5" in rendered


def test_year_rollover_keeps_december_until_its_own_claim_window_ends():
    feed = (FIXTURES / "psplus_year_rollover_feed.xml").read_bytes()
    overlap = parse_psplus_feed(
        feed,
        now=datetime(2028, 1, 1, 0, 48, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in overlap] == ["psplus:2027-12", "psplus:2028-01"]
    assert "January 3" in overlap[0].ends_label
    assert "January 4" in overlap[1].ends_label

    after_end = parse_psplus_feed(
        feed,
        now=datetime(2028, 1, 4, 17, 0, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in after_end] == ["psplus:2028-01"]


def test_unparsed_availability_keeps_the_overlap_then_drops_the_old_month():
    feed = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>PlayStation Plus Monthly Games for January: Next Game</title>
        <link>https://blog.playstation.com/2026/12/30/january/</link>
        <pubDate>Wed, 30 Dec 2026 16:00:00 +0000</pubDate>
        <description>January games are coming soon.</description>
      </item>
      <item>
        <title>PlayStation Plus Monthly Games for December: Old Game</title>
        <link>https://blog.playstation.com/2026/11/25/december/</link>
        <pubDate>Wed, 25 Nov 2026 16:00:00 +0000</pubDate>
        <description>December games are still listed without a window.</description>
      </item>
      <item>
        <title>PlayStation Plus Monthly Games for November: Older Game</title>
        <link>https://blog.playstation.com/2026/10/28/november/</link>
        <pubDate>Wed, 28 Oct 2026 16:00:00 +0000</pubDate>
        <description>November games are still listed without a window.</description>
      </item>
    </channel></rss>
    """.encode()
    overlap = parse_psplus_feed(
        feed,
        now=datetime(2027, 1, 1, 0, 48, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in overlap] == ["psplus:2026-12", "psplus:2027-01"]
    assert all(deal.ends_label is None for deal in overlap)

    expired = parse_psplus_feed(
        feed,
        now=datetime(2027, 1, 8, 20, 0, tzinfo=timezone.utc),
    )
    assert [deal.key for deal in expired] == ["psplus:2027-01"]


def test_store_fixture_filters_discount_platform_and_type():
    products = load_json("ps_deals.json")["data"]["categoryGridRetrieve"]["products"]
    deals = parse_deal_products(
        products,
        locale="en-us",
        ps5_only=True,
        classifications={"FULL_GAME", "GAME_BUNDLE", "PREMIUM_EDITION"},
    )
    by_name = {deal.title: deal for deal in deals}
    assert "Mortal Kombat™ 1: Definitive Edition" in by_name
    assert "EA SPORTS™ Madden NFL 27 Deluxe Edition" in by_name
    assert "Resident Evil Requiem" in by_name
    assert "Red Dead Redemption 2: Ultimate Edition" not in by_name
    assert all("Add-On" not in name and "UFC" not in name for name in by_name)

    mortal = by_name["Mortal Kombat™ 1: Definitive Edition"]
    assert mortal.discount_percent == 75
    assert mortal.platform == "PS5"
    assert mortal.price == "$17.49"
    assert mortal.original_price == "$69.99"
    assert mortal.ends_text is None
    assert mortal.url == (
        "https://store.playstation.com/en-us/product/UP1018-PPSA07570_00-MK1DEFINED000000"
    )
    assert mortal.image_url.startswith("https://image.api.playstation.com/")
    assert passes_discount(mortal, 75)
    assert not passes_discount(by_name["Resident Evil Requiem"], 75)
    assert not passes_discount(by_name["EA SPORTS™ Madden NFL 27 Deluxe Edition"], 75)

    including_ps4 = parse_deal_products(
        products,
        locale="en-us",
        ps5_only=False,
        classifications={"FULL_GAME", "GAME_BUNDLE", "PREMIUM_EDITION"},
    )
    red_dead = next(deal for deal in including_ps4 if "Red Dead" in deal.title)
    assert red_dead.platform == "PS4"
    assert red_dead.discount_percent == 80
    assert passes_discount(red_dead, 75)
    assert all("UFC" not in deal.title for deal in including_ps4)


def test_store_product_priced_at_zero_is_free_to_keep():
    product = copy.deepcopy(
        load_json("ps_deals.json")["data"]["categoryGridRetrieve"]["products"][0]
    )
    product["price"] = {
        "basePrice": "$69.99",
        "discountText": "-100%",
        "discountedPrice": "Free",
        "isFree": True,
        "isTiedToSubscription": False,
    }
    deals = parse_deal_products(
        [product],
        locale="en-us",
        ps5_only=True,
        classifications={"PREMIUM_EDITION"},
    )
    assert len(deals) == 1
    assert deals[0].kind == "free_to_keep"
    assert deals[0].price_line == "Free (was $69.99, 100% off)"
    assert deals[0].key.endswith(":100")


def test_selected_playstation_deals_read_the_product_page_end_without_changing_the_key():
    deal = _ps()
    html = (FIXTURES / "ps_product_offer.html").read_bytes()
    client = CleanupClient(ps_html=html)
    enriched = enrich_playstation_sale_ends(client, AlertSelection([deal], []), Config())
    assert len(enriched) == 1
    assert enriched[0].key == deal.key
    assert enriched[0].ends_at is not None
    assert enriched[0].ends_at.strftime("%Y-%m-%dT%H:%M:%SZ") == "2027-01-09T07:59:00Z"

    missing = enrich_playstation_sale_ends(
        CleanupClient(ps_html=b"<html>no offers here</html>"),
        AlertSelection([deal], []),
        Config(),
    )
    assert missing[0].ends_at is None
    assert missing[0].key == deal.key
