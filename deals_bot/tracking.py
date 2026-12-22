"""Snapshots of posted deals so later runs can edit or delete the message."""

from __future__ import annotations

from datetime import datetime, timezone

from deals_bot.models import Deal


SNAPSHOT_FIELDS = (
    "key",
    "external_id",
    "title",
    "platform",
    "source",
    "kind",
    "price",
    "original_price",
    "discount_percent",
    "ends_at",
    "ends_label",
    "url",
    "blurb",
    "original_price_cents",
    "review_count",
    "review_label",
    "percent_positive",
    "popularity",
)


def _format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def snapshot_deal(deal: Deal) -> dict:
    """Store the fields needed to redraw the posted embed later."""

    payload = {
        "key": deal.key,
        "external_id": deal.external_id,
        "title": deal.title,
        "platform": deal.platform,
        "source": deal.source,
        "kind": deal.kind,
        "price": deal.price,
        "original_price": deal.original_price,
        "discount_percent": deal.discount_percent,
        "ends_at": _format_time(deal.ends_at),
        "ends_label": deal.ends_label,
        "url": deal.url,
        "blurb": deal.blurb,
        "original_price_cents": deal.original_price_cents,
        "review_count": deal.review_count,
        "review_label": deal.review_label,
        "percent_positive": deal.percent_positive,
        "popularity": deal.popularity,
    }
    return payload


def deal_from_snapshot(data: dict) -> Deal:
    """Rebuild a Deal from a stored snapshot. Extra keys are ignored."""

    return Deal(
        key=str(data.get("key") or ""),
        external_id=str(data.get("external_id") or ""),
        title=str(data.get("title") or ""),
        platform=str(data.get("platform") or ""),
        source=str(data.get("source") or ""),
        kind=str(data.get("kind") or "deal"),
        price=str(data.get("price") or ""),
        original_price=(str(data["original_price"]) if data.get("original_price") else None),
        discount_percent=_as_int(data.get("discount_percent")),
        ends_at=parse_time(data.get("ends_at")),
        ends_label=(str(data["ends_label"]) if data.get("ends_label") else None),
        url=str(data.get("url") or ""),
        image_url=None,
        blurb=str(data.get("blurb") or ""),
        original_price_cents=_as_int(data.get("original_price_cents")),
        review_count=_as_int(data.get("review_count")),
        review_label=(str(data["review_label"]) if data.get("review_label") else None),
        percent_positive=_as_int(data.get("percent_positive")),
        popularity=_as_int(data.get("popularity")),
    )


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


def banner_url_from_payload(payload: dict) -> str | None:
    embeds = payload.get("embeds") or []
    if not embeds or not isinstance(embeds[0], dict):
        return None
    first = embeds[0]
    if first.get("title") or first.get("description"):
        return None
    image = first.get("image") if isinstance(first.get("image"), dict) else {}
    url = image.get("url") if isinstance(image, dict) else None
    return str(url) if url else None


PAID_LAYOUT = 2


def track_message(
    message_id: str,
    deals: list[Deal],
    *,
    banner_url: str | None,
    posted_at: str,
    paid_layout: int | None = None,
) -> dict:
    record = {
        "id": str(message_id),
        "posted_at": posted_at,
        "banner_url": banner_url,
        "deals": [snapshot_deal(deal) for deal in deals],
    }
    if paid_layout is not None:
        record["paid_layout"] = paid_layout
    return record
