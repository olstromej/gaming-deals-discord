"""Discord embeds and the text used by --dry-run."""

from deals_bot.models import Deal
from deals_bot.schedule import format_sale_end_eastern

ALLOWED_MENTIONS = {"parse": []}

STEAM_COLOR = 0x66C0F4
PLAYSTATION_COLOR = 0x0070D1

# Discord embed limits. Stay under them even if a title is unusually long.
EMBED_TITLE_LIMIT = 256
EMBED_DESCRIPTION_LIMIT = 4096
EMBED_FOOTER_LIMIT = 2048
MESSAGE_EMBED_CHAR_LIMIT = 6000


def _color(deal: Deal) -> int:
    if deal.kind == "psplus":
        return 0x00439C
    if deal.kind == "free_to_keep":
        return 0x2D8A39
    if deal.source == "ps_store":
        return PLAYSTATION_COLOR
    return STEAM_COLOR


def _footer(deal: Deal) -> str:
    if deal.source == "psplus":
        return "PlayStation Plus Essential"
    if deal.source == "ps_store":
        return "PlayStation Store US"
    if deal.source == "epic":
        return "Epic Games Store US"
    return "Steam"


def _label(deal: Deal) -> str:
    if deal.kind == "psplus":
        return "PlayStation Plus"
    if deal.kind == "free_to_keep" and deal.source == "steam":
        return "Steam free"
    if deal.kind == "free_to_keep" and deal.source == "epic":
        return "Epic free"
    if deal.kind == "free_to_keep":
        return "PlayStation free"
    if deal.source == "ps_store":
        return "PlayStation Store"
    if deal.source == "epic":
        return "Epic Games Store"
    return "Steam"


def embed_for(deal: Deal) -> dict:
    """One embed: title, platform, price, duration when known, link, and image."""

    embed: dict = {
        "title": deal.title[:EMBED_TITLE_LIMIT],
        "url": deal.url,
        "description": deal.blurb[:EMBED_DESCRIPTION_LIMIT],
        "color": _color(deal),
        "fields": [
            {"name": "Platform", "value": deal.platform[:1024], "inline": True},
            {"name": "Price", "value": deal.price_line[:1024], "inline": True},
        ],
        "footer": {"text": _footer(deal)},
    }
    if deal.ends_text:
        embed["fields"].append(
            {"name": "Ends", "value": deal.ends_text[:1024], "inline": True}
        )
    if deal.review_label:
        reviews = deal.review_label
        if deal.review_count:
            reviews = f"{deal.review_label} ({deal.review_count:,})"
        embed["fields"].append({"name": "Reviews", "value": reviews[:1024], "inline": True})
    if deal.metacritic is not None:
        embed["fields"].append(
            {"name": "Metacritic", "value": str(deal.metacritic), "inline": True}
        )
    if deal.image_url and deal.image_url.startswith("https://"):
        embed["image"] = {"url": deal.image_url}
    return embed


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


def steam_metadata_line(deal: Deal, *, include_end: bool) -> str:
    parts: list[str] = []
    reviews = _steam_review_bit(deal)
    if reviews:
        parts.append(reviews)
    if deal.popularity is not None:
        parts.append(f"#{deal.popularity} Top Seller")
    if include_end and deal.ends_at is not None:
        parts.append(f"Ends {format_sale_end_eastern(deal.ends_at)}")
    return " · ".join(parts)


def playstation_metadata_line(deal: Deal) -> str:
    if deal.popularity is not None:
        return f"Deals Rank #{deal.popularity}"
    return deal.platform or "PlayStation 5"


def _shared_steam_end(deals: list[Deal]):
    """Return the common sale end when every Steam deal has the same timestamp."""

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

    shared_end = _shared_steam_end(deals)
    include_end = shared_end is None
    blocks = [
        _deal_block(
            paid_deal_headline(deal),
            steam_metadata_line(deal, include_end=include_end),
        )
        for deal in deals
    ]
    if shared_end is not None:
        when = format_sale_end_eastern(shared_end)
        if len(deals) == 1:
            footer = f"Steam · Ends {when}"
        else:
            footer = f"Steam · All {len(deals)} end {when}"
    else:
        footer = "Steam"
    return _paid_embed(
        title="Steam Top Deals",
        description="\n\n".join(blocks),
        color=STEAM_COLOR,
        footer=footer,
    )


def playstation_top_deals_embed(deals: list[Deal]) -> dict:
    """Color-coded PlayStation 5 paid-deal embed for the paid-deals roundup."""

    blocks = [
        _deal_block(paid_deal_headline(deal), playstation_metadata_line(deal))
        for deal in deals
    ]
    return _paid_embed(
        title="PlayStation 5 Top Deals",
        description="\n\n".join(blocks),
        color=PLAYSTATION_COLOR,
        footer="PlayStation Store (US · PS5)",
    )


def _paid_embed(*, title: str, description: str, color: int, footer: str) -> dict:
    return {
        "title": title[:EMBED_TITLE_LIMIT],
        "description": description[:EMBED_DESCRIPTION_LIMIT],
        "color": color,
        "footer": {"text": footer[:EMBED_FOOTER_LIMIT]},
    }


def paid_roundup_embeds(deals: list[Deal]) -> list[dict]:
    """Up to two store embeds. A store with no paid deals is omitted."""

    steam = [deal for deal in deals if deal.kind == "deal" and deal.source == "steam"]
    playstation = [
        deal for deal in deals if deal.kind == "deal" and deal.source == "ps_store"
    ]
    embeds: list[dict] = []
    if steam:
        embeds.append(steam_top_deals_embed(steam))
    if playstation:
        embeds.append(playstation_top_deals_embed(playstation))
    return _fit_embeds(embeds)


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


def _fit_embeds(embeds: list[dict]) -> list[dict]:
    """Keep a paid roundup inside Discord's per-embed and per-message limits."""

    fitted = []
    for embed in embeds:
        copy = dict(embed)
        copy["title"] = str(copy.get("title") or "")[:EMBED_TITLE_LIMIT]
        copy["description"] = str(copy.get("description") or "")[:EMBED_DESCRIPTION_LIMIT]
        footer = dict(copy.get("footer") or {})
        footer["text"] = str(footer.get("text") or "")[:EMBED_FOOTER_LIMIT]
        copy["footer"] = footer
        fitted.append(copy)
    overflow = sum(_embed_char_count(embed) for embed in fitted) - MESSAGE_EMBED_CHAR_LIMIT
    if overflow <= 0:
        return fitted
    for embed in reversed(fitted):
        description = embed.get("description") or ""
        if not description:
            continue
        trim = min(len(description), overflow)
        embed["description"] = description[: len(description) - trim]
        overflow -= trim
        if overflow <= 0:
            break
    return fitted


def _roundup_sections(deals: list[Deal]) -> list[str]:
    sections: list[str] = []
    for embed in paid_roundup_embeds(deals):
        sections.append(f"[{embed['title']}]")
        sections.append(embed.get("description") or "")
        footer = (embed.get("footer") or {}).get("text")
        if footer:
            sections.append(footer)
    return sections


def render_roundup(deals: list[Deal]) -> str:
    return "\n".join(_roundup_sections(deals))


def render_steam_digest(deals: list[Deal]) -> str:
    return render_roundup(deals)


def _is_paid_deal(deal: Deal) -> bool:
    return deal.kind == "deal"


def message_payloads(deals: list[Deal], batch_size: int) -> list[dict]:
    """Free games stay one cover-art embed each. Paid deals share one message."""

    others = [deal for deal in deals if not _is_paid_deal(deal)]
    paid = [deal for deal in deals if _is_paid_deal(deal)]
    size = max(1, min(10, batch_size))
    embeds = [embed_for(deal) for deal in others]
    payloads = []
    for start in range(0, len(embeds), size):
        payloads.append(
            {
                "embeds": embeds[start : start + size],
                "allowed_mentions": dict(ALLOWED_MENTIONS),
            }
        )
    paid_embeds = paid_roundup_embeds(paid)
    if paid_embeds:
        payloads.append(
            {
                "embeds": paid_embeds,
                "allowed_mentions": dict(ALLOWED_MENTIONS),
            }
        )
    return payloads


def render_deal(deal: Deal, index: int) -> str:
    lines = [
        f"{index}. [{_label(deal)}] {deal.title}",
        f"   platform: {deal.platform}",
        f"   price: {deal.price_line}",
    ]
    if deal.ends_text:
        lines.append(f"   ends: {deal.ends_text}")
    if deal.review_label:
        reviews = deal.review_label
        if deal.review_count:
            reviews = f"{deal.review_label} ({deal.review_count:,})"
        lines.append(f"   reviews: {reviews}")
    if deal.kind == "psplus" and deal.blurb:
        for blurb_line in deal.blurb.splitlines():
            lines.append(f"   {blurb_line}")
    lines.append(f"   link: {deal.url}")
    if deal.image_url:
        lines.append(f"   image: {deal.image_url}")
    return "\n".join(lines)
