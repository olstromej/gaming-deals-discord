"""US Xbox / Microsoft Store paid deals from public store pages and DisplayCatalog."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.steam import clean_title

XBOX_DEALS_URL = "https://www.xbox.com/en-US/games/browse/DynamicChannel.GameDeals"
XBOX_STORE = "https://www.xbox.com/en-US/games/store"
DISPLAY_CATALOG = "https://displaycatalog.mp.microsoft.com/v7.0/products"
CHANNEL_ID = "BROWSE_CHANNELID=DYNAMICCHANNEL.GAMEDEALS_FILTERS="
CATALOG_BATCH = 20
_XBOX_PLATFORMS = {"XboxOne", "XboxSeriesX", "XboxSeries", "Xbox"}
_CATALOG_XBOX = {"Windows.Xbox"}
_FILLER_TITLE = re.compile(
    r"\b("
    r"currency|v-?bucks|wallet|gift\s*card|points|coins|credits|"
    r"season\s*pass|dlc|add-?ons?|soundtrack|expansion\s*pass"
    r")\b",
    re.IGNORECASE,
)
_PRELOADED = "window.__PRELOADED_STATE__"
_FAR_FUTURE_YEAR = 9990


def xbox_deals_url() -> str:
    """Public US Xbox Game Deals browse page. No login or API key."""

    return XBOX_DEALS_URL


def display_catalog_url(product_ids: list[str]) -> str:
    ids = ",".join(product_ids)
    return (
        f"{DISPLAY_CATALOG}?bigIds={ids}&market=US&languages=en-US&fieldsTemplate=Details"
    )


def fetch_xbox_deals(client: HttpClient, config: Config) -> list[Deal]:
    """Paid Xbox discounts from the US Game Deals channel, confirmed in DisplayCatalog."""

    if not config.enable_deals:
        print("Paid Xbox deal alerts are off (enable_deals is false).", file=sys.stderr)
        return []
    print("Fetching Xbox Game Deals...", file=sys.stderr)
    html = _deals_html(client)
    listing = parse_game_deals_html(html)
    catalog = _catalog_products(client, [row["product_id"] for row in listing], config)
    deals = merge_catalog_deals(listing, catalog)
    print(f"Xbox Game Deals rows: {len(deals)}", file=sys.stderr)
    return deals


def parse_game_deals_html(html: str) -> list[dict]:
    """Read ranked Game Deals rows from the public Xbox browse page."""

    state = _preloaded_state(html)
    core = state.get("core2") if isinstance(state, dict) else None
    if not isinstance(core, dict):
        raise DealsError("Xbox Game Deals page was missing store data")
    channels = core.get("channels") if isinstance(core.get("channels"), dict) else {}
    channel_data = channels.get("channelData") if isinstance(channels.get("channelData"), dict) else {}
    channel = channel_data.get(CHANNEL_ID)
    if not isinstance(channel, dict):
        raise DealsError("Xbox Game Deals channel was missing")
    data = channel.get("data") if isinstance(channel.get("data"), dict) else {}
    products = data.get("products")
    if not isinstance(products, list):
        raise DealsError("Xbox Game Deals channel was missing products")
    summaries = ((core.get("products") or {}).get("productSummaries") if isinstance(core.get("products"), dict) else None)
    if not isinstance(summaries, dict):
        raise DealsError("Xbox Game Deals page was missing product summaries")
    return parse_game_deals_listing({"products": products, "productSummaries": summaries})


def parse_game_deals_listing(payload: object) -> list[dict]:
    """Turn a Game Deals listing into ranked candidate rows."""

    if not isinstance(payload, dict):
        raise DealsError("Xbox Game Deals listing was not a JSON object")
    products = payload.get("products")
    summaries = payload.get("productSummaries")
    if not isinstance(products, list):
        raise DealsError("Xbox Game Deals listing was missing products")
    if not isinstance(summaries, dict):
        raise DealsError("Xbox Game Deals listing was missing product summaries")
    rows: list[dict] = []
    seen: set[str] = set()
    for rank, item in enumerate(products, start=1):
        product_id = ""
        if isinstance(item, dict):
            product_id = str(item.get("productId") or "").strip()
        elif isinstance(item, str):
            product_id = item.strip()
        if not product_id or product_id in seen:
            continue
        summary = summaries.get(product_id)
        if not isinstance(summary, dict):
            continue
        seen.add(product_id)
        rows.append(_listing_row(product_id, summary, rank))
    return rows


def merge_catalog_deals(
    listing: list[dict],
    catalog: dict[str, dict],
    now: datetime | None = None,
) -> list[Deal]:
    """Keep Game Deals rows that DisplayCatalog still shows as paid Xbox sales."""

    now = _aware(now or datetime.now(timezone.utc))
    deals: list[Deal] = []
    seen: set[str] = set()
    for row in listing:
        product = catalog.get(row["product_id"])
        if not isinstance(product, dict):
            continue
        deal = _deal_from_row(row, product, now)
        if deal is None or deal.key in seen:
            continue
        seen.add(deal.key)
        deals.append(deal)
    return deals


def parse_display_catalog(payload: object) -> dict[str, dict]:
    """Index DisplayCatalog products by product id."""

    if not isinstance(payload, dict):
        raise DealsError("Xbox DisplayCatalog response was not a JSON object")
    products = payload.get("Products")
    if products is None and isinstance(payload.get("Product"), dict):
        products = [payload["Product"]]
    if not isinstance(products, list):
        raise DealsError("Xbox DisplayCatalog response was missing products")
    indexed: dict[str, dict] = {}
    for product in products:
        if not isinstance(product, dict):
            continue
        product_id = str(product.get("ProductId") or "").strip()
        if product_id:
            indexed[product_id] = product
    return indexed


def catalog_offer(product: dict, now: datetime | None = None) -> dict | None:
    """Current paid US purchase offer from a DisplayCatalog product."""

    now = _aware(now or datetime.now(timezone.utc))
    preferred = str(product.get("PreferredSkuId") or "").strip()
    chosen = None
    for sku in product.get("DisplaySkuAvailabilities") or []:
        if not isinstance(sku, dict):
            continue
        sku_obj = sku.get("Sku") if isinstance(sku.get("Sku"), dict) else {}
        if str(sku_obj.get("SkuType") or "").casefold() == "trial":
            continue
        if (sku_obj.get("Properties") or {}).get("IsTrial") is True:
            continue
        sku_id = str(sku_obj.get("SkuId") or "").strip()
        for availability in sku.get("Availabilities") or []:
            offer = _availability_offer(availability, now)
            if offer is None:
                continue
            offer["sku_id"] = sku_id
            offer["preferred"] = bool(preferred and sku_id == preferred)
            if chosen is None or _better_offer(offer, chosen):
                chosen = offer
    return chosen


def store_url(title: str, product_id: str) -> str:
    slug = store_slug(title)
    return f"{XBOX_STORE}/{slug}/{product_id}"


def store_slug(title: str) -> str:
    text = (title or "").casefold()
    for mark in ("™", "®", "©"):
        text = text.replace(mark, "")
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "game"


def parse_xbox_time(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}", text):
        try:
            parsed = datetime.strptime(text, "%m/%d/%Y %H:%M:%S")
        except ValueError:
            return None
        return parsed.replace(tzinfo=timezone.utc)
    text = text.replace("Z", "+00:00")
    text = re.sub(r"\.(\d{6})\d+", r".\1", text)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _aware(parsed)


def _deals_html(client: HttpClient) -> str:
    if hasattr(client, "get_bytes"):
        raw = client.get_bytes(
            xbox_deals_url(),
            headers={
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        return raw.decode("utf-8", "replace")
    raise DealsError("Xbox Game Deals page could not be read")


def _catalog_products(client: HttpClient, product_ids: list[str], config: Config) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    unique = [product_id for product_id in product_ids if product_id]
    if not unique:
        return indexed
    for start in range(0, len(unique), CATALOG_BATCH):
        batch = unique[start : start + CATALOG_BATCH]
        payload = client.get_json(display_catalog_url(batch))
        indexed.update(parse_display_catalog(payload))
        if config.request_pause_seconds and start + CATALOG_BATCH < len(unique):
            client.pause(config.request_pause_seconds)
    if not indexed:
        raise DealsError("Xbox DisplayCatalog returned no products")
    return indexed


def _preloaded_state(html: str) -> dict:
    text = html or ""
    marker = text.find(_PRELOADED)
    if marker < 0:
        raise DealsError("Xbox Game Deals page was missing store data")
    start = text.find("{", marker)
    if start < 0:
        raise DealsError("Xbox Game Deals page was missing store data")
    depth = 0
    for index, char in enumerate(text[start:], start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    payload = json.loads(text[start : index + 1])
                except json.JSONDecodeError as exc:
                    raise DealsError("Xbox Game Deals page data was not valid JSON") from exc
                if not isinstance(payload, dict):
                    raise DealsError("Xbox Game Deals page data was not a JSON object")
                return payload
    raise DealsError("Xbox Game Deals page data was truncated")


def _listing_row(product_id: str, summary: dict, rank: int) -> dict:
    title = clean_title(str(summary.get("title") or ""))
    price = _purchase_price(summary)
    return {
        "product_id": product_id,
        "title": title,
        "rank": rank,
        "product_kind": str(summary.get("productKind") or ""),
        "product_family": str(summary.get("productFamily") or ""),
        "available_on": [str(item) for item in (summary.get("availableOn") or []) if item],
        "sale_price": price.get("sale_price"),
        "original_price": price.get("original_price"),
        "ends_at": price.get("ends_at"),
        "currency": price.get("currency"),
    }


def _purchase_price(summary: dict) -> dict:
    prices = summary.get("specificPrices") if isinstance(summary.get("specificPrices"), dict) else {}
    purchaseable = prices.get("purchaseable") if isinstance(prices.get("purchaseable"), list) else []
    chosen = None
    for item in purchaseable:
        if not isinstance(item, dict):
            continue
        sale = _as_float(item.get("listPrice"))
        original = _as_float(item.get("msrp"))
        currency = str(item.get("currency") or "USD").upper()
        if currency and currency != "USD":
            continue
        if sale is None or original is None:
            continue
        candidate = {
            "sale_price": sale,
            "original_price": original,
            "ends_at": parse_xbox_time(item.get("endDateUtc")),
            "currency": currency or "USD",
        }
        if chosen is None or sale < chosen["sale_price"]:
            chosen = candidate
    return chosen or {}


def _deal_from_row(row: dict, product: dict | None, now: datetime) -> Deal | None:
    localized = product.get("LocalizedProperties") if isinstance(product.get("LocalizedProperties"), list) else []
    catalog_title = ""
    if localized and isinstance(localized[0], dict):
        catalog_title = str(localized[0].get("ProductTitle") or "")
    title = clean_title(catalog_title or str(row.get("title") or ""))
    product_id = row["product_id"]
    if not title or not product_id:
        return None
    if not _is_full_game(row, product):
        return None
    if _FILLER_TITLE.search(title):
        return None
    if not _available_on_xbox(row, product):
        return None
    offer = catalog_offer(product, now)
    if offer is None:
        return None
    sale = offer.get("sale_price")
    original = offer.get("original_price")
    ends_at = offer.get("ends_at")
    if sale is None or original is None:
        return None
    if original <= 0 or sale <= 0 or sale >= original:
        return None
    if ends_at is None or ends_at.year >= _FAR_FUTURE_YEAR or ends_at <= now:
        return None
    sale_cents = _dollars_to_cents(sale)
    original_cents = _dollars_to_cents(original)
    if sale_cents is None or original_cents is None or original_cents <= 0:
        return None
    percent = int(round((1 - (sale_cents / original_cents)) * 100))
    if percent <= 0 or percent >= 100:
        return None
    end_key = ends_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return Deal(
        key=f"xbox-deal:{product_id}:{percent}:{end_key}",
        external_id=product_id,
        title=title,
        platform="Xbox",
        source="xbox",
        kind="deal",
        price=_money(sale_cents),
        original_price=_money(original_cents),
        discount_percent=percent,
        ends_at=ends_at,
        ends_label=None,
        url=store_url(title, product_id),
        image_url=None,
        blurb="Xbox Store deal.",
        original_price_cents=original_cents,
        base_game=True,
        popularity=row.get("rank"),
    )


def _is_full_game(row: dict, product: dict | None) -> bool:
    kind = str((product or {}).get("ProductKind") or row.get("product_kind") or "")
    family = str((product or {}).get("ProductFamily") or row.get("product_family") or "")
    product_type = str((product or {}).get("ProductType") or "")
    if kind and kind.casefold() != "game":
        return False
    if product_type and product_type.casefold() not in {"game", ""}:
        return False
    if family and family.casefold() not in {"games", "game"}:
        return False
    properties = (product or {}).get("Properties") if isinstance((product or {}).get("Properties"), dict) else {}
    if properties.get("IsDemo") is True:
        return False
    return True


def _available_on_xbox(row: dict, product: dict | None) -> bool:
    platforms = {str(item) for item in (row.get("available_on") or [])}
    if platforms & _XBOX_PLATFORMS:
        return True
    if platforms and not (platforms & _XBOX_PLATFORMS):
        return False
    if not isinstance(product, dict):
        return False
    for sku in product.get("DisplaySkuAvailabilities") or []:
        if not isinstance(sku, dict):
            continue
        for availability in sku.get("Availabilities") or []:
            if not isinstance(availability, dict):
                continue
            conditions = availability.get("Conditions") if isinstance(availability.get("Conditions"), dict) else {}
            client = conditions.get("ClientConditions") if isinstance(conditions.get("ClientConditions"), dict) else {}
            for platform in client.get("AllowedPlatforms") or []:
                if isinstance(platform, dict) and platform.get("PlatformName") in _CATALOG_XBOX:
                    return True
    return False


def _availability_offer(availability: object, now: datetime) -> dict | None:
    if not isinstance(availability, dict):
        return None
    if "Purchase" not in (availability.get("Actions") or []):
        return None
    price = ((availability.get("OrderManagementData") or {}).get("Price") or {})
    if not isinstance(price, dict):
        return None
    currency = str(price.get("CurrencyCode") or "USD").upper()
    if currency and currency != "USD":
        return None
    sale = _as_float(price.get("ListPrice"))
    original = _as_float(price.get("MSRP"))
    if sale is None or original is None:
        return None
    # $0 list prices on a paid MSRP are subscription entitlements, not the store sale.
    if original <= 0 or sale <= 0:
        return None
    conditions = availability.get("Conditions") if isinstance(availability.get("Conditions"), dict) else {}
    start = parse_xbox_time(conditions.get("StartDate"))
    end = parse_xbox_time(conditions.get("EndDate"))
    if start is not None and start > now:
        return None
    platforms = []
    client = conditions.get("ClientConditions") if isinstance(conditions.get("ClientConditions"), dict) else {}
    for platform in client.get("AllowedPlatforms") or []:
        if isinstance(platform, dict) and platform.get("PlatformName"):
            platforms.append(str(platform.get("PlatformName")))
    return {
        "sale_price": sale,
        "original_price": original,
        "ends_at": end,
        "platforms": platforms,
        "availability_id": str(availability.get("AvailabilityId") or ""),
    }


def _better_offer(candidate: dict, current: dict) -> bool:
    if candidate.get("preferred") and not current.get("preferred"):
        return True
    if current.get("preferred") and not candidate.get("preferred"):
        return False
    candidate_xbox = "Windows.Xbox" in (candidate.get("platforms") or [])
    current_xbox = "Windows.Xbox" in (current.get("platforms") or [])
    if candidate_xbox and not current_xbox:
        return True
    if current_xbox and not candidate_xbox:
        return False
    return candidate["sale_price"] < current["sale_price"]


def _as_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _dollars_to_cents(value: float) -> int | None:
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return None


def _money(cents: int) -> str:
    return f"${cents / 100:.2f}"


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)
