"""Discord embeds and the text used by --dry-run."""

import re

from deals_bot.models import Deal
from deals_bot.schedule import format_sale_end_eastern

ALLOWED_MENTIONS = {"parse": []}

STEAM_COLOR = 0x3C87C6
PLAYSTATION_COLOR = 0xD22314
EPIC_COLOR = 0xEDE1C1
XBOX_COLOR = 0x107C10
PSPLUS_COLOR = 0xD22314

REDDOT_EMOJI = "<:reddot:1570533045914570853>"
STAR_EMOJI = "<:star:1570533079636775105>"
HEADING_PREFIX = f"{REDDOT_EMOJI} "
HEADING_SUFFIX = f" {STAR_EMOJI}"

# Banner images live in assets/ and are posted by URL. Keep both URLs here.
BANNER_FREE_URL = (
    "https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-free.png"
)
BANNER_PAID_URL = (
    "https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-paid.png"
)
BANNER_PLAYTESTS_URL = (
    "https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-playtests.png"
)
NO_PLAYTEST_END = "No end date posted"
JOIN_PLAYTEST = "Join the Playtest"
REQUEST_ACCESS = "Request Access"
STEAM_PLAYTESTS_CATALOG_URL = "https://store.steampowered.com/search/?category1=989"
STEAMPLAYTESTS_URL = "https://steamplaytests.com/"
PLAYTESTS_VIEW_ALL = (
    "View all playtests: "
    f"[Steam]({STEAM_PLAYTESTS_CATALOG_URL}) · "
    f"[SteamPlaytests]({STEAMPLAYTESTS_URL})"
)

# Discord embed limits. Stay under them even if a title is unusually long.
EMBED_TITLE_LIMIT = 256
EMBED_DESCRIPTION_LIMIT = 4096
EMBED_FOOTER_LIMIT = 2048
MESSAGE_EMBED_CHAR_LIMIT = 6000
MAX_EMBEDS_PER_MESSAGE = 10
NOTHING_ON_OFFER = "Nothing is on offer right now."

_PSPLUS_LINE = re.compile(
    r"^[•\-\*]\s*(?P<title>.+?)\s*\((?P<platform>[^)]+)\)\s*$"
)


def inner_heading(title: str) -> str:
    """Return the store heading without the surrounding server emojis."""

    text = title or ""
    if (
        text.startswith(HEADING_PREFIX)
        and text.endswith(HEADING_SUFFIX)
        and len(text) >= len(HEADING_PREFIX) + len(HEADING_SUFFIX)
    ):
        return text[len(HEADING_PREFIX) : len(text) - len(HEADING_SUFFIX)]
    return text


def store_heading(name: str) -> str:
    """Wrap a store heading in the server emojis, truncating only the inner text."""

    budget = EMBED_TITLE_LIMIT - len(HEADING_PREFIX) - len(HEADING_SUFFIX)
    inner = name[: max(0, budget)]
    return f"{HEADING_PREFIX}{inner}{HEADING_SUFFIX}"


def truncate_heading(title: str) -> str:
    """Keep emoji markup intact when a wrapped heading has to be shortened."""

    if (
        title.startswith(HEADING_PREFIX)
        and title.endswith(HEADING_SUFFIX)
        and len(title) >= len(HEADING_PREFIX) + len(HEADING_SUFFIX)
    ):
        inner = title[len(HEADING_PREFIX) : len(title) - len(HEADING_SUFFIX)]
        return store_heading(inner)
    return title[:EMBED_TITLE_LIMIT]


def banner_embed(url: str) -> dict:
    """Image-only embed. No title, description, or color."""

    return {"image": {"url": url}}


def _escape_markdown(text: str) -> str:
    """Keep a game title from breaking a Discord Markdown link."""

    escaped = []
    for char in text:
        if char in {"\\", "`", "*", "_", "~", "|", "[", "]"}:
            escaped.append("\\" + char)
        else:
            escaped.append(char)
    return "".join(escaped)


def markdown_title_link(title: str, url: str) -> str:
    """Clickable Discord Markdown title. The raw URL stays hidden."""

    safe_title = _escape_markdown(title.strip() or "Deal")
    safe_url = (url or "").replace(")", "%29").replace(" ", "%20")
    return f"[{safe_title}]({safe_url})"


def compact_count(count: int) -> str:
    """409000 -> 409k, matching the compact review counts in the roundup."""

    if count >= 1_000_000:
        value = count / 1_000_000
        suffix = "M"
    elif count >= 1000:
        value = count / 1000
        suffix = "k"
    else:
        return str(count)
    if value >= 10 or abs(value - round(value)) < 0.05:
        return f"{int(round(value))}{suffix}"
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{text}{suffix}"


def _paid_price_bits(deal: Deal) -> str:
    parts = [f"**{deal.price}**"]
    if deal.original_price:
        parts.append(f"~~{deal.original_price}~~")
    if deal.discount_percent is not None:
        parts.append(f"`-{deal.discount_percent}%`")
    return " ".join(parts)


def paid_deal_headline(deal: Deal) -> str:
    return f"{markdown_title_link(deal.title, deal.url)} — {_paid_price_bits(deal)}"


def _free_price_bits(deal: Deal) -> str:
    parts = ["**Free**"]
    if deal.original_price:
        parts.append(f"~~{deal.original_price}~~")
    parts.append("`-100%`")
    return " ".join(parts)


def free_deal_headline(deal: Deal) -> str:
    return f"{markdown_title_link(deal.title, deal.url)} — {_free_price_bits(deal)}"


def _steam_review_bit(deal: Deal) -> str | None:
    if deal.percent_positive is None and not deal.review_label:
        return None
    bits = []
    if deal.percent_positive is not None:
        bits.append(f"{deal.percent_positive}%")
    if deal.review_label:
        bits.append(deal.review_label)
    text = " ".join(bits)
    if deal.review_count:
        text += f" ({compact_count(deal.review_count)})"
    return text


def steam_metadata_line(deal: Deal, *, include_end: bool = True) -> str:
    parts: list[str] = []
    reviews = _steam_review_bit(deal)
    if reviews:
        parts.append(reviews)
    if deal.popularity is not None:
        parts.append(f"#{deal.popularity} Top Seller")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    return " · ".join(parts)


def playstation_metadata_line(deal: Deal, *, include_end: bool = True) -> str:
    parts: list[str] = []
    if deal.popularity is not None:
        parts.append(f"Deals Rank #{deal.popularity}")
    else:
        parts.append(deal.platform or "PlayStation 5")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    return " · ".join(parts)


def epic_paid_metadata_line(deal: Deal, *, include_end: bool = True) -> str:
    parts: list[str] = []
    if deal.popularity is not None:
        parts.append(f"#{deal.popularity} Top Seller")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    return " · ".join(parts)


def playtest_headline(deal: Deal) -> str:
    access = deal.price or JOIN_PLAYTEST
    return f"{markdown_title_link(deal.title, deal.url)} — **{access}**"


def playtest_metadata_line(deal: Deal) -> str:
    if deal.blurb:
        return deal.blurb
    parts: list[str] = []
    if deal.price == JOIN_PLAYTEST:
        parts.append("Instant access")
    elif deal.price == REQUEST_ACCESS:
        parts.append("Request access")
    if deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    else:
        parts.append(deal.ends_label or NO_PLAYTEST_END)
    return " · ".join(parts)


def playtests_embed(deals: list[Deal]) -> dict:
    """Color-coded Steam playtest embed for the permanent playtests board."""

    blocks = [
        _deal_block(playtest_headline(deal), playtest_metadata_line(deal))
        for deal in deals
    ]
    body = "\n\n".join(blocks) if blocks else NOTHING_ON_OFFER
    return _paid_embed(
        title=store_heading("Steam Playtests"),
        description=f"{body}\n\n{PLAYTESTS_VIEW_ALL}",
        color=STEAM_COLOR,
        footer="Steam",
    )


def xbox_paid_metadata_line(deal: Deal, *, include_end: bool = True) -> str:
    parts: list[str] = []
    if deal.popularity is not None:
        parts.append(f"#{deal.popularity} Game Deal")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    return " · ".join(parts)


def _shared_end(deals: list[Deal]):
    """Return the common sale end when every deal has the same timestamp."""

    if not deals:
        return None
    ends = [deal.ends_at for deal in deals]
    if any(moment is None for moment in ends):
        return None
    first = ends[0]
    if all(moment == first for moment in ends):
        return first
    return None


def _deal_block(headline: str, metadata: str) -> str:
    if metadata:
        return f"{headline}\n{metadata}"
    return headline


def steam_top_deals_embed(deals: list[Deal]) -> dict:
    """Color-coded Steam paid-deal embed for the paid-deals roundup."""

    blocks = [
        _deal_block(
            paid_deal_headline(deal),
            steam_metadata_line(deal, include_end=True),
        )
        for deal in deals
    ]
    return _paid_embed(
        title=store_heading("Steam Top Deals"),
        description="\n\n".join(blocks),
        color=STEAM_COLOR,
        footer="Steam",
    )


def playstation_top_deals_embed(deals: list[Deal]) -> dict:
    """Color-coded PlayStation 5 paid-deal embed for the paid-deals roundup."""

    blocks = [
        _deal_block(
            paid_deal_headline(deal),
            playstation_metadata_line(deal, include_end=True),
        )
        for deal in deals
    ]
    return _paid_embed(
        title=store_heading("PlayStation 5 Top Deals"),
        description="\n\n".join(blocks),
        color=PLAYSTATION_COLOR,
        footer="PlayStation Store (US · PS5)",
    )


def epic_top_deals_embed(deals: list[Deal]) -> dict:
    """Color-coded Epic paid-deal embed for the paid-deals roundup."""

    blocks = [
        _deal_block(
            paid_deal_headline(deal),
            epic_paid_metadata_line(deal, include_end=True),
        )
        for deal in deals
    ]
    return _paid_embed(
        title=store_heading("Epic Top Deals"),
        description="\n\n".join(blocks),
        color=EPIC_COLOR,
        footer="Epic Games Store US",
    )


def xbox_top_deals_embed(deals: list[Deal]) -> dict:
    """Color-coded Xbox paid-deal embed for the paid-deals roundup."""

    blocks = [
        _deal_block(
            paid_deal_headline(deal),
            xbox_paid_metadata_line(deal, include_end=True),
        )
        for deal in deals
    ]
    return _paid_embed(
        title=store_heading("Xbox Top Deals"),
        description="\n\n".join(blocks),
        color=XBOX_COLOR,
        footer="Xbox Store US",
    )


def _paid_embed(*, title: str, description: str, color: int, footer: str) -> dict:
    return {
        "title": truncate_heading(title),
        "description": description[:EMBED_DESCRIPTION_LIMIT],
        "color": color,
        "footer": {"text": footer[:EMBED_FOOTER_LIMIT]},
    }


def _list_embed(
    *,
    title: str,
    description: str,
    color: int,
    footer: str,
    url: str | None = None,
) -> dict:
    embed = {
        "title": truncate_heading(title),
        "description": description,
        "color": color,
        "footer": {"text": footer[:EMBED_FOOTER_LIMIT]},
    }
    if url:
        embed["url"] = url
    return embed


def paid_roundup_embeds(deals: list[Deal]) -> list[dict]:
    """Store embeds for the paid roundup. A store with no paid deals is omitted."""

    steam = [deal for deal in deals if deal.kind == "deal" and deal.source == "steam"]
    playstation = [
        deal for deal in deals if deal.kind == "deal" and deal.source == "ps_store"
    ]
    epic = [deal for deal in deals if deal.kind == "deal" and deal.source == "epic"]
    xbox = [deal for deal in deals if deal.kind == "deal" and deal.source == "xbox"]
    embeds: list[dict] = []
    if steam:
        embeds.append(steam_top_deals_embed(steam))
    if playstation:
        embeds.append(playstation_top_deals_embed(playstation))
    if epic:
        embeds.append(epic_top_deals_embed(epic))
    if xbox:
        embeds.append(xbox_top_deals_embed(xbox))
    return embeds


def _free_store_meta(deal: Deal) -> tuple[str, str, int, str]:
    if deal.source == "epic":
        return store_heading("Epic Free Games"), "Epic Games Store", EPIC_COLOR, "Epic Games Store US"
    if deal.source == "ps_store":
        return (
            store_heading("PlayStation Free Games"),
            "PlayStation Store",
            PLAYSTATION_COLOR,
            "PlayStation Store US",
        )
    return store_heading("Steam Free Games"), "Steam", STEAM_COLOR, "Steam"


def free_metadata_line(deal: Deal, *, include_end: bool) -> str:
    parts: list[str] = []
    if deal.source == "steam":
        reviews = _steam_review_bit(deal)
        if reviews:
            parts.append(reviews)
        elif deal.popularity is not None:
            parts.append(f"#{deal.popularity} Top Seller")
        else:
            parts.append("Steam")
    elif deal.source == "epic":
        parts.append("Epic Games Store")
    else:
        parts.append(deal.platform or "PlayStation Store")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    elif include_end and deal.ends_label:
        parts.append(deal.ends_label)
    return " · ".join(parts)


def _free_footer(label: str, deals: list[Deal], shared_end) -> str:
    if shared_end is None:
        return label
    when = format_sale_end_eastern(shared_end)
    if len(deals) == 1:
        return f"{label} · Ends {when}"
    return f"{label} · All {len(deals)} end {when}"


def _pack_blocks(blocks: list[tuple[str, Deal]]) -> list[tuple[str, list[Deal]]]:
    """Split complete game blocks so no recorded game is dropped from the post."""

    packed: list[tuple[str, list[Deal]]] = []
    current_blocks: list[str] = []
    current_deals: list[Deal] = []
    current_len = 0
    for block, deal in blocks:
        extra = len(block) if not current_blocks else len(block) + 2
        if current_blocks and current_len + extra > EMBED_DESCRIPTION_LIMIT:
            packed.append(("\n\n".join(current_blocks), current_deals))
            current_blocks = [block]
            current_deals = [deal]
            current_len = len(block)
            continue
        current_blocks.append(block)
        current_deals.append(deal)
        current_len += extra
    if current_blocks:
        packed.append(("\n\n".join(current_blocks), current_deals))
    return packed


def free_store_embeds(deals: list[Deal]) -> list[tuple[dict, list[Deal]]]:
    """One compact embed per store, split only when Discord limits require it."""

    if not deals:
        return []
    title, _store, color, footer_label = _free_store_meta(deals[0])
    shared_end = _shared_end(deals)
    include_end = shared_end is None
    blocks = [
        (
            _deal_block(
                free_deal_headline(deal),
                free_metadata_line(deal, include_end=include_end),
            ),
            deal,
        )
        for deal in deals
    ]
    packed = _pack_blocks(blocks)
    embeds = []
    for description, chunk in packed:
        chunk_shared = shared_end if shared_end is not None else _shared_end(chunk)
        embeds.append(
            (
                _list_embed(
                    title=title,
                    description=description,
                    color=color,
                    footer=_free_footer(footer_label, chunk, chunk_shared),
                ),
                chunk,
            )
        )
    return embeds


def psplus_games(deal: Deal) -> list[tuple[str, str]]:
    games: list[tuple[str, str]] = []
    for raw in (deal.blurb or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        matched = _PSPLUS_LINE.match(line)
        if matched:
            games.append((matched.group("title").strip(), matched.group("platform").strip()))
        else:
            games.append((line.lstrip("•-* ").strip() or deal.title, deal.platform))
    return games


def psplus_embed(deal: Deal) -> dict:
    """One monthly PlayStation Plus embed in the compact list style."""

    blocks = []
    for title, platform in psplus_games(deal):
        blocks.append(_deal_block(f"**{_escape_markdown(title)}**", platform))
    footer = "PlayStation Plus Essential"
    if deal.ends_label:
        footer = f"{footer} · {deal.ends_label}"
    elif deal.ends_at is not None:
        footer = f"{footer} · Ends {format_sale_end_eastern(deal.ends_at)}"
    return _list_embed(
        title=store_heading(deal.title),
        description="\n\n".join(blocks),
        color=PSPLUS_COLOR,
        footer=footer,
        url=deal.url,
    )


def _embed_char_count(embed: dict) -> int:
    total = len(str(embed.get("title") or ""))
    total += len(str(embed.get("description") or ""))
    footer = embed.get("footer") or {}
    if isinstance(footer, dict):
        total += len(str(footer.get("text") or ""))
    for field in embed.get("fields") or []:
        if isinstance(field, dict):
            total += len(str(field.get("name") or ""))
            total += len(str(field.get("value") or ""))
    author = embed.get("author") or {}
    if isinstance(author, dict):
        total += len(str(author.get("name") or ""))
    return total


def _free_items(deals: list[Deal]) -> list[tuple[dict, list[Deal]]]:
    items: list[tuple[dict, list[Deal]]] = []
    for deal in deals:
        if deal.kind == "psplus":
            items.append((psplus_embed(deal), [deal]))
    for source in ("steam", "ps_store", "epic"):
        group = [
            deal
            for deal in deals
            if deal.kind == "free_to_keep" and deal.source == source
        ]
        items.extend(free_store_embeds(group))
    leftover = [
        deal
        for deal in deals
        if deal.kind == "free_to_keep" and deal.source not in {"steam", "ps_store", "epic"}
    ]
    items.extend(free_store_embeds(leftover))
    return items


def empty_board_payload(banner_url: str | None) -> dict:
    """Keep the banner and one short line when a board has nothing on offer."""

    embeds = []
    if banner_url:
        embeds.append(banner_embed(banner_url))
    embeds.append({"description": NOTHING_ON_OFFER})
    return {
        "embeds": embeds,
        "allowed_mentions": dict(ALLOWED_MENTIONS),
    }


def payload_fits(payload: dict) -> bool:
    embeds = payload.get("embeds") or []
    if len(embeds) > MAX_EMBEDS_PER_MESSAGE:
        return False
    if sum(_embed_char_count(embed) for embed in embeds) > MESSAGE_EMBED_CHAR_LIMIT:
        return False
    for embed in embeds:
        if len(str(embed.get("title") or "")) > EMBED_TITLE_LIMIT:
            return False
        if len(str(embed.get("description") or "")) > EMBED_DESCRIPTION_LIMIT:
            return False
        footer = embed.get("footer") if isinstance(embed.get("footer"), dict) else {}
        if len(str(footer.get("text") or "")) > EMBED_FOOTER_LIMIT:
            return False
    return True


def payloads_equal(left: dict | None, right: dict | None) -> bool:
    if left is None or right is None:
        return left is right
    return _canonical_payload(left) == _canonical_payload(right)


def _canonical_payload(payload: dict) -> dict:
    embeds = []
    for embed in payload.get("embeds") or []:
        if not isinstance(embed, dict):
            continue
        item = {}
        if embed.get("title"):
            item["title"] = embed.get("title")
        if embed.get("description"):
            item["description"] = embed.get("description")
        if embed.get("url"):
            item["url"] = embed.get("url")
        if embed.get("color") is not None:
            item["color"] = embed.get("color")
        footer = embed.get("footer") if isinstance(embed.get("footer"), dict) else None
        if footer and footer.get("text"):
            item["footer"] = {"text": footer.get("text")}
        image = embed.get("image") if isinstance(embed.get("image"), dict) else None
        if image and image.get("url"):
            item["image"] = {"url": image.get("url")}
        embeds.append(item)
    return {
        "embeds": embeds,
        "allowed_mentions": payload.get("allowed_mentions") or dict(ALLOWED_MENTIONS),
    }


def _drop_lowest_ranked(deals: list[Deal], *, paid: bool, playtests: bool = False) -> list[Deal]:
    if not deals:
        return []
    if playtests:
        ranked = sorted(
            deals,
            key=lambda deal: (
                deal.popularity if deal.popularity is not None else 10**9,
                deal.title.casefold(),
                deal.key,
            ),
        )
        drop = ranked[-1]
        return [deal for deal in deals if deal.key != drop.key]
    if paid:
        ranked = sorted(
            deals,
            key=lambda deal: (
                0
                if deal.source == "steam"
                else 1
                if deal.source == "ps_store"
                else 2
                if deal.source == "epic"
                else 3,
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.review_count or 0),
                -(deal.discount_percent or 0),
                deal.title.casefold(),
                deal.key,
            ),
        )
        drop = ranked[-1]
        return [deal for deal in deals if deal.key != drop.key]
    free_games = [deal for deal in deals if deal.kind == "free_to_keep"]
    if free_games:
        drop = free_games[-1]
        return [deal for deal in deals if deal.key != drop.key]
    return deals[:-1]


def _build_free_payload(deals: list[Deal], banner_url: str | None) -> dict:
    deals = [deal for deal in deals if deal.kind != "playtest"]
    if not deals:
        return empty_board_payload(banner_url or BANNER_FREE_URL)
    items = _free_items(deals)
    embeds = [embed for embed, _chunk in items]
    payload = {
        "embeds": embeds,
        "allowed_mentions": dict(ALLOWED_MENTIONS),
    }
    if banner_url:
        payload["embeds"] = [banner_embed(banner_url), *embeds]
    return payload


def _build_paid_payload(deals: list[Deal], banner_url: str | None) -> dict:
    paid = [deal for deal in deals if deal.kind == "deal"]
    if not paid:
        return empty_board_payload(banner_url or BANNER_PAID_URL)
    embeds = paid_roundup_embeds(paid)
    payload = {
        "embeds": embeds,
        "allowed_mentions": dict(ALLOWED_MENTIONS),
    }
    if banner_url:
        payload["embeds"] = [banner_embed(banner_url), *embeds]
    return payload


def _build_playtests_payload(deals: list[Deal], banner_url: str | None) -> dict:
    playtests = [deal for deal in deals if deal.kind == "playtest"]
    embeds = [playtests_embed(playtests)]
    payload = {
        "embeds": embeds,
        "allowed_mentions": dict(ALLOWED_MENTIONS),
    }
    if banner_url:
        payload["embeds"] = [banner_embed(banner_url), *embeds]
    return payload


def _board_kind(*, paid: bool, banner_url: str | None, board: str | None) -> str:
    if board:
        return board
    if paid:
        return "paid"
    if banner_url and "banner-playtests" in banner_url:
        return "playtests"
    if banner_url and "banner-paid" in banner_url:
        return "paid"
    return "free"


def fit_board(
    deals: list[Deal],
    *,
    paid: bool = False,
    banner_url: str | None = None,
    board: str | None = None,
) -> tuple[dict, list[Deal]]:
    """Build one board message, dropping the lowest-ranked deals if needed."""

    remaining = list(deals)
    kind = _board_kind(paid=paid, banner_url=banner_url, board=board)
    if kind == "playtests":
        banner = banner_url or BANNER_PLAYTESTS_URL
    elif kind == "paid":
        banner = banner_url or BANNER_PAID_URL
    else:
        banner = banner_url or BANNER_FREE_URL
    while True:
        if kind == "playtests":
            payload = _build_playtests_payload(remaining, banner)
        elif kind == "paid":
            payload = _build_paid_payload(remaining, banner)
        else:
            payload = _build_free_payload(remaining, banner)
        if payload_fits(payload) or not remaining:
            return payload, remaining
        remaining = _drop_lowest_ranked(
            remaining,
            paid=kind == "paid",
            playtests=kind == "playtests",
        )


def board_payload(
    deals: list[Deal],
    *,
    paid: bool = False,
    banner_url: str | None = None,
    board: str | None = None,
) -> dict:
    payload, _kept = fit_board(deals, paid=paid, banner_url=banner_url, board=board)
    return payload


def alert_batches(deals: list[Deal], batch_size: int) -> list[tuple[dict, list[Deal]]]:
    """One Free Loot payload and one Top Deals payload. Never split a board."""

    others = [deal for deal in deals if deal.kind not in {"deal", "playtest"}]
    paid = [deal for deal in deals if deal.kind == "deal"]
    playtests = [deal for deal in deals if deal.kind == "playtest"]
    batches: list[tuple[dict, list[Deal]]] = []
    if others:
        payload, kept = fit_board(others, paid=False, banner_url=BANNER_FREE_URL)
        batches.append((payload, kept))
    if paid:
        payload, kept = fit_board(paid, paid=True, banner_url=BANNER_PAID_URL)
        batches.append((payload, kept))
    if playtests:
        payload, kept = fit_board(
            playtests,
            banner_url=BANNER_PLAYTESTS_URL,
            board="playtests",
        )
        batches.append((payload, kept))
    return batches


def message_payloads(deals: list[Deal], batch_size: int) -> list[dict]:
    """Compact store lists for free games, PS Plus months, and paid deals."""

    return [payload for payload, _chunk in alert_batches(deals, batch_size)]


def rebuild_tracked_payload(
    deals: list[Deal],
    *,
    banner_url: str | None,
    batch_size: int = MAX_EMBEDS_PER_MESSAGE,
) -> dict | None:
    """Rebuild one already-posted board from the deals that are still live.

    An empty board keeps its banner and a short line so the message can be
    edited later instead of deleted.
    """

    playtests = bool(deals) and all(deal.kind == "playtest" for deal in deals)
    paid = bool(deals) and all(deal.kind == "deal" for deal in deals)
    if not deals:
        playtests = bool(banner_url and "banner-playtests" in banner_url)
        paid = bool(banner_url and "banner-paid" in banner_url)
    board = "playtests" if playtests else "paid" if paid else "free"
    payload, _kept = fit_board(deals, paid=paid, banner_url=banner_url, board=board)
    return payload


def _render_embed(embed: dict) -> list[str]:
    """Turn one embed into dry-run lines. Banner embeds have no title."""

    sections: list[str] = []
    title = embed.get("title")
    image = embed.get("image") if isinstance(embed.get("image"), dict) else {}
    image_url = image.get("url") if isinstance(image, dict) else None
    if title:
        sections.append(f"[{title}]")
    elif image_url:
        sections.append(f"[banner] {image_url}")
    description = embed.get("description") or ""
    if description:
        sections.append(description)
    footer = embed.get("footer") if isinstance(embed.get("footer"), dict) else {}
    footer_text = footer.get("text") if isinstance(footer, dict) else None
    if footer_text:
        sections.append(footer_text)
    return sections


def _render_embeds(embeds: list[dict]) -> str:
    sections: list[str] = []
    for embed in embeds:
        sections.extend(_render_embed(embed))
    return "\n".join(sections)


def render_roundup(deals: list[Deal]) -> str:
    paid = [deal for deal in deals if deal.kind == "deal"]
    chunks = [
        _render_embeds(payload.get("embeds") or [])
        for payload, _chunk in alert_batches(paid, MAX_EMBEDS_PER_MESSAGE)
    ]
    return "\n\n".join(chunk for chunk in chunks if chunk)


def render_playtests(deals: list[Deal]) -> str:
    playtests = [deal for deal in deals if deal.kind == "playtest"]
    payload, _kept = fit_board(
        playtests,
        banner_url=BANNER_PLAYTESTS_URL,
        board="playtests",
    )
    return _render_embeds(payload.get("embeds") or [])


def render_steam_digest(deals: list[Deal]) -> str:
    return render_roundup(deals)


def render_alerts(deals: list[Deal], batch_size: int = 10) -> str:
    """Dry-run text that mirrors the compact Discord embeds."""

    chunks = []
    for payload, _deals in alert_batches(deals, batch_size):
        chunks.append(_render_embeds(payload.get("embeds") or []))
    return "\n\n".join(chunk for chunk in chunks if chunk)
