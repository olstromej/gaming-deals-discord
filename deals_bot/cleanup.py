"""Edit tracked Discord boards when posted deals end. Empty boards stay."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from deals_bot.config import Config
from deals_bot.boards import BOARD_BANNERS, classify_record, resolve_boards
from deals_bot.discord import edit_message, is_missing_message, post_payload
from deals_bot.errors import DealsError
from deals_bot.expiry import deal_has_ended, lookup_offer_end
from deals_bot.format import rebuild_tracked_payload
from deals_bot.http_client import HttpClient
from deals_bot.state import State
from deals_bot.tracking import PAID_LAYOUT, deal_from_snapshot, snapshot_deal, track_message


def plan_cleanup(
    state: State,
    *,
    now: datetime,
    client: HttpClient | None,
    config: Config,
) -> list[dict]:
    """Return the cleanup actions for tracked messages. Does not call Discord."""

    actions = []
    chosen, extras = resolve_boards(state)
    tracked_ids = [chosen[kind] for kind in chosen]
    for extra_id in extras:
        actions.append(
            {
                "id": extra_id,
                "action": "keep",
                "ended": [],
                "remaining": [],
                "record": state.messages.get(extra_id) or {},
                "extra": True,
            }
        )
    for message_id in tracked_ids:
        record = state.messages[message_id]
        snapshots = list(record.get("deals") or [])
        remaining = []
        ended = []
        for snapshot in snapshots:
            deal = deal_from_snapshot(snapshot)
            if deal_has_ended(deal, now=now, client=client, config=config):
                ended.append(deal)
            else:
                remaining.append(deal)
        remaining = _with_playstation_ends(remaining, client=client, config=config)
        if not ended:
            if _needs_paid_refresh(record, remaining):
                payload = rebuild_tracked_payload(
                    remaining,
                    banner_url=record.get("banner_url"),
                    batch_size=config.discord_batch_size,
                )
                actions.append(
                    {
                        "id": message_id,
                        "action": "refresh",
                        "ended": [],
                        "remaining": remaining,
                        "payload": payload,
                        "record": record,
                    }
                )
                continue
            actions.append(
                {
                    "id": message_id,
                    "action": "keep",
                    "ended": [],
                    "remaining": remaining,
                    "record": record,
                }
            )
            continue
        payload = rebuild_tracked_payload(
            remaining,
            banner_url=record.get("banner_url")
            or BOARD_BANNERS[classify_record(record)],
            batch_size=config.discord_batch_size,
        )
        actions.append(
            {
                "id": message_id,
                "action": "edit",
                "ended": ended,
                "remaining": remaining,
                "payload": payload,
                "record": record,
            }
        )
    return actions


def describe_cleanup(actions: list[dict]) -> str:
    if not actions:
        return "Cleanup: no tracked messages."
    lines = ["Cleanup:"]
    changed = False
    for action in actions:
        message_id = action["id"]
        kind = action["action"]
        if kind == "keep":
            if action.get("extra"):
                lines.append(
                    f"  Message {message_id}: extra tracked copy, left in place."
                )
            else:
                lines.append(f"  Message {message_id}: unchanged.")
            continue
        changed = True
        titles = ", ".join(deal.title for deal in action["ended"]) or "ended deals"
        if kind == "refresh":
            lines.append(
                f"  Message {message_id}: would edit, adding sale end dates."
            )
        elif not action["remaining"]:
            lines.append(
                f"  Message {message_id}: would edit, nothing on offer ({titles})."
            )
        else:
            lines.append(
                f"  Message {message_id}: would edit, removing {titles}."
            )
    if not changed:
        lines.append("  Nothing to edit or delete.")
    return "\n".join(lines)


def run_cleanup(
    state: State,
    *,
    now: datetime | None = None,
    client: HttpClient,
    config: Config,
    env: dict[str, str],
    dry_run: bool = False,
) -> bool:
    """Apply cleanup. Returns True when tracked state changed.

    A failure on one message is logged and does not stop the others. Seen keys
    are left in place so a removed deal is not posted again.
    """

    now = now or datetime.now(timezone.utc)
    if not state.messages:
        if dry_run:
            print("Cleanup: no tracked messages.")
        return False
    if not dry_run and not _can_manage_messages(env):
        print(
            "Cleanup skipped: set DISCORD_WEBHOOK_URL, or DISCORD_BOT_TOKEN and "
            "DISCORD_CHANNEL_ID, to edit or delete tracked messages.",
            file=sys.stderr,
        )
        return False

    actions = plan_cleanup(state, now=now, client=client, config=config)
    if dry_run:
        print(describe_cleanup(actions))
        return False

    changed = False
    for action in actions:
        message_id = action["id"]
        kind = action["action"]
        if kind == "keep":
            continue
        try:
            edit_message(client, message_id, action["payload"], env=env)
            record = dict(action["record"])
            record["deals"] = [snapshot_deal(deal) for deal in action["remaining"]]
            if _is_paid_record(record) or kind == "refresh" or not action["remaining"]:
                if classify_record(record) == "paid" or kind == "refresh":
                    record["paid_layout"] = PAID_LAYOUT
            state.messages[message_id] = record
            changed = True
            if kind == "refresh":
                print(f"Edited message {message_id}; added sale end dates.")
            elif not action["remaining"]:
                print(
                    f"Edited message {message_id}; nothing is on offer right now."
                )
            else:
                removed = ", ".join(deal.title for deal in action["ended"])
                print(f"Edited message {message_id}; removed {removed}.")
        except DealsError as exc:
            if is_missing_message(exc):
                replacement = _recreate_missing_board(
                    state,
                    message_id,
                    action,
                    client=client,
                    env=env,
                )
                if replacement:
                    changed = True
                    continue
                print(
                    f"Message {message_id} is gone and could not be replaced.",
                    file=sys.stderr,
                )
                continue
            print(f"Cleanup failed for message {message_id}: {exc}", file=sys.stderr)
        except Exception as exc:
            print(f"Cleanup failed for message {message_id}: {exc}", file=sys.stderr)
        if config.discord_pause_seconds:
            try:
                client.pause(config.discord_pause_seconds)
            except Exception:
                pass
    return changed


def _is_paid_record(record: dict) -> bool:
    deals = record.get("deals") or []
    return bool(deals) and all(
        isinstance(deal, dict) and deal.get("kind") == "deal" for deal in deals
    )


def _needs_paid_refresh(record: dict, remaining: list) -> bool:
    if not remaining or not all(deal.kind == "deal" for deal in remaining):
        return False
    return record.get("paid_layout") != PAID_LAYOUT


def _with_playstation_ends(deals: list, *, client: HttpClient | None, config: Config) -> list:
    """Fill missing PlayStation paid-deal end times from the product page."""

    from dataclasses import replace

    updated = []
    for deal in deals:
        if deal.kind != "deal" or deal.source != "ps_store" or deal.ends_at is not None:
            updated.append(deal)
            continue
        ends_at = lookup_offer_end(deal, client, config)
        if ends_at is None:
            updated.append(deal)
            continue
        updated.append(replace(deal, ends_at=ends_at))
    return updated


def _recreate_missing_board(
    state: State,
    message_id: str,
    action: dict,
    *,
    client: HttpClient,
    env: dict[str, str],
) -> bool:
    """Post a replacement only after Discord says the tracked message is gone."""

    record = dict(action.get("record") or {})
    kind = classify_record(record)
    payload = action.get("payload") or rebuild_tracked_payload(
        action.get("remaining") or [],
        banner_url=record.get("banner_url") or BOARD_BANNERS[kind],
    )
    try:
        new_id = post_payload(client, payload, env=env)
    except DealsError as exc:
        print(f"Could not replace missing message {message_id}: {exc}", file=sys.stderr)
        return False
    if not new_id:
        print(
            f"Discord accepted a replacement for {message_id} but returned no id.",
            file=sys.stderr,
        )
        return False
    state.messages.pop(message_id, None)
    remaining = action.get("remaining") or []
    state.messages[new_id] = track_message(
        new_id,
        remaining,
        banner_url=record.get("banner_url") or BOARD_BANNERS[kind],
        posted_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        paid_layout=PAID_LAYOUT if kind == "paid" else None,
    )
    state.boards[kind] = new_id
    print(f"Message {message_id} is gone, so board {new_id} was posted in its place.")
    return True


def _can_manage_messages(env: dict[str, str]) -> bool:
    webhook = env.get("DISCORD_WEBHOOK_URL", "").strip()
    token = env.get("DISCORD_BOT_TOKEN", "").strip()
    channel = env.get("DISCORD_CHANNEL_ID", "").strip()
    return bool(webhook or (token and channel))
