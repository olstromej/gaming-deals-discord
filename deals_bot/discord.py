"""Send embeds through a webhook or a bot token."""

import os

from deals_bot.errors import DealsError, HttpError, PartialDelivery
from deals_bot.format import alert_batches
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal


def _destination(env: dict[str, str]) -> tuple[str, dict[str, str]]:
    webhook = env.get("DISCORD_WEBHOOK_URL", "").strip()
    token = env.get("DISCORD_BOT_TOKEN", "").strip()
    channel = env.get("DISCORD_CHANNEL_ID", "").strip()
    if webhook:
        if not webhook.startswith("https://"):
            raise DealsError("DISCORD_WEBHOOK_URL must be an https URL")
        return webhook, {}
    if token and channel:
        if not channel.isdigit():
            raise DealsError("DISCORD_CHANNEL_ID must be a numeric channel id")
        if not token.isascii() or any(char.isspace() for char in token):
            raise DealsError("DISCORD_BOT_TOKEN does not look like a bot token")
        url = f"https://discord.com/api/v10/channels/{channel}/messages"
        return url, {"Authorization": f"Bot {token}"}
    if token or channel:
        raise DealsError(
            "Set both DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID, or set DISCORD_WEBHOOK_URL"
        )
    raise DealsError(
        "Set DISCORD_WEBHOOK_URL, or DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID"
    )


def post_payload(
    client: HttpClient,
    payload: dict,
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Send one already-built Discord message."""

    url, headers = _destination(env if env is not None else os.environ)
    client.post_json(url, payload, headers=headers)


def deliver(
    client: HttpClient,
    deals: list[Deal],
    *,
    batch_size: int,
    pause_seconds: float,
    env: dict[str, str] | None = None,
) -> int:
    """Post deals in batches. Returns how many deals Discord accepted.

    A failure after at least one accepted batch raises PartialDelivery so the
    caller can remember those deals and avoid sending them again.
    """

    batches = alert_batches(deals, batch_size)
    if not batches:
        return 0
    url, headers = _destination(env if env is not None else os.environ)
    sent_deals = []
    try:
        for index, (payload, chunk) in enumerate(batches):
            client.post_json(url, payload, headers=headers)
            sent_deals.extend(chunk)
            if index != len(batches) - 1:
                client.pause(pause_seconds)
    except (HttpError, DealsError) as exc:
        if sent_deals:
            raise PartialDelivery(len(sent_deals), str(exc), sent_deals) from exc
        raise
    return len(sent_deals)
