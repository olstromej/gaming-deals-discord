"""Send, read, edit, and delete embeds through a webhook or a bot token."""

import json
import os
import re
import urllib.parse

from deals_bot.errors import DealsError, HttpError, PartialDelivery
from deals_bot.format import alert_batches
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.tracking import banner_url_from_payload, track_message


MESSAGE_ID = re.compile(r"^\d{17,20}$")


def valid_message_id(value: str) -> bool:
    return bool(MESSAGE_ID.fullmatch((value or "").strip()))


def parse_message_ids(raw: str) -> list[str]:
    """Split and validate Discord message ids. Raises on anything else."""

    text = (raw or "").strip()
    if not text:
        raise DealsError("Adopt needs at least one Discord message id")
    parts = [part for part in re.split(r"[\s,]+", text) if part]
    ids: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not valid_message_id(part):
            raise DealsError(f"Message id is not a Discord snowflake: {part}")
        if part not in seen:
            ids.append(part)
            seen.add(part)
    return ids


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


def _using_webhook(env: dict[str, str]) -> bool:
    return bool(env.get("DISCORD_WEBHOOK_URL", "").strip())


def _webhook_base(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def _with_query(url: str, **params: str) -> str:
    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query.update(params)
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), "")
    )


def _message_url(env: dict[str, str], message_id: str) -> tuple[str, dict[str, str]]:
    if not valid_message_id(message_id):
        raise DealsError(f"Message id is not a Discord snowflake: {message_id}")
    url, headers = _destination(env)
    if _using_webhook(env):
        return f"{_webhook_base(url)}/messages/{message_id}", headers
    return f"{url.rstrip('/')}/{message_id}", headers


def _response_json(response: object) -> dict | None:
    if response is None:
        return None
    if isinstance(response, dict):
        return response
    body = getattr(response, "body", None)
    if not body:
        return None
    try:
        payload = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        return None
    return payload if isinstance(payload, dict) else None


def _message_id_from(response: object) -> str | None:
    payload = _response_json(response)
    if not payload:
        return None
    message_id = str(payload.get("id") or "").strip()
    return message_id if valid_message_id(message_id) else None


def post_payload(
    client: HttpClient,
    payload: dict,
    *,
    env: dict[str, str] | None = None,
) -> str | None:
    """Send one already-built Discord message. Returns the message id when Discord sends one."""

    env = env if env is not None else os.environ
    url, headers = _destination(env)
    if _using_webhook(env):
        url = _with_query(url, wait="true")
    response = client.post_json(url, payload, headers=headers)
    return _message_id_from(response)


def get_message(
    client: HttpClient,
    message_id: str,
    *,
    env: dict[str, str] | None = None,
) -> dict:
    env = env if env is not None else os.environ
    url, headers = _message_url(env, message_id)
    if hasattr(client, "get_json"):
        payload = client.get_json(url, headers=headers or None)
    else:
        raise DealsError("This HTTP client cannot read Discord messages")
    if not isinstance(payload, dict):
        raise DealsError(f"Discord message {message_id} was not a JSON object")
    return payload


def edit_message(
    client: HttpClient,
    message_id: str,
    payload: dict,
    *,
    env: dict[str, str] | None = None,
) -> None:
    env = env if env is not None else os.environ
    url, headers = _message_url(env, message_id)
    if not hasattr(client, "patch_json"):
        raise DealsError("This HTTP client cannot edit Discord messages")
    client.patch_json(url, payload, headers=headers)


def delete_message(
    client: HttpClient,
    message_id: str,
    *,
    env: dict[str, str] | None = None,
) -> None:
    env = env if env is not None else os.environ
    url, headers = _message_url(env, message_id)
    if not hasattr(client, "delete"):
        raise DealsError("This HTTP client cannot delete Discord messages")
    client.delete(url, headers=headers)


def is_missing_message(exc: BaseException) -> bool:
    text = str(exc)
    return "HTTP 404" in text


def deliver(
    client: HttpClient,
    deals: list[Deal],
    *,
    batch_size: int,
    pause_seconds: float,
    env: dict[str, str] | None = None,
    posted_at: str | None = None,
) -> tuple[int, list[dict]]:
    """Post deals in batches. Returns accepted deal count and tracked messages.

    A failure after at least one accepted batch raises PartialDelivery so the
    caller can remember those deals and avoid sending them again.
    """

    batches = alert_batches(deals, batch_size)
    if not batches:
        return 0, []
    env = env if env is not None else os.environ
    url, headers = _destination(env)
    if _using_webhook(env):
        url = _with_query(url, wait="true")
    sent_deals = []
    sent_messages: list[dict] = []
    stamp = posted_at or ""
    try:
        for index, (payload, chunk) in enumerate(batches):
            response = client.post_json(url, payload, headers=headers)
            sent_deals.extend(chunk)
            message_id = _message_id_from(response)
            if message_id:
                sent_messages.append(
                    track_message(
                        message_id,
                        chunk,
                        banner_url=banner_url_from_payload(payload),
                        posted_at=stamp,
                    )
                )
            if index != len(batches) - 1:
                client.pause(pause_seconds)
    except (HttpError, DealsError) as exc:
        if sent_deals:
            raise PartialDelivery(
                len(sent_deals), str(exc), sent_deals, sent_messages
            ) from exc
        raise
    return len(sent_deals), sent_messages
