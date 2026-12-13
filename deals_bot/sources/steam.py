"""Steam free-to-keep games and steep discounts from public store endpoints."""

import json
import re
import sys
import urllib.parse
from datetime import datetime, timezone
from html import unescape

from dataclasses import replace

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.filtering import AlertSelection, steam_notable_score
from deals_bot.prices import REVIEW_SCORES, price_to_cents
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal

_ANCHOR = re.compile(
    r'<a\s+href="(https://store\.steampowered\.com/(app|sub|bundle)/(\d+)[^"]*)"'
    r"(?P<attrs>.*?)>(?P<body>.*?)</a>",
    re.DOTALL,
)
_TITLE = re.compile(r'<span class="title">(.*?)</span>', re.DOTALL)
_IMAGE = re.compile(r'<img[^>]+src="([^"]+)"', re.DOTALL)
_ORIGINAL = re.compile(r'class="discount_original_price">([^<]+)')
_DISCOUNT = re.compile(r'data-discount="(\d+)"')
_FINAL_CENTS = re.compile(r'data-price-final="(\d+)"')
_FINAL_PRICE = re.compile(r'class="discount_final_price">([^<]+)')
_REVIEW_LINE = re.compile(
    r"(Overwhelmingly Positive|Very Positive|Positive|Mostly Positive|Mixed|"
    r"Mostly Negative|Negative|Very Negative|Overwhelmingly Negative)"
    r"(?:&lt;br&gt;|<br>)+"
    r"(\d+)% of the ([\d,]+) user reviews",
    re.IGNORECASE,
)


def clean_title(value: str) -> str:
    text = unescape(value or "")
    text = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def steam_free_url(config: Config, start: int) -> str:
    """Games that are on special and currently cost nothing.

    category1=998 is the store's Games category, so DLC and packs are left
    out. specials=1 leaves out games that are permanently free to play.
    """

    params = {
        "query": "",
        "start": str(start),
        "count": "50",
        "maxprice": "free",
        "specials": "1",
        "infinite": "1",
        "cc": config.steam_country,
        "l": config.steam_language,
        "category1": "998",
        "hidef2p": "1",
    }
    return "https://store.steampowered.com/search/results/?" + urllib.parse.urlencode(params)


def steam_topseller_url(config: Config, start: int, count: int) -> str:
    """Global top sellers, in chart order. category1=998 keeps the list to games."""

    params = {
        "query": "",
        "start": str(start),
        "count": str(count),
        "filter": "globaltopsellers",
        "infinite": "1",
        "cc": config.steam_country,
        "l": config.steam_language,
        "category1": "998",
    }
    return "https://store.steampowered.com/search/results/?" + urllib.parse.urlencode(params)


def steam_query_url(config: Config, start: int) -> str:
    """The store's own query API. sort=1 keeps alphabetical paging stable."""

    payload = {
        "query": {
            "start": start,
            "count": config.steam_page_size,
            "sort": 1,
            "filters": {
                "type_filters": {
                    "include_games": True,
                    "include_dlc": False,
                    "include_software": False,
                    "include_music": False,
                    "include_video": False,
                    "include_hardware": False,
                    "include_demos": False,
                    "include_bundles": False,
                    "include_packages": False,
                    "include_mods": False,
                },
                "price_filters": {"min_discount_percent": config.steam_min_discount_percent},
            },
        },
        "context": {
            "language": config.steam_language,
            "country_code": config.steam_country,
            "steam_realm": 1,
        },
        "data_request": {
            "include_basic_info": True,
            "include_all_purchase_options": True,
            "include_reviews": True,
        },
    }
    encoded = urllib.parse.quote(json.dumps(payload, separators=(",", ":")))
    return "https://api.steampowered.com/IStoreQueryService/Query/v1/?input_json=" + encoded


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


def _review_summary(item: dict) -> tuple[int | None, int | None, str | None, int | None]:
    reviews = item.get("reviews")
    if not isinstance(reviews, dict):
        return None, None, None, None
    summary = reviews.get("summary_filtered") or reviews.get("summary_unfiltered") or {}
    if not isinstance(summary, dict):
        return None, None, None, None
    label = summary.get("review_score_label")
    return (
        _as_int(summary.get("review_count")),
        _as_int(summary.get("review_score")),
        str(label) if label else None,
        _as_int(summary.get("percent_positive")),
    )


def _metacritic_score(item: dict) -> int | None:
    """Use a Metacritic score only when this response actually includes one."""

    for key in ("metacritic", "metacritic_score"):
        value = item.get(key)
        if isinstance(value, dict):
            score = _as_int(value.get("score"))
        else:
            score = _as_int(value)
        if score is not None:
            return score
    return None


def _header_image(appid: str) -> str:
    return (
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/"
        f"{appid}/header.jpg"
    )


def _reviews_from_search(body: str) -> tuple[int | None, int | None, str | None, int | None]:
    match = _REVIEW_LINE.search(body or "")
    if not match:
        return None, None, None, None
    label = match.group(1)
    percent = int(match.group(2))
    count = int(match.group(3).replace(",", ""))
    score = REVIEW_SCORES.get(label.casefold())
    pretty = " ".join(word.capitalize() for word in label.split())
    return count, score, pretty, percent


def parse_topseller_html(html: str, start_rank: int) -> list[Deal]:
    """Turn one page of global top sellers into deals, keeping chart position."""

    deals: list[Deal] = []
    rank = start_rank
    for match in _ANCHOR.finditer(html or ""):
        kind = match.group(2)
        appid = match.group(3)
        body = match.group("body")
        title_match = _TITLE.search(body)
        title = clean_title(title_match.group(1) if title_match else "")
        this_rank = rank
        rank += 1
        if not title:
            continue
        discount_match = _DISCOUNT.search(body)
        percent = int(discount_match.group(1)) if discount_match else 0
        original_match = _ORIGINAL.search(body)
        original = clean_title(original_match.group(1)) if original_match else None
        final_match = _FINAL_PRICE.search(body)
        final = clean_title(final_match.group(1)) if final_match else None
        if not original:
            original = final
        review_count, review_score, review_label, percent_positive = _reviews_from_search(body)
        image_match = _IMAGE.search(body)
        image = image_match.group(1) if image_match else _header_image(appid)
        if image.startswith("//"):
            image = "https:" + image
        deals.append(
            Deal(
                key=f"steam-deal:{appid}:open:{percent}",
                external_id=appid,
                title=title,
                platform="Steam",
                source="steam",
                kind="deal",
                price=final or "",
                original_price=original,
                discount_percent=percent,
                ends_at=None,
                ends_label=None,
                url=f"https://store.steampowered.com/app/{appid}",
                image_url=image,
                blurb="Steam deal.",
                original_price_cents=price_to_cents(original),
                review_count=review_count,
                review_score=review_score,
                review_label=review_label,
                percent_positive=percent_positive,
                base_game=kind == "app",
                popularity=this_rank,
            )
        )
    return deals


def parse_search_html(html: str) -> list[Deal]:
    """Parse the infinite-scroll search HTML for 100% off apps."""

    deals: list[Deal] = []
    for match in _ANCHOR.finditer(html or ""):
        kind = match.group(2)
        appid = match.group(3)
        body = match.group("body")
        if kind != "app":
            continue
        discount = _DISCOUNT.search(body)
        final = _FINAL_CENTS.search(body)
        if discount is None or final is None:
            continue
        if int(discount.group(1)) < 100 or int(final.group(1)) != 0:
            continue
        title_match = _TITLE.search(body)
        title = clean_title(title_match.group(1) if title_match else "")
        if not title:
            continue
        original_match = _ORIGINAL.search(body)
        original = clean_title(original_match.group(1)) if original_match else None
        image_match = _IMAGE.search(body)
        image = image_match.group(1) if image_match else _header_image(appid)
        if image.startswith("//"):
            image = "https:" + image
        deals.append(
            Deal(
                key=f"steam:{appid}:100:0",
                external_id=appid,
                title=title,
                platform="Steam",
                source="steam",
                kind="free_to_keep",
                price="Free",
                original_price=original,
                discount_percent=100,
                ends_at=None,
                ends_label=None,
                url=f"https://store.steampowered.com/app/{appid}",
                image_url=image,
                blurb="Temporarily free to keep on Steam.",
            )
        )
    return deals


def parse_store_items(payload: object) -> list[Deal]:
    """Parse an IStoreQueryService response into deals. Does not apply the cutoff."""

    if not isinstance(payload, dict):
        raise DealsError("Steam query response was not a JSON object")
    response = payload.get("response") if "response" in payload else payload
    if not isinstance(response, dict):
        raise DealsError("Steam query response was missing its response object")
    items = response.get("store_items")
    if items is None and "name" in response:
        items = [response]
    if not isinstance(items, list):
        raise DealsError("Steam query response was missing store_items")

    deals: list[Deal] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("success") not in (1, True, None):
            continue
        if item.get("visible") is False:
            continue
        appid = _as_int(item.get("appid"))
        if appid is None:
            appid = _as_int(item.get("id"))
        title = clean_title(str(item.get("name") or ""))
        option = item.get("best_purchase_option") or {}
        if appid is None or not title or not isinstance(option, dict):
            continue
        percent = _as_int(option.get("discount_pct"))
        final_cents = _as_int(option.get("final_price_in_cents"))
        original_cents = _as_int(option.get("original_price_in_cents"))
        free = (
            final_cents == 0
            and original_cents is not None
            and original_cents > 0
            and (percent is None or percent >= 100)
        )
        if free:
            kind = "free_to_keep"
            percent = 100
        elif percent is None or percent <= 0:
            continue
        else:
            kind = "deal"
        end_stamps = []
        for discount in option.get("active_discounts") or []:
            if not isinstance(discount, dict):
                continue
            stamp = _as_int(discount.get("discount_end_date"))
            if stamp and stamp > 0:
                end_stamps.append(stamp)
        end_stamp = min(end_stamps) if end_stamps else 0
        ends_at = datetime.fromtimestamp(end_stamp, timezone.utc) if end_stamp else None
        final_price = option.get("formatted_final_price") or None
        original_price = option.get("formatted_original_price") or None
        if kind == "free_to_keep":
            final_price = "Free"
        elif not final_price and final_cents is not None:
            final_price = f"${final_cents / 100:.2f}"
        if not original_price and original_cents is not None:
            original_price = f"${original_cents / 100:.2f}"
        if original_cents is None:
            original_cents = price_to_cents(original_price)
        review_count, review_score, review_label, percent_positive = _review_summary(item)
        metacritic = _metacritic_score(item)
        app_type = _as_int(item.get("type"))
        item_type = _as_int(item.get("item_type"))
        base_game = app_type == 0 and item_type in (0, None)
        score = 0.0
        if kind == "deal" and percent and review_count:
            score = steam_notable_score(percent, review_count)
        if kind == "free_to_keep":
            blurb = "Temporarily free to keep on Steam."
        elif review_label and review_count:
            blurb = f"Steam deal. {review_label} ({review_count:,} reviews)."
        else:
            blurb = "Steam deal."
        app = str(appid)
        if kind == "deal" and end_stamp:
            seen_key = f"steam-deal:{app}:{end_stamp}"
        elif kind == "deal":
            seen_key = f"steam-deal:{app}:open:{percent}"
        else:
            seen_key = f"steam:{app}:{percent}:{end_stamp}"
        deals.append(
            Deal(
                key=seen_key,
                external_id=app,
                title=title,
                platform="Steam",
                source="steam",
                kind=kind,
                price=str(final_price or ""),
                original_price=str(original_price) if original_price else None,
                discount_percent=percent,
                ends_at=ends_at,
                ends_label=None,
                url=f"https://store.steampowered.com/app/{app}",
                image_url=_header_image(app),
                blurb=blurb,
                original_price_cents=original_cents,
                review_count=review_count,
                review_score=review_score,
                review_label=review_label,
                percent_positive=percent_positive,
                base_game=base_game,
                metacritic=metacritic,
                popularity=review_count,
                score=score,
            )
        )
    return deals


def _query_page(payload: object) -> tuple[int, list[str], list[Deal]]:
    if not isinstance(payload, dict):
        raise DealsError("Steam query response was not a JSON object")
    response = payload.get("response")
    if not isinstance(response, dict):
        raise DealsError("Steam query response was missing its response object")
    metadata = response.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise DealsError("Steam query metadata was missing")
    total = _as_int(metadata.get("total_matching_records"))
    if total is None:
        raise DealsError("Steam query did not say how many games matched")
    raw_items = response.get("store_items") or []
    if not isinstance(raw_items, list):
        raise DealsError("Steam query response was missing store_items")
    appids: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        appid = _as_int(item.get("appid"))
        if appid is None:
            appid = _as_int(item.get("id"))
        if appid is not None:
            appids.append(str(appid))
    return total, appids, parse_store_items(payload)


def fetch_steam_free(client: HttpClient, config: Config) -> list[Deal]:
    print("Fetching Steam free-to-keep games...", file=sys.stderr)
    deals: list[Deal] = []
    seen: set[str] = set()
    start = 0
    total: int | None = None
    pages = 0
    while total is None or start < total:
        pages += 1
        if pages > 10:
            raise DealsError("Steam free-game search exceeded 10 pages")
        payload = client.get_json(steam_free_url(config, start))
        if not isinstance(payload, dict) or not payload.get("success"):
            raise DealsError("Steam free-game search did not succeed")
        total = _as_int(payload.get("total_count"))
        if total is None:
            raise DealsError("Steam free-game search did not include total_count")
        found = parse_search_html(str(payload.get("results_html") or ""))
        fresh = [deal for deal in found if deal.external_id not in seen]
        if total > 0 and not fresh:
            break
        for deal in fresh:
            seen.add(deal.external_id)
            deals.append(deal)
        start += 50
        if start < total:
            client.pause(config.request_pause_seconds)
    print(f"Steam free-to-keep games: {len(deals)}", file=sys.stderr)
    return deals


def fetch_steam_deals(client: HttpClient, config: Config) -> list[Deal]:
    """Read the global top-seller chart and keep each row's position as its rank."""

    print(
        f"Fetching the first {config.steam_topseller_rows} Steam global top sellers...",
        file=sys.stderr,
    )
    deals: list[Deal] = []
    seen: set[str] = set()
    start = 0
    total: int | None = None
    while start < config.steam_topseller_rows:
        count = min(50, config.steam_topseller_rows - start)
        payload = client.get_json(steam_topseller_url(config, start, count))
        if not isinstance(payload, dict) or not payload.get("success"):
            raise DealsError("Steam top-seller search did not succeed")
        total = _as_int(payload.get("total_count"))
        found = parse_topseller_html(str(payload.get("results_html") or ""), start_rank=start + 1)
        if not found:
            break
        for deal in found:
            if deal.external_id in seen:
                continue
            seen.add(deal.external_id)
            deals.append(deal)
        start += count
        if total is not None and start >= total:
            break
        client.pause(config.request_pause_seconds)
    print(f"Steam global top-seller rows: {len(deals)}", file=sys.stderr)
    return deals


def enrich_steam_sale_ends(client: HttpClient, selection: AlertSelection, config: Config) -> AlertSelection:
    """Attach sale end times for the chosen Steam deals. Ranking does not use them."""

    steam = [deal for deal in selection if deal.kind == "deal" and deal.source == "steam"]
    if not steam or not hasattr(client, "get_json"):
        return selection
    try:
        ends = _sale_end_stamps(client, [int(deal.external_id) for deal in steam], config)
    except (DealsError, OSError, ValueError) as exc:
        print(f"Steam sale end dates were not available: {exc}", file=sys.stderr)
        return selection
    updated = []
    for deal in selection:
        stamp = ends.get(deal.external_id)
        if stamp and deal.kind == "deal" and deal.source == "steam":
            updated.append(
                replace(
                    deal,
                    ends_at=datetime.fromtimestamp(stamp, timezone.utc),
                    key=f"steam-deal:{deal.external_id}:{stamp}",
                )
            )
        else:
            updated.append(deal)
    return AlertSelection(updated, list(getattr(selection, "notes", [])))


def _sale_end_stamps(client: HttpClient, appids: list[int], config: Config) -> dict[str, int]:
    payload = {
        "ids": [{"appid": appid} for appid in appids],
        "context": {
            "language": config.steam_language,
            "country_code": config.steam_country,
            "steam_realm": 1,
        },
        "data_request": {"include_all_purchase_options": True},
    }
    encoded = urllib.parse.quote(json.dumps(payload, separators=(",", ":")))
    url = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json=" + encoded
    response = client.get_json(url)
    if not isinstance(response, dict):
        raise DealsError("Steam item lookup was not a JSON object")
    items = (response.get("response") or {}).get("store_items") or []
    ends: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        appid = _as_int(item.get("appid")) or _as_int(item.get("id"))
        option = item.get("best_purchase_option") or {}
        if appid is None or not isinstance(option, dict):
            continue
        stamps = []
        for discount in option.get("active_discounts") or []:
            if isinstance(discount, dict):
                stamp = _as_int(discount.get("discount_end_date"))
                if stamp and stamp > 0:
                    stamps.append(stamp)
        if stamps:
            ends[str(appid)] = min(stamps)
    return ends


def fetch_steam(client: HttpClient, config: Config) -> list[Deal]:
    """Free-to-keep games always. Paid discounts only when enable_deals is on.

    If the discount query also knows that a free app has an end time, that
    record replaces the search hit so the alert can say when it ends.
    """

    free_games = fetch_steam_free(client, config)
    if not config.enable_deals:
        print("Paid Steam deal alerts are off (enable_deals is false).", file=sys.stderr)
        return free_games
    free = {deal.external_id: deal for deal in free_games}
    for deal in fetch_steam_deals(client, config):
        existing = free.get(deal.external_id)
        if existing is None:
            free[deal.external_id] = deal
        elif deal.kind == "free_to_keep" and deal.ends_at and existing.ends_at is None:
            free[deal.external_id] = deal
    return list(free.values())
