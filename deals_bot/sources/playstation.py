"""PlayStation Plus monthly games and US PlayStation Store deals."""

import json
import re
import sys
import urllib.parse
from html import unescape
from xml.etree import ElementTree

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.filtering import passes_discount
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.steam import clean_title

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
        "sortBy": {"name": "productName", "isAscending": True},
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


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", clean_title(value).casefold()).strip("-")
    return slug or "game"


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


def parse_psplus_feed(xml_bytes: bytes) -> list[Deal]:
    """Monthly Essential games from the PlayStation Blog PS Plus category feed.

    Game Catalog posts are Extra and Premium, so they are ignored. Each game
    named in a monthly-games title becomes one deal. The link is the blog
    post, because the feed does not include PlayStation Store product URLs.
    """

    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as exc:
        raise DealsError("PlayStation Blog feed was not valid XML") from exc

    deals: list[Deal] = []
    for item in _feed_items(root):
        title = clean_title(item.findtext("title") or "")
        if "monthly games" not in title.casefold():
            continue
        link = clean_title(item.findtext("link") or "")
        guid = clean_title(item.findtext("guid") or "") or link
        if not link:
            continue
        content_node = item.find(CONTENT_TAG)
        html = ""
        if content_node is not None and content_node.text:
            html = content_node.text
        elif item.findtext("description"):
            html = item.findtext("description") or ""
        matched = MONTHLY_TITLE.search(title)
        if matched:
            month = matched.group("month")
            games = _split_games(matched.group("games"))
        else:
            month = ""
            games = [title]
        if not games:
            continue
        sections = _sections(html)
        window = _availability(html)
        fallback_image = next((image for _, _, image in sections if image), None)
        used: set[str] = set()
        for index, game in enumerate(games, start=1):
            found = _match_section(game, sections)
            if found:
                platform, image = found
            else:
                platform, image = "PlayStation", fallback_image
            slug = _slug(game)
            if slug in used:
                slug = f"{slug}-{index}"
            used.add(slug)
            blurb = "PlayStation Plus Essential monthly game"
            if month:
                blurb += f" for {month}"
            blurb += "."
            deals.append(
                Deal(
                    key=f"psplus:{guid}:{slug}",
                    external_id=f"{guid}:{slug}",
                    title=game,
                    platform=platform or "PlayStation",
                    source="psplus",
                    kind="psplus",
                    price="Included with PS Plus Essential",
                    original_price=None,
                    discount_percent=None,
                    ends_at=None,
                    ends_label=window,
                    url=link,
                    image_url=image,
                    blurb=blurb,
                )
            )
    return deals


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
    deals = parse_psplus_feed(body)
    print(f"PlayStation Plus monthly games in the feed: {len(deals)}", file=sys.stderr)
    return deals


def fetch_ps_deals(client: HttpClient, config: Config) -> list[Deal]:
    audience = "PS5" if config.ps5_only else "PS4 and PS5"
    print(
        f"Fetching {audience} PlayStation Store deals at "
        f"{config.min_discount_percent}% off or more...",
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
        for product in products:
            if not isinstance(product, dict):
                continue
            product_id = str(product.get("id") or "")
            if not product_id or product_id in seen:
                continue
            seen.add(product_id)
            fresh_ids.append(product_id)
        if products and not fresh_ids:
            raise DealsError("PlayStation Store paging repeated a page; refusing to continue")
        parsed = parse_deal_products(
            products,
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
    print(
        f"PlayStation Store deals at {config.min_discount_percent}% or more: {len(deals)}",
        file=sys.stderr,
    )
    return deals
