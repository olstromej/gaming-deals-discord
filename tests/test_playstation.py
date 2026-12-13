"""PlayStation Blog RSS and PlayStation Store deal fixtures."""

import copy
from urllib.parse import parse_qs, urlparse

from deals_bot.config import Config
from deals_bot.filtering import passes_discount
from deals_bot.sources.playstation import (
    parse_deal_products,
    parse_psplus_feed,
    ps_deals_url,
    ps_headers,
)
from tests.conftest import FIXTURES, load_json


def test_deals_request_targets_the_us_all_deals_grid():
    config = Config()
    url = ps_deals_url(config, 0)
    query = parse_qs(urlparse(url).query)
    assert query["operationName"] == ["categoryGridRetrieve"]
    variables = parse_qs(urlparse(url).query)["variables"][0]
    assert "3f772501-f6f8-49b7-abac-874a88ca4897" in variables
    assert "productName" in variables
    assert "targetPlatforms:PS5" in variables
    assert config.ps_graphql_sha256 in query["extensions"][0]
    headers = ps_headers(config)
    assert headers["x-psn-store-locale-override"] == "en-us"
    assert config.ps_feed_url == "https://blog.playstation.com/category/ps-plus/feed/"


def test_monthly_games_from_saved_feed_skip_the_catalog():
    deals = parse_psplus_feed((FIXTURES / "psplus_feed.xml").read_bytes())
    titles = {deal.title for deal in deals}
    assert "Tony Hawk’s Pro Skater 3+4" in titles
    assert "Dragon Ball Xenoverse 2" in titles
    assert "Amnesia: The Bunker" in titles
    assert "Sniper Elite: Resistance" in titles
    assert "MLB The Show 26" in titles
    assert "Wobbly Life" in titles
    assert "Chained Echoes" in titles
    assert "Dead Island 2" in titles
    assert "Tomb Raider IV – VI Remastered" in titles
    assert "Astro Bot" not in titles
    assert all(deal.kind == "psplus" and deal.source == "psplus" for deal in deals)
    assert all("game-catalog" not in deal.url for deal in deals)
    assert len({deal.url for deal in deals}) == 5

    tony = next(deal for deal in deals if deal.title.startswith("Tony Hawk"))
    assert "PS5" in tony.platform and "PS4" in tony.platform
    assert "December 1" in tony.ends_text
    assert "January 4" in tony.ends_text
    assert "393a7151" in tony.image_url
    assert tony.url.startswith("https://blog.playstation.com/")
    assert "December" in tony.blurb
    assert passes_discount(tony, 99)

    amnesia = next(deal for deal in deals if deal.title == "Amnesia: The Bunker")
    assert amnesia.platform == "PS4"
    assert "2bb62e66" in amnesia.image_url

    sniper = next(deal for deal in deals if deal.title == "Sniper Elite: Resistance")
    assert sniper.platform == "PS5, PS4"
    assert sniper.image_url and "blog.playstation.com" in sniper.image_url
    mlb = next(deal for deal in deals if deal.title == "MLB The Show 26")
    assert mlb.platform == "PS5"
    assert mlb.image_url
    chained = next(deal for deal in deals if deal.title == "Chained Echoes")
    assert chained.platform == "PS4"
    assert chained.image_url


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
