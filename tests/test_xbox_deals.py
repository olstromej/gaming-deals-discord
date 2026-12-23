"""Xbox paid-deal parsing, filtering, end dates, and failure fallback."""

import json
from datetime import datetime, timezone

from deals_bot.cli import run
from deals_bot.collect import collect_deals
from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.filtering import choose_alerts, xbox_deal_funnel
from deals_bot.format import XBOX_COLOR, paid_roundup_embeds, store_heading
from deals_bot.schedule import format_sale_end_eastern
from deals_bot.sources.xbox import (
    merge_catalog_deals,
    parse_display_catalog,
    parse_game_deals_html,
    parse_game_deals_listing,
    parse_xbox_time,
    store_url,
)
from deals_bot.state import load_state
from tests.conftest import load_json, make_deal

ACTIVE_NOW = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)
SALE_END = datetime(2027, 1, 7, 9, 59, 59, tzinfo=timezone.utc)


def _xbox_deal(**overrides):
    base = dict(
        kind="deal",
        source="xbox",
        platform="Xbox",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        original_price_cents=5999,
        discount_percent=70,
        url="https://www.xbox.com/en-US/games/store/cyberpunk-2077/BX3M8L83BBRW",
        popularity=1,
        base_game=True,
        review_label=None,
        review_count=None,
        ends_at=SALE_END,
        key="xbox-deal:BX3M8L83BBRW:70:2027-01-07T09:59:59Z",
        external_id="BX3M8L83BBRW",
    )
    base.update(overrides)
    return make_deal(**base)


def _html_for(listing: dict) -> str:
    state = {
        "core2": {
            "channels": {
                "channelData": {
                    "BROWSE_CHANNELID=DYNAMICCHANNEL.GAMEDEALS_FILTERS=": {
                        "data": {"products": listing["products"]}
                    }
                }
            },
            "products": {"productSummaries": listing["productSummaries"]},
        }
    }
    return "<html><script>window.__PRELOADED_STATE__ = " + json.dumps(state) + ";</script></html>"


def _parsed_deals(now=ACTIVE_NOW):
    listing = parse_game_deals_listing(load_json("xbox_game_deals.json"))
    catalog = parse_display_catalog(load_json("xbox_displaycatalog.json"))
    return merge_catalog_deals(listing, catalog, now=now)


def test_game_deals_html_and_catalog_keep_discounted_xbox_games():
    listing = parse_game_deals_html(_html_for(load_json("xbox_game_deals.json")))
    catalog = parse_display_catalog(load_json("xbox_displaycatalog.json"))
    deals = merge_catalog_deals(listing, catalog, now=ACTIVE_NOW)
    titles = [deal.title for deal in deals]
    assert "NBA 2K27 Standard Edition" in titles
    assert "Cyberpunk 2077" in titles
    assert "Minecraft: Java & Bedrock Edition for PC" not in titles
    nba = next(deal for deal in deals if deal.title == "NBA 2K27 Standard Edition")
    assert nba.kind == "deal"
    assert nba.source == "xbox"
    assert nba.discount_percent == 60
    assert nba.price == "$27.99"
    assert nba.original_price == "$69.99"
    assert nba.popularity == 1
    assert nba.url == store_url(nba.title, "9NB8Z7TGS7LB")
    assert nba.url.startswith("https://www.xbox.com/en-US/games/store/")
    assert nba.url.endswith("/9NB8Z7TGS7LB")
    assert nba.ends_at == SALE_END
    assert format_sale_end_eastern(nba.ends_at) == "Jan 7, 2027 at 4:59 AM ET"
    assert nba.key.startswith("xbox-deal:9NB8Z7TGS7LB:60:")
    assert "2027-01-07T09:59:59Z" in nba.key


def test_xbox_parser_skips_dlc_currency_filler_and_expired_sales():
    listing = parse_game_deals_listing(
        {
            "products": [
                {"productId": "DLC1"},
                {"productId": "VC1"},
                {"productId": "FILLER1"},
                {"productId": "EXPIRED1"},
                {"productId": "KEEP1"},
            ],
            "productSummaries": {
                "DLC1": {
                    "title": "Cyberpunk 2077 Phantom Liberty",
                    "productKind": "Durable",
                    "productFamily": "Games",
                    "availableOn": ["XboxSeriesX"],
                    "specificPrices": {"purchaseable": []},
                },
                "VC1": {
                    "title": "NBA 2K27 Virtual Currency",
                    "productKind": "Consumable",
                    "productFamily": "Games",
                    "availableOn": ["XboxSeriesX"],
                    "specificPrices": {"purchaseable": []},
                },
                "FILLER1": {
                    "title": "Ultimate Game Bundle Filler Pack",
                    "productKind": "Game",
                    "productFamily": "Games",
                    "availableOn": ["XboxSeriesX"],
                    "specificPrices": {"purchaseable": []},
                },
                "EXPIRED1": {
                    "title": "Expired Sale",
                    "productKind": "Game",
                    "productFamily": "Games",
                    "availableOn": ["XboxSeriesX"],
                    "specificPrices": {"purchaseable": []},
                },
                "KEEP1": {
                    "title": "Halo Infinite",
                    "productKind": "Game",
                    "productFamily": "Games",
                    "availableOn": ["XboxSeriesX"],
                    "specificPrices": {"purchaseable": []},
                },
            },
        }
    )
    catalog = {
        "DLC1": _catalog_product("DLC1", "Cyberpunk 2077 Phantom Liberty", "Durable", 9.99, 39.99, "2027-01-07T09:59:59.0000000Z"),
        "VC1": _catalog_product("VC1", "NBA 2K27 Virtual Currency", "Consumable", 4.99, 9.99, "2027-01-07T09:59:59.0000000Z"),
        "FILLER1": _catalog_product("FILLER1", "Season Pass Add-On", "Game", 4.99, 19.99, "2027-01-07T09:59:59.0000000Z"),
        "EXPIRED1": _catalog_product("EXPIRED1", "Expired Sale", "Game", 9.99, 39.99, "2026-12-01T09:59:59.0000000Z"),
        "KEEP1": _catalog_product("KEEP1", "Halo Infinite", "Game", 19.99, 59.99, "2027-01-07T09:59:59.0000000Z"),
    }
    deals = merge_catalog_deals(listing, catalog, now=ACTIVE_NOW)
    assert [deal.title for deal in deals] == ["Halo Infinite"]
    assert deals[0].ends_at == SALE_END


def test_xbox_funnel_caps_at_three_and_requires_a_strong_discount():
    deals = _parsed_deals()
    picked, notes = xbox_deal_funnel(deals, Config())
    assert len(picked) == 3
    assert [deal.title for deal in picked] == [
        "NBA 2K27 Standard Edition",
        "EA SPORTS FC™ 27 Standard Edition XBOX One & XBOX Series X|S",
        "EA SPORTS™ Madden NFL 27",
    ]
    assert "Call of Duty®: Modern Warfare® 4" not in {deal.title for deal in picked}
    assert "Minecraft" not in {deal.title for deal in picked}
    assert "ranked by Xbox Game Deals position" in "\n".join(notes)
    capped = choose_alerts(deals, Config(enable_deals=True, xbox_max_deals=3))
    assert [deal.title for deal in capped if deal.source == "xbox"] == [deal.title for deal in picked]


def test_xbox_end_dates_parse_store_and_catalog_formats():
    assert parse_xbox_time("01/07/2027 09:59:59") == SALE_END
    assert parse_xbox_time("2027-01-07T09:59:59.0000000Z") == SALE_END
    embed = paid_roundup_embeds([_xbox_deal()])[0]
    assert embed["title"] == store_heading("Xbox Top Deals")
    assert embed["color"] == XBOX_COLOR == 0x107C10
    assert "[Cyberpunk 2077](https://www.xbox.com/en-US/games/store/cyberpunk-2077/BX3M8L83BBRW) — **$17.99** ~~$59.99~~ `-70%`" in embed["description"]
    assert "#1 Game Deal · Ends Jan 7, 2027 at 4:59 AM ET" in embed["description"]
    assert embed["footer"]["text"] == "Xbox Store US"


def test_malformed_xbox_payloads_raise_a_source_error():
    try:
        parse_game_deals_html("<html>no store data</html>")
    except DealsError as exc:
        assert "xbox" in str(exc).casefold()
    else:
        raise AssertionError("expected a source error")
    try:
        parse_display_catalog({"Products": None})
    except DealsError as exc:
        assert "displaycatalog" in str(exc).casefold() or "products" in str(exc).casefold()
    else:
        raise AssertionError("expected a source error")


def test_xbox_failure_does_not_drop_other_store_alerts(monkeypatch, capsys):
    steam = make_deal(title="Steam Sale", key="steam-deal:1:1")
    monkeypatch.setattr("deals_bot.collect.fetch_steam_free", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_deals", lambda client, config: [steam])
    monkeypatch.setattr("deals_bot.collect.fetch_psplus", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_ps_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_epic", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", lambda client, config: [])

    def boom(client, config):
        raise DealsError("Xbox Game Deals channel was missing")

    monkeypatch.setattr("deals_bot.collect.fetch_xbox_deals", boom)
    monkeypatch.setattr("deals_bot.collect.fetch_steam_playtests", lambda client, config: [])
    deals = collect_deals(Config(), client=None)
    assert [deal.title for deal in deals] == ["Steam Sale"]
    assert deals.failed == {"xbox_deals"}
    err = capsys.readouterr().err
    assert "Xbox Store paid deals were not available" in err


def test_xbox_fetch_failure_keeps_still_valid_xbox_deals(tmp_path):
    from tests.test_cleanup import ENV, PAID_ID, CleanupClient, _record, _write_tracked

    state = tmp_path / "seen.json"
    xbox = _xbox_deal()
    steam = make_deal(
        kind="deal",
        source="steam",
        key="steam-deal:1091500:1799085600",
        title="Cyberpunk 2077 Steam",
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
    )
    _write_tracked(state, [_record(PAID_ID, [steam, xbox], "https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-paid.png")], [steam, xbox])
    client = CleanupClient()

    def fetch(config, client):
        from deals_bot.collect import ScanResult, XBOX_DEALS

        return ScanResult([steam], failed={XBOX_DEALS})

    assert run(["--state", str(state)], ENV, client, fetch) == 0
    loaded = load_state(state)
    titles = [deal["title"] for deal in loaded.messages[PAID_ID]["deals"]]
    assert "Cyberpunk 2077 Steam" in titles
    assert "Cyberpunk 2077" in titles
    assert loaded.last_full_check is None


def _catalog_product(product_id, title, kind, sale, original, end):
    return {
        "ProductId": product_id,
        "ProductKind": kind,
        "ProductType": "Game" if kind == "Game" else kind,
        "ProductFamily": "Games",
        "PreferredSkuId": "0010",
        "Properties": {"IsDemo": False},
        "LocalizedProperties": [{"ProductTitle": title}],
        "DisplaySkuAvailabilities": [
            {
                "Sku": {
                    "SkuId": "0010",
                    "SkuType": "full",
                    "Properties": {"IsTrial": False},
                },
                "Availabilities": [
                    {
                        "Actions": ["Purchase"],
                        "AvailabilityId": "AVAIL",
                        "Conditions": {
                            "EndDate": end,
                            "StartDate": "2026-12-16T20:00:00.0000000Z",
                            "ClientConditions": {
                                "AllowedPlatforms": [{"PlatformName": "Windows.Xbox"}]
                            },
                        },
                        "OrderManagementData": {
                            "Price": {
                                "CurrencyCode": "USD",
                                "ListPrice": sale,
                                "MSRP": original,
                            }
                        },
                    }
                ],
            }
        ],
    }
