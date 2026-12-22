"""When the paid-deals roundup and the scheduled full scan are allowed to go out."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")

# Full store scans stay about 6 hours apart. The slack lets an hourly attempt
# that starts a little early still count, so late GitHub starts do not push
# the cadence out to 7 hours or more.
FULL_CHECK_INTERVAL_HOURS = 6
FULL_CHECK_SLACK_HOURS = 1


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


def full_check_due(
    last_full_check: datetime | None,
    now: datetime,
    interval_hours: float = FULL_CHECK_INTERVAL_HOURS,
    slack_hours: float = FULL_CHECK_SLACK_HOURS,
) -> tuple[bool, datetime | None]:
    """Return whether a scheduled full scan should run, and when it is next due.

    A missing timestamp means the scan is due. ``next_at`` is None in that case.
    Failed checks must not update ``last_full_check``, so the next attempt retries.
    """

    if last_full_check is None:
        return True, None
    if last_full_check.tzinfo is None:
        last_full_check = last_full_check.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    wait = max(0.0, float(interval_hours) - float(slack_hours))
    due_at = last_full_check + timedelta(hours=wait)
    next_at = last_full_check + timedelta(hours=interval_hours)
    return now >= due_at, next_at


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
