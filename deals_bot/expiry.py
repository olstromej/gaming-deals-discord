"""Decide whether a posted deal is still on offer.

A known end time is enough to retire a deal. PlayStation Store deals have no
end time in the deals grid, so each product page is checked on its own.
Failed requests, empty pages, and missing products leave the deal up.
Dropping out of a top-seller list or a ranking filter is not an ended deal.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from deals_bot.config import Config
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.prices import price_to_cents
from deals_bot.sources.epic import EPIC_GRAPHQL_URL
from deals_bot.sources.playtests import live_playtest_state
from deals_bot.sources.xbox import catalog_offer, parse_display_catalog
from deals_bot.tracking import parse_time

PACIFIC = ZoneInfo("America/Los_Angeles")

_WINDOW = re.compile(
    r"(?:from\s+)?"
    r"(?:[A-Za-z]+,?\s+)?"
    r"(?P<start_month>[A-Za-z]+)\s+(?P<start_day>\d{1,2})"
    r"\s+(?:to|until)\s+"
    r"(?:[A-Za-z]+,?\s+)?"
    r"(?P<end_month>[A-Za-z]+)\s+(?P<end_day>\d{1,2})",
    re.IGNORECASE,
)
_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
_STEAM_KEY_END = re.compile(r"^steam-deal:[^:]+:(\d+)$")
_EPIC_CATALOG_QUERY = """
query catalogQuery($namespace: String!, $id: String!, $country: String!) {
  Catalog {
    catalogOffer(namespace: $namespace, id: $id, locale: "en-US") {
      title
      id
      namespace
      price(country: $country) {
        totalPrice {
          discountPrice
          originalPrice
          fmtPrice(locale: "en-US") { originalPrice discountPrice }
        }
        lineOffers { appliedRules { endDate } }
      }
      promotions {
        promotionalOffers {
          promotionalOffers { startDate endDate }
        }
      }
    }
  }
}
"""
_SCRIPT_TAG = re.compile(r"<script[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)


def known_end(deal: Deal) -> datetime | None:
    """Return the posted end instant when the snapshot already knows one."""

    if deal.kind == "psplus":
        return psplus_window_end(deal)
    if deal.ends_at is not None:
        ends = deal.ends_at
        if ends.tzinfo is None:
            ends = ends.replace(tzinfo=timezone.utc)
        return ends.astimezone(timezone.utc)
    matched = _STEAM_KEY_END.match(deal.key or "")
    if matched:
        stamp = int(matched.group(1))
        if stamp > 0:
            return datetime.fromtimestamp(stamp, timezone.utc)
    if deal.source in {"epic", "xbox"} and deal.key:
        tail = deal.key.rsplit(":", 1)[-1]
        parsed = parse_time(tail)
        if parsed is not None:
            return parsed
    return None


def psplus_window_end(deal: Deal) -> datetime | None:
    """US PlayStation Plus monthly games stay claimable past the blog's last day.

    The blog window is a date range such as "Tuesday, December 1 to Monday
    January 4", with no hour and no time zone. The US store page for those
    games ends the offer at 9:00 AM Pacific on the next calendar day
    (5:00 PM UTC in winter). Cleanup waits until that store cutoff so the
    month is not removed on the announced last day, or overnight after it.
    """

    label = deal.ends_label or ""
    matched = _WINDOW.search(label)
    if not matched:
        return None
    start_month = _MONTHS.get(matched.group("start_month").casefold())
    end_month = _MONTHS.get(matched.group("end_month").casefold())
    if start_month is None or end_month is None:
        return None
    year = _psplus_year(deal)
    if year is None:
        return None
    end_year = year + 1 if end_month < start_month else year
    try:
        last_day = date(end_year, end_month, int(matched.group("end_day")))
    except ValueError:
        return None
    cutoff_day = last_day + timedelta(days=1)
    local = datetime(
        cutoff_day.year,
        cutoff_day.month,
        cutoff_day.day,
        9,
        0,
        tzinfo=PACIFIC,
    )
    return local.astimezone(timezone.utc)


def _psplus_year(deal: Deal) -> int | None:
    matched = re.search(r"psplus:(\d{4})-", deal.key or "")
    if matched:
        return int(matched.group(1))
    matched = re.search(r"/(\d{4})/", deal.url or "")
    if matched:
        return int(matched.group(1))
    matched = re.search(r"(20\d{2})", deal.title or "")
    if matched:
        return int(matched.group(1))
    return None


def lookup_offer_end(
    deal: Deal,
    client: HttpClient | None,
    config: Config,
) -> datetime | None:
    """Read a live offer end from the store page. None means unknown; never guess."""

    if client is None:
        return None
    try:
        live = _live_offer(deal, client, config)
    except Exception as exc:
        print(
            f"Could not read the sale end for {deal.title}: {exc}",
            file=sys.stderr,
        )
        return None
    if not live:
        return None
    ends = live.get("ends_at")
    if not isinstance(ends, datetime):
        return None
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=timezone.utc)
    return ends.astimezone(timezone.utc)


def deal_has_ended(
    deal: Deal,
    *,
    now: datetime,
    client: HttpClient | None,
    config: Config,
) -> bool:
    """True only when the deal is reliably over. Unsure means keep it."""

    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    ends = known_end(deal)
    if ends is not None and now >= ends:
        return True
    if deal.kind == "psplus":
        return False
    if deal.kind == "playtest":
        if client is None:
            return False
        live = live_playtest_state(client, deal.external_id or "")
        if live is None:
            return False
        ends = live.get("ends_at")
        if isinstance(ends, datetime) and now >= ends:
            return True
        return live.get("open") is False
    if client is None:
        return False
    try:
        live = _live_offer(deal, client, config)
    except Exception as exc:
        print(
            f"Could not confirm whether {deal.title} is still on offer: {exc}",
            file=sys.stderr,
        )
        return False
    if live is None:
        return False
    return _live_offer_ended(deal, live, now)


def _live_offer_ended(deal: Deal, live: dict, now: datetime) -> bool:
    ends = live.get("ends_at")
    if isinstance(ends, datetime) and now >= ends:
        return True
    posted = price_to_cents(deal.price)
    current = live.get("price_cents")
    if deal.kind == "free_to_keep":
        if live.get("free") is False:
            return True
        if isinstance(current, int) and current > 0:
            return True
        return False
    if deal.kind == "playtest":
        return live.get("open") is False
    if live.get("on_sale") is False:
        return True
    if isinstance(current, int) and isinstance(posted, int) and current > posted:
        return True
    return False


def _live_offer(deal: Deal, client: HttpClient, config: Config) -> dict | None:
    if deal.kind == "playtest":
        live = live_playtest_state(client, deal.external_id or "")
        if live is None:
            return None
        return {
            "price_cents": None,
            "ends_at": live.get("ends_at"),
            "free": False,
            "on_sale": live.get("open") is True,
            "open": live.get("open"),
        }
    if deal.source == "steam":
        return _steam_offer(deal, client, config)
    if deal.source == "ps_store":
        return _playstation_offer(deal, client, config)
    if deal.source == "epic":
        return _epic_offer(deal, client)
    if deal.source == "xbox":
        return _xbox_offer(deal, client)
    return None


def _steam_offer(deal: Deal, client: HttpClient, config: Config) -> dict | None:
    appid = deal.external_id or _steam_appid(deal.url)
    if not appid or not str(appid).isdigit():
        return None
    payload = {
        "ids": [{"appid": int(appid)}],
        "context": {
            "language": config.steam_language,
            "country_code": config.steam_country,
            "steam_realm": 1,
        },
        "data_request": {
            "include_all_purchase_options": True,
            "include_basic_info": True,
        },
    }
    encoded = urllib.parse.quote(json.dumps(payload, separators=(",", ":")))
    url = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json=" + encoded
    if not hasattr(client, "get_json"):
        return None
    response = client.get_json(url)
    if not isinstance(response, dict):
        return None
    items = (response.get("response") or {}).get("store_items") or []
    if not isinstance(items, list) or not items:
        return None
    item = None
    for candidate in items:
        if not isinstance(candidate, dict):
            continue
        found = candidate.get("appid") or candidate.get("id")
        if str(found) == str(appid):
            item = candidate
            break
    if item is None:
        return None
    if item.get("success") in (0, False):
        return None
    option = item.get("best_purchase_option") or {}
    if not isinstance(option, dict) or not option:
        return None
    final_cents = _as_int(option.get("final_price_in_cents"))
    original_cents = _as_int(option.get("original_price_in_cents"))
    percent = _as_int(option.get("discount_pct")) or 0
    stamps = []
    for discount in option.get("active_discounts") or []:
        if isinstance(discount, dict):
            stamp = _as_int(discount.get("discount_end_date"))
            if stamp and stamp > 0:
                stamps.append(stamp)
    ends_at = datetime.fromtimestamp(min(stamps), timezone.utc) if stamps else None
    free = final_cents == 0 and (original_cents or 0) > 0
    on_sale = free or percent > 0 or (
        final_cents is not None
        and original_cents is not None
        and final_cents < original_cents
    )
    return {
        "price_cents": final_cents,
        "ends_at": ends_at,
        "free": free,
        "on_sale": on_sale,
    }


def _playstation_offer(deal: Deal, client: HttpClient, config: Config) -> dict | None:
    product_id = deal.external_id or _ps_product_id(deal.url)
    if not product_id:
        return None
    if not hasattr(client, "get_bytes"):
        return None
    url = f"https://store.playstation.com/{config.ps_locale}/product/{product_id}"
    html = client.get_bytes(
        url,
        headers={
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    ).decode("utf-8", "replace")
    if not html.strip():
        return None
    offers = _ps_purchase_offers(html, product_id)
    if not offers:
        return None
    posted = price_to_cents(deal.price)
    chosen = None
    if posted is not None:
        for offer in offers:
            if offer.get("price_cents") == posted:
                chosen = offer
                break
    if chosen is None:
        chosen = offers[0]
    return chosen


def _ps_purchase_offers(html: str, product_id: str) -> list[dict]:
    offers: list[dict] = []
    for match in _SCRIPT_TAG.finditer(html or ""):
        raw = match.group(1).strip()
        if "GameCTA" not in raw or product_id not in raw or not raw.startswith("{"):
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        cache = payload.get("cache") if isinstance(payload, dict) else None
        if not isinstance(cache, dict):
            continue
        for key, value in cache.items():
            if not isinstance(value, dict) or value.get("__typename") != "GameCTA":
                continue
            if product_id not in str(key) and product_id not in str(value.get("id") or ""):
                continue
            local = value.get("local") if isinstance(value.get("local"), dict) else {}
            if str(local.get("ctaType") or "") != "purchase":
                continue
            price_text = str(local.get("priceOrText") or "")
            if "included" in price_text.casefold() or "ea play" in price_text.casefold():
                continue
            cents = price_to_cents(price_text)
            if cents is None:
                continue
            original = price_to_cents(local.get("originalPrice"))
            ends_at = parse_time(local.get("offerAvailability"))
            free = cents == 0
            on_sale = free or (original is not None and cents < original)
            offers.append(
                {
                    "price_cents": cents,
                    "ends_at": ends_at,
                    "free": free,
                    "on_sale": on_sale,
                    "sku": str(key),
                }
            )
    # Prefer the ordinary add-to-cart offer over other purchase buttons.
    offers.sort(key=lambda item: (0 if "ADD_TO_CART" in item.get("sku", "") else 1, item.get("sku", "")))
    return offers


def _epic_offer(deal: Deal, client: HttpClient) -> dict | None:
    namespace, offer_id = _epic_ids(deal)
    if not namespace or not offer_id:
        return None
    body = {
        "query": _EPIC_CATALOG_QUERY,
        "variables": {"namespace": namespace, "id": offer_id, "country": "US"},
    }
    if hasattr(client, "post_json_data"):
        payload = client.post_json_data(EPIC_GRAPHQL_URL, body)
    elif hasattr(client, "post_json"):
        response = client.post_json(EPIC_GRAPHQL_URL, body)
        payload = response
    else:
        return None
    if not isinstance(payload, dict) or payload.get("errors") and not payload.get("data"):
        return None
    catalog = ((payload.get("data") or {}).get("Catalog") or {}).get("catalogOffer")
    if not isinstance(catalog, dict):
        return None
    price = catalog.get("price") if isinstance(catalog.get("price"), dict) else {}
    total = price.get("totalPrice") if isinstance(price.get("totalPrice"), dict) else {}
    sale_cents = _as_int(total.get("discountPrice"))
    original_cents = _as_int(total.get("originalPrice"))
    ends = []
    promotions = catalog.get("promotions") if isinstance(catalog.get("promotions"), dict) else {}
    for group in promotions.get("promotionalOffers") or []:
        if not isinstance(group, dict):
            continue
        for offer in group.get("promotionalOffers") or []:
            if isinstance(offer, dict):
                parsed = parse_time(offer.get("endDate"))
                if parsed is not None:
                    ends.append(parsed)
    for line in price.get("lineOffers") or []:
        if not isinstance(line, dict):
            continue
        for rule in line.get("appliedRules") or []:
            if isinstance(rule, dict):
                parsed = parse_time(rule.get("endDate"))
                if parsed is not None:
                    ends.append(parsed)
    ends_at = min(ends) if ends else None
    free = sale_cents == 0
    on_sale = free or (
        sale_cents is not None
        and original_cents is not None
        and original_cents > 0
        and sale_cents < original_cents
    )
    return {
        "price_cents": sale_cents,
        "ends_at": ends_at,
        "free": free,
        "on_sale": on_sale,
    }


def _xbox_offer(deal: Deal, client: HttpClient) -> dict | None:
    product_id = deal.external_id or _xbox_product_id(deal.url)
    if not product_id:
        return None
    if not hasattr(client, "get_json"):
        return None
    url = (
        "https://displaycatalog.mp.microsoft.com/v7.0/products/"
        f"{product_id}?market=US&languages=en-US&fieldsTemplate=Details"
    )
    payload = client.get_json(url)
    products = parse_display_catalog(payload)
    product = products.get(product_id)
    if product is None and len(products) == 1:
        product = next(iter(products.values()))
    if not isinstance(product, dict):
        return None
    offer = catalog_offer(product)
    if offer is None:
        return {
            "price_cents": None,
            "ends_at": None,
            "free": False,
            "on_sale": False,
        }
    sale_cents = _as_int(round(float(offer["sale_price"]) * 100))
    original_cents = _as_int(round(float(offer["original_price"]) * 100))
    ends_at = offer.get("ends_at")
    on_sale = (
        sale_cents is not None
        and original_cents is not None
        and original_cents > 0
        and sale_cents < original_cents
    )
    return {
        "price_cents": sale_cents,
        "ends_at": ends_at,
        "free": sale_cents == 0,
        "on_sale": on_sale,
    }


def _xbox_product_id(url: str) -> str | None:
    matched = re.search(
        r"(?:xbox\.com/[^/]+/games/store/[^/]+/|microsoft\.com/store/productId/)([A-Za-z0-9]+)",
        url or "",
        re.IGNORECASE,
    )
    return matched.group(1) if matched else None


def _epic_ids(deal: Deal) -> tuple[str | None, str | None]:
    external = deal.external_id or ""
    if ":" in external:
        namespace, offer_id = external.split(":", 1)
        if namespace and offer_id:
            return namespace, offer_id
    parts = (deal.key or "").split(":")
    # epic:{namespace}:{offer}:{start}:{end} or epic-deal:{namespace}:{offer}:{pct}:{end}
    if len(parts) >= 3 and parts[0] in {"epic", "epic-deal"}:
        return parts[1], parts[2]
    return None, None


def _steam_appid(url: str) -> str | None:
    matched = re.search(r"store\.steampowered\.com/app/(\d+)", url or "")
    return matched.group(1) if matched else None


def _ps_product_id(url: str) -> str | None:
    matched = re.search(r"store\.playstation\.com/[^/]+/product/([^/?#]+)", url or "")
    return matched.group(1) if matched else None


def _as_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None
