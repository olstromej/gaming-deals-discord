"""PlayStation Blog RSS and PlayStation Store deal fixtures."""

import copy
from datetime import date
from urllib.parse import parse_qs, urlparse

from deals_bot.config import Config
from deals_bot.filtering import passes_discount
from deals_bot.filtering import AlertSelection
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
