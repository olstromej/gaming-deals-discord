"""Steam search HTML and store-query fixtures."""

import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urlparse

from deals_bot.config import Config
from deals_bot.filtering import passes_discount
from deals_bot.sources.steam import (
    parse_search_html,
    parse_store_items,
    steam_free_url,
    steam_query_url,
    steam_topseller_url,
)
from tests.conftest import FIXTURES, load_json


def test_free_search_url_is_games_only():
    url = steam_free_url(Config(), 0)
    query = parse_qs(urlparse(url).query)
    assert query["maxprice"] == ["free"]
    assert query["specials"] == ["1"]
    assert query["category1"] == ["998"]
    assert query["hidef2p"] == ["1"]
    assert query["cc"] == ["US"]
    assert query["infinite"] == ["1"]


def test_topseller_url_uses_the_global_chart():
    url = steam_topseller_url(Config(), 0, 50)
    query = parse_qs(urlparse(url).query)
    assert query["filter"] == ["globaltopsellers"]
    assert query["category1"] == ["998"]
    assert query["infinite"] == ["1"]
    assert query["cc"] == ["US"]


def test_query_url_asks_for_stable_discounted_games():
    url = steam_query_url(Config(steam_min_discount_percent=50, steam_page_size=100), 0)
    raw = parse_qs(urlparse(url).query)["input_json"][0]
    payload = json.loads(unquote(raw))
    assert payload["query"]["sort"] == 1
    assert payload["query"]["count"] == 100
    assert payload["query"]["filters"]["price_filters"]["min_discount_percent"] == 50
    types = payload["query"]["filters"]["type_filters"]
    assert types["include_games"] is True
    assert types["include_dlc"] is False
    assert types["include_software"] is False
    assert types["include_music"] is False
    assert payload["data_request"]["include_reviews"] is True
    assert payload["context"]["country_code"] == "US"


def test_parse_saved_free_search_html():
    # Saved from the live free-specials search on 2026-12-13. That response
    # includes non-game packs; the live request adds category1=998 so those
    # packs are not fetched. The HTML shape is what the parser has to read.
    payload = load_json("steam_search_free.json")
    deals = parse_search_html(payload["results_html"])
    by_title = {deal.title: deal for deal in deals}
    assert len(deals) == 2
    ishizuchi = by_title["World of Warships — Starter Pack: Ishizuchi"]
    assert ishizuchi.kind == "free_to_keep"
    assert ishizuchi.discount_percent == 100
    assert ishizuchi.original_price == "$24.20"
    assert ishizuchi.price_line == "Free (was $24.20, 100% off)"
    assert ishizuchi.url == "https://store.steampowered.com/app/844890"
    assert ishizuchi.image_url.startswith("https://")
    assert "Costume Pack" in by_title["Edge of Memories - Legacy Costume Pack"].title
    assert all(passes_discount(deal, 75) for deal in deals)


def test_search_parser_ignores_partial_discounts_and_non_apps():
    html = """
    <a href="https://store.steampowered.com/app/10/Half/?snr=1">
      <span class="title">Not Free</span>
      <div data-price-final="499" data-discount="50">
        <div class="discount_original_price">$9.99</div>
      </div>
    </a>
    <a href="https://store.steampowered.com/sub/20/Pack/">
      <span class="title">Free Package</span>
      <div data-price-final="0" data-discount="100"></div>
    </a>
    """
    assert parse_search_html(html) == []
    assert parse_search_html("<!-- List Items --><!-- End List Items -->") == []


def test_parse_saved_store_query_and_filter_discount():
    payload = load_json("steam_query.json")
    deals = parse_store_items(payload)
    by_id = {deal.external_id: deal for deal in deals}
    wild = by_id["1287250"]
    assert wild.title == "! Wild Russia !"
    assert wild.discount_percent == 94
    assert wild.price == "$1.19"
    assert wild.original_price == "$19.99"
    assert wild.ends_at == datetime.fromtimestamp(1797444000, timezone.utc)
    assert wild.key == "steam-deal:1287250:1797444000"
    assert wild.url == "https://store.steampowered.com/app/1287250"
    assert "1287250" in wild.image_url
    hack = by_id["525480"]
    assert hack.discount_percent == 90
    assert hack.ends_at == datetime.fromtimestamp(1797530400, timezone.utc)
    assert all(passes_discount(deal, 75) for deal in deals)

    low = json.loads(json.dumps(payload["response"]["store_items"][0]))
    low["appid"] = 42
    low["id"] = 42
    low["name"] = "Below Threshold"
    low["best_purchase_option"]["discount_pct"] = 40
    low["best_purchase_option"]["formatted_final_price"] = "$11.99"
    parsed = parse_store_items({"response": {"store_items": [low]}})
    assert parsed[0].discount_percent == 40
    assert not passes_discount(parsed[0], 75)
    assert passes_discount(parsed[0], 40)

    hidden = json.loads(json.dumps(low))
    hidden["visible"] = False
    assert parse_store_items({"response": {"store_items": [hidden]}}) == []


def test_query_fixture_file_is_the_saved_response():
    raw = (FIXTURES / "steam_query.json").read_text(encoding="utf-8")
    assert "total_matching_records" in raw
    assert ".hack//G.U. Last Recode" in raw
