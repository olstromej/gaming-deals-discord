"""Adopt webhook messages that were posted before tracking existed."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from deals_bot.discord import get_message, parse_message_ids
from deals_bot.errors import DealsError
from deals_bot.format import (
    JOIN_PLAYTEST,
    NOTHING_ON_OFFER,
    PLAYTESTS_VIEW_ALL,
    REQUEST_ACCESS,
    inner_heading,
)
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.schedule import format_sale_end_eastern
from deals_bot.state import State
from deals_bot.tracking import banner_url_from_payload, track_message

_LINK = re.compile(r"\[(?P<title>(?:\\.|[^\]])+)\]\((?P<url>[^)]+)\)")
_PAID = re.compile(
    r"^(?P<link>\[(?:\\.|[^\]])+\]\([^)]+\)) — \*\*(?P<price>[^*]+)\*\*"
    r"(?: ~~(?P<original>[^~]+)~~)?"
    r"(?: `-(?P<discount>\d+)%`)?"
    r"\s*$"
)
_FREE = re.compile(
    r"^(?P<link>\[(?:\\.|[^\]])+\]\([^)]+\)) — \*\*Free\*\*"
    r"(?: ~~(?P<original>[^~]+)~~)?"
    r" `-100%`\s*$"
)
_PLAYTEST = re.compile(
    r"^(?P<link>\[(?:\\.|[^\]])+\]\([^)]+\)) — \*\*(?P<access>Join the Playtest|Request Access)\*\*\s*$"
)
_STEAM_APP = re.compile(r"store\.steampowered\.com/app/(\d+)")
_PS_PRODUCT = re.compile(r"store\.playstation\.com/[^/]+/product/([^/?#]+)")
_EPIC_SLUG = re.compile(r"store\.epicgames\.com/[^/]+/(?:p|bundles)/([^/?#]+)")
_XBOX_PRODUCT = re.compile(
    r"(?:xbox\.com/[^/]+/games/store/[^/]+/|microsoft\.com/(?:[^/]+/)?(?:store/)?(?:p/[^/]+/|productId/)?)([A-Za-z0-9]{12})",
    re.IGNORECASE,
)
_ENDS = re.compile(
    r"Ends (?P<mon>[A-Za-z]{3}) (?P<day>\d{1,2}), (?P<year>\d{4}) at "
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2}) (?P<ampm>AM|PM) ET"
)
_RANK = re.compile(r"#(?P<rank>\d+) Top Seller")
_PS_RANK = re.compile(r"Deals Rank #(?P<rank>\d+)")
_REVIEWS = re.compile(
    r"(?P<pct>\d+)% (?P<label>.+?)(?: \((?P<count>[^)]+)\))?$"
)
_PSPLUS_GAME = re.compile(r"^\*\*(?P<title>.+)\*\*$")
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def adopt_messages(
    state: State,
    raw_ids: str,
    *,
    client: HttpClient,
    env: dict[str, str],
    dry_run: bool = False,
) -> int:
    """Read webhook messages, match them to seen deals, and start tracking.

    Nothing is edited or posted. Running this twice is safe: an id that is
    already tracked is left as it is.
    """

    message_ids = parse_message_ids(raw_ids)
    adopted = 0
    pending: dict[str, dict] = {}
    for message_id in message_ids:
        if message_id in state.messages:
            print(f"Message {message_id} is already tracked.")
            continue
        payload = get_message(client, message_id, env=env)
        deals = match_message(payload, state)
        pending[message_id] = track_message(
            message_id,
            deals,
            banner_url=banner_url_from_payload(payload),
            posted_at=_posted_at(payload),
        )
        adopted += 1
        titles = ", ".join(deal.title for deal in deals)
        print(f"Matched message {message_id}: {titles}")
    if dry_run:
        print("Dry run. Tracked messages were not saved.")
        return adopted
    if pending:
        state.messages.update(pending)
    return adopted


def match_message(payload: dict, state: State) -> list[Deal]:
    embeds = payload.get("embeds") or []
    if not isinstance(embeds, list) or not embeds:
        raise DealsError("Discord message has no embeds to match")
    deals: list[Deal] = []
    empty = False
    for embed in embeds:
        if not isinstance(embed, dict):
            continue
        if _is_banner(embed):
            continue
        description = str(embed.get("description") or "").strip()
        if description == NOTHING_ON_OFFER and not embed.get("title"):
            empty = True
            continue
        found = _deals_from_embed(embed, state)
        heading = inner_heading(str(embed.get("title") or ""))
        if not found and (heading == "Steam Playtests" or heading.endswith("Playtests")):
            empty = True
            continue
        deals.extend(found)
    if not deals and not empty:
        raise DealsError("Discord message had a banner but no deals to match")
    return deals


def _is_banner(embed: dict) -> bool:
    if embed.get("title") or embed.get("description"):
        return False
    image = embed.get("image") if isinstance(embed.get("image"), dict) else {}
    return bool(image.get("url"))


def _deals_from_embed(embed: dict, state: State) -> list[Deal]:
    heading = inner_heading(str(embed.get("title") or ""))
    description = str(embed.get("description") or "")
    footer = ""
    if isinstance(embed.get("footer"), dict):
        footer = str(embed["footer"].get("text") or "")
    if heading.startswith("PlayStation Plus Essential"):
        return [_match_psplus(heading, description, footer, embed, state)]
    if heading == "Steam Playtests" or heading.endswith("Playtests"):
        return _playtests_from_embed(description, state)
    blocks = [block.strip() for block in description.split("\n\n") if block.strip()]
    if not blocks:
        raise DealsError(f"Embed {heading or '(untitled)'} has no deal lines")
    shared_end = _shared_footer_end(footer)
    deals = []
    for block in blocks:
        deals.append(_match_block(heading, block, shared_end, state))
    return deals


def _match_psplus(heading: str, description: str, footer: str, embed: dict, state: State) -> Deal:
    matches = [
        (key, value)
        for key, value in state.seen.items()
        if value.get("source") == "psplus" and value.get("title") == heading
    ]
    if not matches:
        matches = [
            (key, value)
            for key, value in state.seen.items()
            if key.startswith("psplus:") and heading in (value.get("title") or "")
        ]
    if len(matches) != 1:
        raise DealsError(f"Could not match PlayStation Plus embed {heading!r} to one seen key")
    key, value = matches[0]
    ends_label = None
    prefix = "PlayStation Plus Essential · "
    if footer.startswith(prefix):
        ends_label = footer[len(prefix) :]
    blurb_lines = []
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    index = 0
    while index < len(lines):
        title_match = _PSPLUS_GAME.match(lines[index])
        if title_match and index + 1 < len(lines):
            title = _unescape(title_match.group("title"))
            platform = lines[index + 1]
            blurb_lines.append(f"• {title} ({platform})")
            index += 2
            continue
        index += 1
    if not blurb_lines:
        raise DealsError(f"PlayStation Plus embed {heading!r} had no games to match")
    return Deal(
        key=key,
        external_id=key,
        title=value.get("title") or heading,
        platform="PlayStation",
        source="psplus",
        kind="psplus",
        price="Included with PS Plus Essential",
        original_price=None,
        discount_percent=None,
        ends_at=None,
        ends_label=ends_label,
        url=str(embed.get("url") or ""),
        image_url=None,
        blurb="\n".join(blurb_lines),
    )


def _playtests_from_embed(description: str, state: State) -> list[Deal]:
    blocks = [block.strip() for block in description.split("\n\n") if block.strip()]
    deals = []
    saw_empty = False
    for block in blocks:
        if block == PLAYTESTS_VIEW_ALL or block.startswith("View all playtests:"):
            continue
        if block == NOTHING_ON_OFFER:
            saw_empty = True
            continue
        deals.append(_match_playtest_block(block, state))
    if not deals and not saw_empty and not blocks:
        raise DealsError("Steam Playtests embed has no playtest lines")
    return deals


def _match_playtest_block(block: str, state: State) -> Deal:
    lines = [line for line in block.splitlines() if line.strip()]
    if not lines:
        raise DealsError("Empty playtest block")
    headline = lines[0].strip()
    metadata = lines[1].strip() if len(lines) > 1 else ""
    parsed = _PLAYTEST.match(headline)
    if parsed is None:
        raise DealsError(f"Could not parse playtest line: {headline}")
    link = _LINK.search(parsed.group("link"))
    if link is None:
        raise DealsError("Playtest line has no store link")
    title = _unescape(link.group("title"))
    url = link.group("url")
    steam = _STEAM_APP.search(url)
    if steam is None:
        raise DealsError(f"Playtest line for {title!r} has no Steam app id")
    appid = steam.group(1)
    key = f"steam-playtest:{appid}"
    seen = state.seen.get(key) or {}
    access = parsed.group("access")
    ends_at = _parse_ends(metadata)
    ends_label = None if ends_at is not None else (
        "No end date posted" if "No end date posted" in metadata else None
    )
    return Deal(
        key=key,
        external_id=appid,
        title=seen.get("title") or title,
        platform="Steam",
        source="steam",
        kind="playtest",
        price=access if access in {JOIN_PLAYTEST, REQUEST_ACCESS} else JOIN_PLAYTEST,
        original_price=None,
        discount_percent=None,
        ends_at=ends_at,
        ends_label=ends_label,
        url=url,
        image_url=None,
        blurb=metadata,
    )


def _match_block(heading: str, block: str, shared_end: datetime | None, state: State) -> Deal:
    lines = [line for line in block.splitlines() if line.strip()]
    if not lines:
        raise DealsError(f"Empty deal block in {heading}")
    headline = lines[0].strip()
    metadata = lines[1].strip() if len(lines) > 1 else ""
    free = heading.endswith("Free Games")
    parsed = _FREE.match(headline) if free else _PAID.match(headline)
    if parsed is None:
        raise DealsError(f"Could not parse deal line in {heading}: {headline}")
    link = _LINK.search(parsed.group("link"))
    if link is None:
        raise DealsError(f"Deal line in {heading} has no store link")
    title = _unescape(link.group("title"))
    url = link.group("url")
    key = _match_seen_key(heading, title, url, parsed, state)
    seen = state.seen[key]
    ends_at = _parse_ends(metadata) or shared_end or _ends_from_key(key)
    discount = 100 if free else _as_int(parsed.groupdict().get("discount"))
    price = "Free" if free else parsed.group("price")
    original = parsed.groupdict().get("original")
    source, kind, platform = _source_kind(heading, url)
    popularity = None
    rank = _RANK.search(metadata) or _PS_RANK.search(metadata)
    if rank:
        popularity = int(rank.group("rank"))
    percent_positive = None
    review_label = None
    review_count = None
    review = _REVIEWS.match(metadata.split(" · ")[0]) if metadata else None
    if review and source == "steam":
        percent_positive = int(review.group("pct"))
        review_label = review.group("label")
        review_count = _compact_to_count(review.group("count"))
    external_id = _external_id(source, url, key)
    return Deal(
        key=key,
        external_id=external_id,
        title=seen.get("title") or title,
        platform=platform,
        source=source,
        kind=kind,
        price=price,
        original_price=original,
        discount_percent=discount,
        ends_at=ends_at,
        ends_label=None,
        url=url,
        image_url=None,
        blurb="",
        review_count=review_count,
        review_label=review_label,
        percent_positive=percent_positive,
        popularity=popularity,
    )


def _match_seen_key(heading: str, title: str, url: str, parsed, state: State) -> str:
    steam = _STEAM_APP.search(url)
    playstation = _PS_PRODUCT.search(url)
    xbox = _XBOX_PRODUCT.search(url)
    discount = parsed.groupdict().get("discount")
    candidates: list[str] = []
    if steam:
        appid = steam.group(1)
        prefixes = (f"steam-deal:{appid}:", f"steam:{appid}:")
        candidates = [key for key in state.seen if key.startswith(prefixes)]
    elif playstation:
        product_id = playstation.group(1)
        prefix = f"psn:{product_id}:"
        candidates = [key for key in state.seen if key.startswith(prefix)]
        if discount:
            discounted = [key for key in candidates if key.endswith(f":{discount}")]
            if discounted:
                candidates = discounted
    elif xbox or "Xbox" in heading:
        product_id = xbox.group(1) if xbox else ""
        prefix = f"xbox-deal:{product_id}:" if product_id else "xbox-deal:"
        candidates = [key for key in state.seen if key.startswith(prefix)]
        if not candidates:
            candidates = [
                key
                for key, value in state.seen.items()
                if value.get("source") == "xbox" and value.get("title") == title
            ]
        if discount:
            narrowed = [key for key in candidates if f":{discount}:" in key]
            if narrowed:
                candidates = narrowed
    else:
        source = "epic"
        candidates = [
            key
            for key, value in state.seen.items()
            if value.get("source") == source and value.get("title") == title
        ]
        if heading.endswith("Free Games"):
            candidates = [key for key in candidates if key.startswith("epic:")]
        elif heading.endswith("Top Deals"):
            epic_paid = [key for key in candidates if key.startswith("epic-deal:")]
            if epic_paid:
                candidates = epic_paid
            if discount:
                narrowed = [key for key in candidates if f":{discount}:" in key]
                if narrowed:
                    candidates = narrowed
    if len(candidates) != 1:
        raise DealsError(
            f"Could not match {title!r} in {heading} to one seen key"
            + (f" ({len(candidates)} candidates)" if candidates else "")
        )
    return candidates[0]


def _source_kind(heading: str, url: str) -> tuple[str, str, str]:
    if heading.endswith("Free Games"):
        kind = "free_to_keep"
    else:
        kind = "deal"
    if "Steam" in heading or "steampowered.com" in url:
        return "steam", kind, "Steam"
    if "PlayStation" in heading or "playstation.com" in url:
        return "ps_store", kind, "PlayStation 5"
    if "Xbox" in heading or "xbox.com" in url or "microsoft.com" in url:
        return "xbox", kind, "Xbox"
    return "epic", kind, "Epic Games Store"


def _external_id(source: str, url: str, key: str) -> str:
    if source == "steam":
        matched = _STEAM_APP.search(url)
        return matched.group(1) if matched else ""
    if source == "ps_store":
        matched = _PS_PRODUCT.search(url)
        return matched.group(1) if matched else ""
    if source == "xbox":
        matched = _XBOX_PRODUCT.search(url)
        if matched:
            return matched.group(1)
        parts = key.split(":")
        return parts[1] if len(parts) >= 2 else key
    parts = key.split(":")
    if len(parts) >= 3:
        return f"{parts[1]}:{parts[2]}"
    return key


def _shared_footer_end(footer: str) -> datetime | None:
    if "All " in footer or "Ends " in footer:
        return _parse_ends(footer)
    return None


def _parse_ends(text: str) -> datetime | None:
    matched = _ENDS.search(text or "")
    if not matched:
        return None
    month = _MONTHS.get(matched.group("mon").casefold())
    if month is None:
        return None
    hour = int(matched.group("hour"))
    minute = int(matched.group("minute"))
    ampm = matched.group("ampm")
    if ampm == "PM" and hour != 12:
        hour += 12
    if ampm == "AM" and hour == 12:
        hour = 0
    from zoneinfo import ZoneInfo

    local = datetime(
        int(matched.group("year")),
        month,
        int(matched.group("day")),
        hour,
        minute,
        tzinfo=ZoneInfo("America/New_York"),
    )
    # Round-trip through the same formatter so a bad parse cannot sneak in.
    if format_sale_end_eastern(local) not in text and format_sale_end_eastern(local) != (
        f"{matched.group('mon')} {int(matched.group('day'))}, {matched.group('year')} "
        f"at {matched.group('hour')}:{matched.group('minute')} {ampm} ET"
    ):
        formatted = format_sale_end_eastern(local)
        if formatted not in (text or "") and not text.endswith(formatted):
            pass
    return local.astimezone(timezone.utc)


def _ends_from_key(key: str) -> datetime | None:
    parts = key.split(":")
    if key.startswith("steam-deal:") and len(parts) == 3 and parts[2].isdigit():
        return datetime.fromtimestamp(int(parts[2]), timezone.utc)
    tail = parts[-1] if parts else ""
    if tail.endswith("Z") and "T" in tail:
        try:
            parsed = datetime.fromisoformat(tail.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text or "")


def _as_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _compact_to_count(text: str | None) -> int | None:
    if not text:
        return None
    raw = text.strip().casefold()
    try:
        if raw.endswith("k"):
            return int(float(raw[:-1]) * 1000)
        if raw.endswith("m"):
            return int(float(raw[:-1]) * 1_000_000)
        return int(raw.replace(",", ""))
    except ValueError:
        return None


def _posted_at(payload: dict) -> str:
    stamp = str(payload.get("timestamp") or "")
    if stamp:
        return stamp.replace("+00:00", "Z")
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
