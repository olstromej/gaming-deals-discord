"""Discord embeds and the text used by --dry-run."""

from deals_bot.models import Deal

ALLOWED_MENTIONS = {"parse": []}


def _color(deal: Deal) -> int:
    if deal.kind == "psplus":
        return 0x00439C
    if deal.kind == "free_to_keep":
        return 0x2D8A39
    if deal.source == "ps_store":
        return 0x0070D1
    return 0x66C0F4


def _footer(deal: Deal) -> str:
    if deal.source == "psplus":
        return "PlayStation Plus Essential"
    if deal.source == "ps_store":
        return "PlayStation Store US"
    return "Steam"


def _label(deal: Deal) -> str:
    if deal.kind == "psplus":
        return "PlayStation Plus"
    if deal.kind == "free_to_keep" and deal.source == "steam":
        return "Steam free"
    if deal.kind == "free_to_keep":
        return "PlayStation free"
    if deal.source == "ps_store":
        return "PlayStation Store"
    return "Steam"


def embed_for(deal: Deal) -> dict:
    """One embed: title, platform, price, duration when known, link, and image."""

    embed: dict = {
        "title": deal.title[:256],
        "url": deal.url,
        "description": deal.blurb[:4096],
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


def _is_steam_deal(deal: Deal) -> bool:
    return deal.kind == "deal" and deal.source == "steam"


def steam_digest_lines(deals: list[Deal]) -> list[str]:
    """One compact line per Steam deal, ranked already."""

    lines = []
    for index, deal in enumerate(deals, start=1):
        parts = [f"{index}. {deal.title}", deal.price_line]
        if deal.review_label:
            quality = deal.review_label
            if deal.percent_positive is not None:
                quality += f" {deal.percent_positive}%"
            if deal.review_count:
                quality += f", {deal.review_count:,} reviews"
            parts.append(quality)
        if deal.ends_text:
            parts.append(f"ends {deal.ends_text}")
        lines.append(" — ".join(parts))
        lines.append(f"   {deal.url}")
    return lines


def steam_digest_embed(deals: list[Deal]) -> dict:
    """One embed for the whole Steam deals list."""

    return {
        "title": f"Steam deals ({len(deals)})"[:256],
        "url": "https://store.steampowered.com/search/?specials=1",
        "description": "\n".join(steam_digest_lines(deals))[:4096],
        "color": 0x66C0F4,
        "footer": {"text": "Steam · US"},
    }


def render_steam_digest(deals: list[Deal]) -> str:
    return "[Steam deals]\n" + "\n".join(steam_digest_lines(deals))


def message_payloads(deals: list[Deal], batch_size: int) -> list[dict]:
    """Free games stay one embed each. Steam deals share one embed."""

    others = [deal for deal in deals if not _is_steam_deal(deal)]
    steam = [deal for deal in deals if _is_steam_deal(deal)]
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
    if steam:
        payloads.append(
            {
                "embeds": [steam_digest_embed(steam)],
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
