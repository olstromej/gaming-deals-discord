"""When the paid-deals roundup is allowed to go out."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")


def deals_due(
    last_deals_post: datetime | None,
    now: datetime,
    interval_hours: float,
) -> tuple[bool, datetime | None]:
    """Return whether a roundup may post, and the next eligible time if it may not.

    ``next_at`` is None when the roundup has never been posted.
    """

    if last_deals_post is None:
        return True, None
    if last_deals_post.tzinfo is None:
        last_deals_post = last_deals_post.replace(tzinfo=timezone.utc)
    next_at = last_deals_post + timedelta(hours=interval_hours)
    return now >= next_at, next_at


def format_eastern(moment: datetime) -> str:
    local = moment.astimezone(EASTERN)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local.strftime('%B')} {local.day}, {local.year} {hour}:{local.strftime('%M %p')} ET"


def format_sale_end_eastern(moment: datetime) -> str:
    """Steam sale end times in Eastern Time, e.g. Jan 4, 2027 at 1:00 PM ET."""

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(ZoneInfo("America/New_York"))
    hour = local.strftime("%I").lstrip("0") or "12"
    return (
        f"{local.strftime('%b')} {local.day}, {local.year} "
        f"at {hour}:{local.strftime('%M %p')} ET"
    )
