"""PlayStation Plus monthly games and US PlayStation Store deals."""

import json
import re
import sys
import urllib.parse
from dataclasses import replace
from datetime import date, datetime, time, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.expiry import PACIFIC, lookup_offer_end, psplus_window_end
from deals_bot.filtering import AlertSelection, passes_discount, playstation_notable_score
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.prices import price_to_cents
from deals_bot.sources.steam import clean_title

MONTH_NUMBERS = {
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

CONTENT_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"
MONTHLY_TITLE = re.compile(
    r"playstation\s+plus\s+monthly\s+games\s+for\s+"
    r"(?P<month>[A-Za-z]+)"
    r"(?:\s+\d{4})?"
    r"\s*[:\-\u2013\u2014]\s*"
    r"(?P<games>.+)$",
    re.IGNORECASE,
)
AVAILABILITY = re.compile(
    r"\bfrom\s+"
    r"((?:[A-Za-z]+,?\s+){0,2}[A-Za-z]+\s+\d{1,2})"
    r"\s+(?:to|until)\s+"
    r"((?:[A-Za-z]+,?\s+){0,2}[A-Za-z]+\s+\d{1,2})",
    re.IGNORECASE,
)
HTML_TOKEN = re.compile(
    r"<img\b[^>]*>"
    r"|<strong\b[^>]*>(.*?)</strong>"
    r"|<h2\b[^>]*>(.*?)</h2>"
    r"|<h3\b[^>]*>(.*?)</h3>",
    re.IGNORECASE | re.DOTALL,
)
IMAGE_ROLES = (
    "GAMEHUB_COVER_ART",
    "EDITION_KEY_ART",
    "PORTRAIT_BANNER",
    "FOUR_BY_THREE_BANNER",
    "BACKGROUND",
)


def ps_headers(config: Config) -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://store.playstation.com",
        "Referer": f"https://store.playstation.com/{config.ps_locale}/",
        "x-apollo-operation-name": "categoryGridRetrieve",
        "apollo-require-preflight": "true",
        "x-psn-store-locale-override": config.ps_locale,
    }


def ps_deals_url(config: Config, offset: int) -> str:
    """US All Deals grid, paged by product name so pages stay stable."""

    variables = {
        "id": config.ps_deals_category_id,
        "pageArgs": {"size": config.ps_page_size, "offset": offset},
        "sortBy": {"name": "sales30", "isAscending": False},
        "filterBy": ["targetPlatforms:PS5"] if config.ps5_only else [],
        "facetOptions": [],
    }
    extensions = {
        "persistedQuery": {"version": 1, "sha256Hash": config.ps_graphql_sha256}
    }
    query = urllib.parse.urlencode(
        {
            "operationName": "categoryGridRetrieve",
            "variables": json.dumps(variables, separators=(",", ":")),
            "extensions": json.dumps(extensions, separators=(",", ":")),
        }
    )
    return "https://web.np.playstation.com/api/graphql/v1/op?" + query


def _plain(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return clean_title(text)


def _norm_name(value: str) -> str:
    text = clean_title(value).casefold()
    text = (
        text.replace("’", "'")
        .replace("‘", "'")
        .replace("–", "-")
        .replace("—", "-")
    )
    text = re.sub(r"[^a-z0-9+]+", " ", text)
    return " ".join(text.split())


def _is_content_image(src: str) -> bool:
    if not src.startswith("http"):
        return False
    if "-scaled" in src or "fit=" in src:
        return False
    return True


def _image_from_tag(tag: str) -> str | None:
    """Prefer the full-size data-src the blog uses in its image modal."""

    for attribute in ("data-src", "src"):
        match = re.search(rf'\b{attribute}=["\']([^"\']+)["\']', tag)
        if match and _is_content_image(match.group(1)):
            return match.group(1)
    return None


def _sections(html: str) -> list[tuple[str, str, str | None]]:
    """Game headings, with the full-size image that appears just before them.

    Older posts put the name in an h2. Newer ones put "Name | PS5, PS4"
    in a strong tag. The modal image is a data-src, not the scaled src.
    """

    sections = []
    last_image: str | None = None
    for match in HTML_TOKEN.finditer(html or ""):
        tag = match.group(0)
        if tag.lower().startswith("<img"):
            image = _image_from_tag(tag)
            if image:
                last_image = image
            continue
        inner = next((group for group in match.groups() if group), "")
        text = clean_title(re.sub(r"<[^>]+>", " ", inner))
        if "|" not in text or len(text) > 180:
            continue
        left, right = text.split("|", 1)
        platform = clean_title(right).strip(" *")
        left = clean_title(left)
        if not left or not re.search(r"PS\d", platform, re.IGNORECASE):
            continue
        sections.append((left, platform, last_image))
        last_image = None
    return sections


def _availability(html: str) -> str | None:
    match = AVAILABILITY.search(_plain(html))
    if not match:
        return None
    start = clean_title(match.group(1))
    end = clean_title(match.group(2))
    return f"{start} to {end}"


def _split_games(text: str) -> list[str]:
    games = []
    for raw in text.split(","):
        game = clean_title(raw)
        game = re.sub(r"\s+and more$", "", game, flags=re.IGNORECASE).strip(" .")
        if not game or game.casefold() in {"and more", "more"}:
            continue
        games.append(game)
    return games


def _match_section(game: str, sections: list[tuple[str, str, str | None]]):
    wanted = _norm_name(game)
    for left, platform, image in sections:
        heading = _norm_name(left)
        if heading.startswith(wanted) or wanted.startswith(heading):
            return platform, image
    return None


def _feed_items(root: ElementTree.Element) -> list[ElementTree.Element]:
    channel = root.find("channel")
    if channel is not None:
        items = channel.findall("item")
        if items:
            return items
    found = list(root.iter("item"))
    if found:
        return found
    return list(root.iter("{*}item"))


def _announced_on(item: ElementTree.Element, link: str) -> date | None:
    published = item.findtext("pubDate")
    if published:
        try:
            return parsedate_to_datetime(published).date()
        except (TypeError, ValueError, IndexError):
            pass
    match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", link)
    if not match:
        return None
    return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _month_year(month_name: str, announced: date | None) -> tuple[int, int] | None:
    month = MONTH_NUMBERS.get(month_name.casefold())
    if month is None or announced is None:
        return None
    year = announced.year + (1 if announced.month > month else 0)
    return year, month


# Unparsed previous-month lineups stay through this Pacific calendar day of
# the following month. Claim windows spill at most into the first week, and
# this bound keeps a parse miss from lingering after the overlap.
_UNPARSED_PREVIOUS_MONTH_LAST_DAY = 7


def _feed_now(today: date | None, now: datetime | None) -> datetime:
    if now is not None:
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)
    if today is not None:
        local = datetime.combine(today, time(12, 0), tzinfo=PACIFIC)
        return local.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _month_key_parts(key: str) -> tuple[int, int] | None:
    matched = re.fullmatch(r"psplus:(\d{4})-(\d{2})", key or "")
    if not matched:
        return None
    return int(matched.group(1)), int(matched.group(2))


def _month_offset(year: int, month: int, today: date) -> int:
    return (year - today.year) * 12 + (month - today.month)


def _psplus_month_visible(deal: Deal, now: datetime) -> bool:
    """Keep a lineup through its claim window, including the next-month overlap.

    A parsed window uses the same US store cutoff as cleanup: 9:00 AM Pacific
    on the day after the announced last day. An unparsed window falls back to
    the current and next calendar months, plus the previous month through the
    7th, so a parse miss neither hides a still-claimable month nor keeps an
    expired one indefinitely.
    """

    placed = _month_key_parts(deal.key)
    if placed is None:
        return False
    year, month = placed
    today = now.astimezone(PACIFIC).date()
    offset = _month_offset(year, month, today)
    if offset > 1 or offset < -1:
        return False
    ends = psplus_window_end(deal)
    if ends is not None:
        if ends.tzinfo is None:
            ends = ends.replace(tzinfo=timezone.utc)
        return now < ends.astimezone(timezone.utc)
    if offset >= 0:
        return True
    return today.day <= _UNPARSED_PREVIOUS_MONTH_LAST_DAY


def parse_psplus_feed(
    xml_bytes: bytes,
    today: date | None = None,
    *,
    now: datetime | None = None,
) -> list[Deal]:
    """One embed per Essential month that is still claimable or coming next.

    Game Catalog posts are Extra and Premium, so they are ignored. A month
    stays until the claim window in its own announcement ends, even after the
    calendar month rolls over. The link is the blog post, because the feed
    does not include PlayStation Store product URLs.
    """

    now = _feed_now(today, now)
    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise DealsError("PlayStation Blog feed was not valid XML") from exc

    by_month: dict[str, tuple[date, Deal]] = {}
    for item in _feed_items(root):
        title = clean_title(item.findtext("title") or "")
        if "monthly games" not in title.casefold():
            continue
        link = clean_title(item.findtext("link") or "")
        if not link:
            continue
        content_node = item.find(CONTENT_TAG)
        html = ""
        if content_node is not None and content_node.text:
            html = content_node.text
        elif item.findtext("description"):
            html = item.findtext("description") or ""
        matched = MONTHLY_TITLE.search(title)
        if not matched:
            continue
        month_name = matched.group("month")
        games = _split_games(matched.group("games"))
        if not games:
            continue
        announced = _announced_on(item, link)
        placed = _month_year(month_name, announced)
        if placed is None or announced is None:
            continue
        year, month = placed
        sections = _sections(html)
        lines: list[str] = []
        platform_tokens: list[str] = []
        image = None
        for game in games:
            found = _match_section(game, sections)
            if found:
                platform, game_image = found
            else:
                platform, game_image = "PlayStation", None
            lines.append(f"• {game} ({platform})")
            for token in platform.split(","):
                token = token.strip()
                if token and token not in platform_tokens:
                    platform_tokens.append(token)
            if image is None and game_image:
                image = game_image
        key = f"psplus:{year}-{month:02d}"
        deal = Deal(
            key=key,
            external_id=key,
            title=f"PlayStation Plus Essential — {month_name} {year}",
            platform=", ".join(platform_tokens) or "PlayStation",
            source="psplus",
            kind="psplus",
            price="Included with PS Plus Essential",
            original_price=None,
            discount_percent=None,
            ends_at=None,
            ends_label=_availability(html),
            url=link,
            image_url=image,
            blurb="\n".join(lines),
        )
        current = by_month.get(key)
        if current is None or announced >= current[0]:
            by_month[key] = (announced, deal)
    visible = [
        entry[1]
        for entry in by_month.values()
        if _psplus_month_visible(entry[1], now)
    ]
    visible.sort(key=lambda deal: deal.key)
    return visible


def _discount(price: dict) -> tuple[int | None, bool]:
    text = str(price.get("discountText") or "")
    match = re.search(r"(\d+)", text)
    percent = int(match.group(1)) if match else None
    base = str(price.get("basePrice") or "")
    final = str(price.get("discountedPrice") or "")
    base_paid = bool(re.search(r"\d", base)) and "free" not in base.casefold()
    final_free = final.casefold() in {"free", "$0.00", "$0"} or bool(price.get("isFree"))
    if percent == 100 or (final_free and base_paid and (percent in {None, 100} or final.casefold() == "free")):
        if base_paid and (percent == 100 or final.casefold() in {"free", "$0.00", "$0"}):
            return 100, True
    return percent, False


def _image(media: object) -> str | None:
    if not isinstance(media, list):
        return None
    images = [
        item
        for item in media
        if isinstance(item, dict) and item.get("type") == "IMAGE" and item.get("url")
    ]
    by_role = {item.get("role"): item.get("url") for item in images}
    for role in IMAGE_ROLES:
        url = by_role.get(role)
        if isinstance(url, str):
            return url
    if images:
        url = images[0].get("url")
        if isinstance(url, str):
            return url
    return None


def parse_deal_products(
    products: list,
    *,
    locale: str,
    ps5_only: bool,
    classifications: set[str],
) -> list[Deal]:
    """Parse one page of the PlayStation Store deals grid.

    The grid does not include when a discount ends, so those deals have no
    duration. Free-to-play rows (base price already free) are not alerts.
    """

    deals: list[Deal] = []
    for product in products:
        if not isinstance(product, dict):
            continue
        classification = str(product.get("storeDisplayClassification") or "")
        if classification not in classifications:
            continue
        platforms = product.get("platforms") or []
        if not isinstance(platforms, list):
            platforms = []
        platforms = [str(item) for item in platforms if item]
        if ps5_only and "PS5" not in platforms:
            continue
        price = product.get("price") or {}
        if not isinstance(price, dict):
            continue
        percent, free = _discount(price)
        if free:
            kind = "free_to_keep"
            percent = 100
        elif percent is None or percent <= 0:
            continue
        else:
            kind = "deal"
        product_id = str(product.get("id") or "").strip()
        title = clean_title(str(product.get("name") or ""))
        if not product_id or not title:
            continue
        current = "Free" if free else str(price.get("discountedPrice") or "")
        original = str(price.get("basePrice") or "") or None
        if not current:
            continue
        platform = ", ".join(platforms) if platforms else "PlayStation"
        blurb = "PlayStation Store deal in the US."
        if price.get("isTiedToSubscription"):
            blurb = (
                "PlayStation Store deal in the US. "
                "The listed price is tied to PlayStation Plus."
            )
        rank = product.get("_sales_rank")
        sales_rank = rank if isinstance(rank, int) and rank > 0 else None
        score = 0.0
        if kind == "deal" and percent and sales_rank:
            score = playstation_notable_score(percent, sales_rank)
        deals.append(
            Deal(
                key=f"psn:{product_id}:{percent}",
                external_id=product_id,
                title=title,
                platform=platform,
                source="ps_store",
                kind=kind,
                price=current,
                original_price=original,
                discount_percent=percent,
                ends_at=None,
                ends_label=None,
                url=f"https://store.playstation.com/{locale}/product/{product_id}",
                image_url=_image(product.get("media")),
                blurb=blurb,
                original_price_cents=price_to_cents(original),
                popularity=sales_rank,
                score=score,
            )
        )
    return deals


def _grid(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise DealsError("PlayStation Store response was not a JSON object")
    if payload.get("errors") and not (payload.get("data") or {}).get("categoryGridRetrieve"):
        message = payload["errors"][0].get("message") if isinstance(payload["errors"][0], dict) else payload["errors"][0]
        raise DealsError(f"PlayStation Store query failed: {message}")
    grid = (payload.get("data") or {}).get("categoryGridRetrieve")
    if not isinstance(grid, dict):
        raise DealsError("PlayStation Store response did not include a deals grid")
    return grid


def fetch_psplus(client: HttpClient, config: Config) -> list[Deal]:
    print("Fetching PlayStation Plus monthly games...", file=sys.stderr)
    body = client.get_bytes(
        config.ps_feed_url,
        headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"},
    )
    deals = parse_psplus_feed(body, now=datetime.now(timezone.utc))
    print(
        f"PlayStation Plus months still in their claim window: {len(deals)}",
        file=sys.stderr,
    )
    return deals


def fetch_ps_deals(client: HttpClient, config: Config) -> list[Deal]:
    audience = "PS5" if config.ps5_only else "PS4 and PS5"
    if config.enable_deals:
        print(
            f"Fetching {audience} PlayStation Store deals at "
            f"{config.min_discount_percent}% off or more...",
            file=sys.stderr,
        )
    else:
        print(
            f"Fetching {audience} PlayStation Store for free-to-keep games...",
            file=sys.stderr,
        )
    deals: list[Deal] = []
    seen: set[str] = set()
    offset = 0
    pages = 0
    classifications = set(config.ps_classifications)
    while True:
        pages += 1
        if pages > 80:
            raise DealsError("PlayStation Store paging stopped after 80 pages")
        grid = _grid(client.get_json(ps_deals_url(config, offset), headers=ps_headers(config)))
        products = grid.get("products") or []
        if not isinstance(products, list):
            raise DealsError("PlayStation Store page did not include products")
        fresh_ids = []
        stamped = []
        for product in products:
            if not isinstance(product, dict):
                continue
            product_id = str(product.get("id") or "")
            if not product_id or product_id in seen:
                continue
            seen.add(product_id)
            fresh_ids.append(product_id)
            copy = dict(product)
            copy["_sales_rank"] = len(seen)
            stamped.append(copy)
        if products and not fresh_ids:
            raise DealsError("PlayStation Store paging repeated a page; refusing to continue")
        parsed = parse_deal_products(
            stamped,
            locale=config.ps_locale,
            ps5_only=config.ps5_only,
            classifications=classifications,
        )
        deals.extend(
            deal
            for deal in parsed
            if passes_discount(deal, config.min_discount_percent) and deal.external_id in fresh_ids
        )
        info = grid.get("pageInfo") or {}
        if not isinstance(info, dict):
            info = {}
        size = int(info.get("size") or 0)
        total = int(info.get("totalCount") or 0)
        offset += size if size else config.ps_page_size
        if info.get("isLast") or not products or (total and offset >= total):
            break
        client.pause(config.request_pause_seconds)
    if not config.enable_deals:
        deals = [deal for deal in deals if deal.kind == "free_to_keep"]
        print(f"PlayStation Store free to keep: {len(deals)}", file=sys.stderr)
        return deals
    print(
        f"PlayStation Store deals at {config.min_discount_percent}% or more: {len(deals)}",
        file=sys.stderr,
    )
    return deals


def enrich_playstation_sale_ends(client: HttpClient, selection, config: Config):
    """Attach product-page sale ends for the few selected PlayStation paid deals.

    The deals grid has no end time. A failed lookup leaves the date off. The
    seen key is unchanged, so a deal that already posted does not look new.
    """

    updated = []
    changed = False
    for deal in selection:
        if deal.kind != "deal" or deal.source != "ps_store" or deal.ends_at is not None:
            updated.append(deal)
            continue
        ends_at = lookup_offer_end(deal, client, config)
        if ends_at is None:
            updated.append(deal)
            continue
        updated.append(replace(deal, ends_at=ends_at))
        changed = True
    if not changed:
        return selection
    notes = list(getattr(selection, "notes", []))
    if isinstance(selection, AlertSelection):
        return AlertSelection(updated, notes)
    return updated
