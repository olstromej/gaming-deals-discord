"""Epic Games Store free-to-keep giveaways from the public US promotions feed."""

from __future__ import annotations

import re
import sys
from datetime import datetime, timezone

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.steam import clean_title

EPIC_FREE_GAMES_URL = (
    "https://store-site-backend-static.ak.epicgames.com/"
    "freeGamesPromotions?locale=en-US&country=US&allowCountries=US"
)
EPIC_GRAPHQL_URL = "https://store.epicgames.com/graphql"
EPIC_STORE = "https://store.epicgames.com/en-US"
EPIC_TOP_SELLERS_SLUG = "top-sellers"
_MATURE_TAGS = {
    "mature",
    "adult",
    "adults only",
    "nsfw",
    "sexual content",
    "nudity",
    "hentai",
}
_FILLER_TITLE = re.compile(
    r"\b(currency|v-?bucks|wallet|gift\s*card|crosshair|soundtrack)\b",
    re.IGNORECASE,
)
TOP_SELLERS_QUERY = """
query collectionLayoutQuery($locale: String, $country: String!, $slug: String) {
  Storefront {
    collectionLayout(locale: $locale, slug: $slug) {
      _title
      collectionOffers {
        title
        id
        namespace
        offerType
        productSlug
        urlSlug
        tags { id name groupName }
        categories { path }
        keyImages { type url }
        catalogNs { mappings(pageType: "productHome") { pageSlug pageType } }
        offerMappings { pageSlug pageType }
        customAttributes { key value }
        price(country: $country) {
          totalPrice {
            discountPrice
            originalPrice
            discount
            fmtPrice(locale: $locale) { originalPrice discountPrice }
          }
          lineOffers { appliedRules { id endDate } }
        }
        promotions {
          promotionalOffers {
            promotionalOffers {
              startDate
              endDate
              discountSetting { discountType discountPercentage }
            }
          }
        }
      }
    }
  }
}
"""
IMAGE_TYPES = (
    "OfferImageWide",
    "DieselStoreFrontWide",
    "OfferImageTall",
    "DieselStoreFrontTall",
    "Thumbnail",
)
_PLACEHOLDER_SLUGS = {"", "[]", "null", "none"}
_MYSTERY_TITLE = re.compile(r"\bmystery\s+game\b", re.IGNORECASE)
_MYSTERY_SLUG = re.compile(r"mysterygame", re.IGNORECASE)


def epic_free_games_url(config: Config | None = None) -> str:
    """US free-games promotions feed. No API key."""

    return EPIC_FREE_GAMES_URL


def parse_free_promotions(payload: object, now: datetime | None = None) -> list[Deal]:
    """Keep games that are free to claim right now.

    Epic encodes a giveaway as ``discountPercentage`` 0 on a limited window.
    A non-zero percentage is an ordinary paid discount. A zero price with no
    active window is a permanently free title. Upcoming windows, including
    Mystery Game placeholders, are ignored until the game is actually free.
    Original price may be 0 on a real giveaway, so price alone is not used.
    """

    now = _aware(now or datetime.now(timezone.utc))
    elements = _elements(payload)
    deals: list[Deal] = []
    seen: set[str] = set()
    for element in elements:
        deal = _claimable_deal(element, now)
        if deal is None or deal.key in seen:
            continue
        seen.add(deal.key)
        deals.append(deal)
    return deals


def fetch_epic(client: HttpClient, config: Config) -> list[Deal]:
    print("Fetching Epic Games Store free games...", file=sys.stderr)
    payload = client.get_json(epic_free_games_url(config))
    deals = parse_free_promotions(payload)
    print(f"Epic Games Store free to keep: {len(deals)}", file=sys.stderr)
    return deals


def fetch_epic_deals(client: HttpClient, config: Config) -> list[Deal]:
    """Paid Epic discounts from the public Top Sellers chart. No login."""

    if not config.enable_deals:
        print("Paid Epic deal alerts are off (enable_deals is false).", file=sys.stderr)
        return []
    print("Fetching Epic Games Store top sellers...", file=sys.stderr)
    payload = _graphql(
        client,
        TOP_SELLERS_QUERY,
        {
            "locale": "en-US",
            "country": "US",
            "slug": EPIC_TOP_SELLERS_SLUG,
        },
    )
    deals = parse_top_sellers(payload)
    print(f"Epic Games Store top-seller rows: {len(deals)}", file=sys.stderr)
    return deals


def _graphql(client: HttpClient, query: str, variables: dict) -> object:
    body = {"query": query, "variables": variables}
    if hasattr(client, "post_json_data"):
        payload = client.post_json_data(EPIC_GRAPHQL_URL, body)
    else:
        response = client.post_json(EPIC_GRAPHQL_URL, body)
        payload = response
    if not isinstance(payload, dict):
        raise DealsError("Epic Games Store GraphQL response was not a JSON object")
    if payload.get("errors") and not payload.get("data"):
        message = payload["errors"][0]
        if isinstance(message, dict):
            message = message.get("message") or message
        raise DealsError(f"Epic Games Store query failed: {message}")
    return payload


def _elements(payload: object) -> list:
    if not isinstance(payload, dict):
        raise DealsError("Epic Games Store response was not a JSON object")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise DealsError("Epic Games Store response was missing catalog data")
    catalog = data.get("Catalog")
    if not isinstance(catalog, dict):
        raise DealsError("Epic Games Store response was missing catalog data")
    search = catalog.get("searchStore")
    if not isinstance(search, dict):
        raise DealsError("Epic Games Store response was missing search results")
    elements = search.get("elements")
    if not isinstance(elements, list):
        raise DealsError("Epic Games Store response was missing offer elements")
    return elements


def _claimable_deal(element: object, now: datetime) -> Deal | None:
    if not isinstance(element, dict):
        return None
    title = clean_title(str(element.get("title") or ""))
    offer_id = str(element.get("id") or "").strip()
    if not title or not offer_id:
        return None
    if _MYSTERY_TITLE.search(title):
        return None
    window = _active_free_window(element, now)
    if window is None:
        return None
    start, end = window
    if not _currently_free(element):
        return None
    url = _store_url(element)
    if not url:
        return None
    original_cents = _original_cents(element)
    original_price = _original_price_label(element, original_cents)
    start_key = _stamp_key(start)
    end_key = _stamp_key(end)
    namespace = str(element.get("namespace") or "").strip()
    external_id = f"{namespace}:{offer_id}" if namespace else offer_id
    return Deal(
        key=f"epic:{external_id}:{start_key}:{end_key}",
        external_id=external_id,
        title=title,
        platform="Epic Games Store",
        source="epic",
        kind="free_to_keep",
        price="Free",
        original_price=original_price,
        discount_percent=100,
        ends_at=end,
        ends_label=None,
        url=url,
        image_url=_image(element),
        blurb="Temporarily free to keep on the Epic Games Store.",
        original_price_cents=original_cents,
    )


def _active_free_window(element: dict, now: datetime) -> tuple[datetime, datetime] | None:
    promotions = element.get("promotions")
    if not isinstance(promotions, dict):
        return None
    for offer in _iter_offers(promotions.get("promotionalOffers")):
        if not _is_free_promotion(offer):
            continue
        start = _parse_time(offer.get("startDate"))
        end = _parse_time(offer.get("endDate"))
        if start is None or end is None:
            continue
        if start <= now < end:
            return start, end
    return None


def _iter_offers(groups: object):
    if not isinstance(groups, list):
        return
    for group in groups:
        if not isinstance(group, dict):
            continue
        offers = group.get("promotionalOffers")
        if not isinstance(offers, list):
            continue
        for offer in offers:
            if isinstance(offer, dict):
                yield offer


def _is_free_promotion(offer: dict) -> bool:
    setting = offer.get("discountSetting")
    if not isinstance(setting, dict):
        return False
    percent = setting.get("discountPercentage")
    if isinstance(percent, bool) or percent is None:
        return False
    try:
        return int(percent) == 0
    except (TypeError, ValueError):
        return False


def _currently_free(element: dict) -> bool:
    """Require a free checkout price when Epic includes one.

    Holiday vault offers can list both original and sale price as 0. A paid
    discount still has a sale price above 0, even if a window is present.
    """

    price = element.get("price")
    if not isinstance(price, dict):
        return True
    total = price.get("totalPrice")
    if not isinstance(total, dict):
        return True
    discount_price = _as_int(total.get("discountPrice"))
    if discount_price is None:
        formatted = total.get("fmtPrice")
        if isinstance(formatted, dict):
            text = str(formatted.get("discountPrice") or "").strip().casefold()
            if text in {"", "0", "$0", "$0.00", "free"}:
                return True
            if re.search(r"[1-9]", text):
                return False
        return True
    return discount_price == 0


def _original_cents(element: dict) -> int | None:
    price = element.get("price")
    if not isinstance(price, dict):
        return None
    total = price.get("totalPrice")
    if not isinstance(total, dict):
        return None
    cents = _as_int(total.get("originalPrice"))
    if cents is None or cents <= 0:
        return None
    return cents


def _original_price_label(element: dict, cents: int | None) -> str | None:
    if cents is None:
        return None
    price = element.get("price")
    if isinstance(price, dict):
        total = price.get("totalPrice")
        if isinstance(total, dict):
            formatted = total.get("fmtPrice")
            if isinstance(formatted, dict):
                label = clean_title(str(formatted.get("originalPrice") or ""))
                if label and label not in {"0", "$0", "$0.00"}:
                    return label
    return f"${cents / 100:.2f}"


def _store_url(element: dict) -> str | None:
    slug = _usable_slug_from(element)
    if not slug:
        return None
    kind = "bundles" if str(element.get("offerType") or "").upper() == "BUNDLE" else "p"
    return f"{EPIC_STORE}/{kind}/{slug}"


def _usable_slug_from(element: dict) -> str | None:
    for candidate in _slug_candidates(element):
        slug = _usable_slug(candidate)
        if slug:
            return slug
    return None


def _slug_candidates(element: dict):
    for mapping in _mapping_slugs(element.get("offerMappings")):
        yield mapping
    catalog = element.get("catalogNs")
    if isinstance(catalog, dict):
        for mapping in _mapping_slugs(catalog.get("mappings")):
            yield mapping
    for key in ("productSlug", "urlSlug"):
        value = element.get(key)
        if isinstance(value, str) and value.strip():
            yield value
    for attribute in element.get("customAttributes") or []:
        if not isinstance(attribute, dict):
            continue
        if attribute.get("key") == "com.epicgames.app.productSlug":
            value = attribute.get("value")
            if isinstance(value, str) and value.strip():
                yield value


def _mapping_slugs(mappings: object):
    if not isinstance(mappings, list):
        return
    preferred = []
    fallback = []
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        slug = mapping.get("pageSlug")
        if not isinstance(slug, str) or not slug.strip():
            continue
        if mapping.get("pageType") == "productHome":
            preferred.append(slug)
        else:
            fallback.append(slug)
    for slug in preferred + fallback:
        yield slug


def _usable_slug(value: str) -> str | None:
    slug = (value or "").strip().strip("/")
    if slug.casefold().endswith("/home"):
        slug = slug[: -len("/home")]
    slug = slug.strip("/")
    if not slug or slug.casefold() in _PLACEHOLDER_SLUGS:
        return None
    if _MYSTERY_SLUG.search(slug):
        return None
    if any(char in slug for char in (" ", "?", "#")):
        return None
    return slug


def _image(element: dict) -> str | None:
    images = element.get("keyImages")
    if not isinstance(images, list):
        return None
    by_type = {}
    https_urls = []
    for image in images:
        if not isinstance(image, dict):
            continue
        url = image.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        https_urls.append(url)
        kind = image.get("type")
        if isinstance(kind, str) and kind not in by_type:
            by_type[kind] = url
    for kind in IMAGE_TYPES:
        if kind in by_type:
            return by_type[kind]
    return https_urls[0] if https_urls else None


def _parse_time(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _aware(parsed)


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _stamp_key(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def parse_top_sellers(payload: object) -> list[Deal]:
    """Turn the Epic Top Sellers chart into paid base-game rows.

    Chart order is the popularity rank. Discount is computed from the US
    prices because Epic's promotional discountPercentage is the share still
    charged, not the percent off. Free giveaways stay on the free-games feed.
    """

    offers = _top_seller_offers(payload)
    deals: list[Deal] = []
    seen: set[str] = set()
    for rank, element in enumerate(offers, start=1):
        deal = _paid_deal(element, rank)
        if deal is None or deal.key in seen:
            continue
        seen.add(deal.key)
        deals.append(deal)
    return deals


def _top_seller_offers(payload: object) -> list:
    if not isinstance(payload, dict):
        raise DealsError("Epic Games Store response was not a JSON object")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise DealsError("Epic Games Store response was missing catalog data")
    storefront = data.get("Storefront")
    if not isinstance(storefront, dict):
        raise DealsError("Epic Games Store response was missing the storefront")
    layout = storefront.get("collectionLayout")
    if not isinstance(layout, dict):
        raise DealsError("Epic Games Store top sellers chart was missing")
    offers = layout.get("collectionOffers")
    if not isinstance(offers, list):
        raise DealsError("Epic Games Store top sellers chart was missing offers")
    return offers


def _paid_deal(element: object, rank: int) -> Deal | None:
    if not isinstance(element, dict):
        return None
    title = clean_title(str(element.get("title") or ""))
    offer_id = str(element.get("id") or "").strip()
    if not title or not offer_id:
        return None
    if str(element.get("offerType") or "").upper() != "BASE_GAME":
        return None
    if not _is_base_game(element):
        return None
    if _FILLER_TITLE.search(title) or _is_mature_only(element):
        return None
    original_cents, sale_cents, original_label, sale_label = _paid_prices(element)
    if original_cents is None or sale_cents is None:
        return None
    if sale_cents <= 0 or original_cents <= 0 or sale_cents >= original_cents:
        return None
    percent = int(round((1 - (sale_cents / original_cents)) * 100))
    if percent <= 0 or percent >= 100:
        return None
    url = _store_url(element)
    if not url:
        return None
    start, end = _sale_window(element)
    namespace = str(element.get("namespace") or "").strip()
    external_id = f"{namespace}:{offer_id}" if namespace else offer_id
    end_key = _stamp_key(end) if end is not None else "open"
    return Deal(
        key=f"epic-deal:{external_id}:{percent}:{end_key}",
        external_id=external_id,
        title=title,
        platform="Epic Games Store",
        source="epic",
        kind="deal",
        price=sale_label,
        original_price=original_label,
        discount_percent=percent,
        ends_at=end,
        ends_label=None,
        url=url,
        image_url=_image(element),
        blurb="Epic Games Store deal.",
        original_price_cents=original_cents,
        base_game=True,
        popularity=rank,
    )


def _is_base_game(element: dict) -> bool:
    paths = [
        str(item.get("path") or "").casefold()
        for item in (element.get("categories") or [])
        if isinstance(item, dict)
    ]
    if any(path in {"addons", "dlc", "digitalextras"} or path.endswith("/addons") for path in paths):
        return False
    return "games/edition/base" in paths or "games" in paths


def _is_mature_only(element: dict) -> bool:
    for tag in element.get("tags") or []:
        if not isinstance(tag, dict):
            continue
        name = str(tag.get("name") or "").strip().casefold()
        group = str(tag.get("groupName") or "").strip().casefold()
        if name in _MATURE_TAGS or group in {"mature", "adult"}:
            return True
    for attribute in element.get("customAttributes") or []:
        if not isinstance(attribute, dict):
            continue
        key = str(attribute.get("key") or "").casefold()
        value = str(attribute.get("value") or "").casefold()
        if "rating" in key or "mature" in key or "age" in key:
            if any(token in value for token in ("mature", "adults only", "ao", "nsfw")):
                return True
    return False


def _paid_prices(element: dict) -> tuple[int | None, int | None, str | None, str | None]:
    price = element.get("price")
    if not isinstance(price, dict):
        return None, None, None, None
    total = price.get("totalPrice")
    if not isinstance(total, dict):
        return None, None, None, None
    original_cents = _as_int(total.get("originalPrice"))
    sale_cents = _as_int(total.get("discountPrice"))
    formatted = total.get("fmtPrice") if isinstance(total.get("fmtPrice"), dict) else {}
    original_label = clean_title(str(formatted.get("originalPrice") or "")) or None
    sale_label = clean_title(str(formatted.get("discountPrice") or "")) or None
    if original_label in {"0", "$0", "$0.00"}:
        original_label = None
    if not original_label and original_cents:
        original_label = f"${original_cents / 100:.2f}"
    if not sale_label and sale_cents is not None:
        sale_label = f"${sale_cents / 100:.2f}"
    return original_cents, sale_cents, original_label, sale_label


def _sale_window(element: dict) -> tuple[datetime | None, datetime | None]:
    start = None
    end = None
    promotions = element.get("promotions")
    if isinstance(promotions, dict):
        for offer in _iter_offers(promotions.get("promotionalOffers")):
            candidate_start = _parse_time(offer.get("startDate"))
            candidate_end = _parse_time(offer.get("endDate"))
            if candidate_start and (start is None or candidate_start > start):
                start = candidate_start
            if candidate_end and (end is None or candidate_end < end):
                end = candidate_end
    price = element.get("price")
    if isinstance(price, dict):
        for line in price.get("lineOffers") or []:
            if not isinstance(line, dict):
                continue
            for rule in line.get("appliedRules") or []:
                if not isinstance(rule, dict):
                    continue
                rule_end = _parse_time(rule.get("endDate"))
                if rule_end and (end is None or rule_end < end):
                    end = rule_end
    return start, end
