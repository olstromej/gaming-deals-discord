"""Keep Free Loot, Top Deals, and Steam Playtests messages, edited in place."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from deals_bot.collect import (
    EPIC_DEALS,
    EPIC_FREE,
    PS_STORE,
    PSPLUS,
    STEAM_DEALS,
    STEAM_FREE,
    STEAM_PLAYTESTS,
    XBOX_DEALS,
)
from deals_bot.config import Config
from deals_bot.discord import edit_message, is_missing_message, post_payload
from deals_bot.errors import DealsError
from deals_bot.expiry import deal_has_ended
from deals_bot.format import (
    BANNER_FREE_URL,
    BANNER_PAID_URL,
    BANNER_PLAYTESTS_URL,
    fit_board,
    payloads_equal,
    rebuild_tracked_payload,
)
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.state import State
from deals_bot.tracking import PAID_LAYOUT, deal_from_snapshot, snapshot_deal, track_message

BOARD_FREE = "free"
BOARD_PAID = "paid"
BOARD_PLAYTESTS = "playtests"
BOARD_ORDER = (BOARD_FREE, BOARD_PAID, BOARD_PLAYTESTS)
PREFERRED_IDS = {
    BOARD_FREE: "1584765726319972493",
    BOARD_PAID: "1584765736151416935",
}
BOARD_BANNERS = {
    BOARD_FREE: BANNER_FREE_URL,
    BOARD_PAID: BANNER_PAID_URL,
    BOARD_PLAYTESTS: BANNER_PLAYTESTS_URL,
}
BOARD_LABELS = {
    BOARD_FREE: "Free Loot",
    BOARD_PAID: "Top Deals",
    BOARD_PLAYTESTS: "Steam Playtests",
}


def classify_record(record: dict) -> str:
    banner = str(record.get("banner_url") or "")
    if "banner-playtests" in banner:
        return BOARD_PLAYTESTS
    if "banner-paid" in banner:
        return BOARD_PAID
    if "banner-free" in banner:
        return BOARD_FREE
    deals = [deal for deal in (record.get("deals") or []) if isinstance(deal, dict)]
    if deals and all(deal.get("kind") == "playtest" for deal in deals):
        return BOARD_PLAYTESTS
    if deals and all(deal.get("kind") == "deal" for deal in deals):
        return BOARD_PAID
    return BOARD_FREE


def resolve_boards(state: State) -> tuple[dict[str, str], list[str]]:
    """Pick one message per board. Extra ids are reported, not deleted."""

    grouped: dict[str, list[str]] = {kind: [] for kind in BOARD_ORDER}
    for message_id, record in state.messages.items():
        grouped[classify_record(record)].append(str(record.get("id") or message_id))

    chosen: dict[str, str] = {}
    extras: list[str] = []
    for kind in BOARD_ORDER:
        ids = grouped[kind]
        preferred = state.boards.get(kind) or PREFERRED_IDS.get(kind)
        if preferred and preferred in ids:
            chosen[kind] = preferred
        elif ids:
            chosen[kind] = sorted(ids)[0]
        extras.extend(message_id for message_id in ids if message_id != chosen.get(kind))
        if kind in chosen:
            state.boards[kind] = chosen[kind]
        elif kind in state.boards and state.boards[kind] not in state.messages:
            state.boards.pop(kind, None)
    if extras:
        print(
            "Extra tracked messages were left in place: " + ", ".join(sorted(extras)),
            file=sys.stderr,
        )
    return chosen, extras


def deals_for_board(state: State, message_id: str | None) -> list[Deal]:
    if not message_id or message_id not in state.messages:
        return []
    snapshots = state.messages[message_id].get("deals") or []
    return [deal_from_snapshot(snapshot) for snapshot in snapshots if isinstance(snapshot, dict)]


def source_matches(deal: Deal, source: str) -> bool:
    if source == STEAM_FREE:
        return deal.kind == "free_to_keep" and deal.source == "steam"
    if source == STEAM_DEALS:
        return deal.kind == "deal" and deal.source == "steam"
    if source == STEAM_PLAYTESTS:
        return deal.kind == "playtest"
    if source == PSPLUS:
        return deal.kind == "psplus"
    if source == PS_STORE:
        return deal.source == "ps_store"
    if source == EPIC_FREE:
        return deal.kind == "free_to_keep" and deal.source == "epic"
    if source == EPIC_DEALS:
        return deal.kind == "deal" and deal.source == "epic"
    if source == XBOX_DEALS:
        return deal.kind == "deal" and deal.source == "xbox"
    return False


def still_valid(deal: Deal, *, now: datetime, client: HttpClient | None, config: Config) -> bool:
    return not deal_has_ended(deal, now=now, client=client, config=config)


def merge_failed_sources(
    chosen: list[Deal],
    failed: set[str],
    *,
    free_board: list[Deal],
    paid_board: list[Deal],
    now: datetime,
    client: HttpClient | None,
    config: Config,
    playtests_board: list[Deal] | None = None,
) -> list[Deal]:
    """Keep still-valid board deals for any lookup that failed."""

    if not failed:
        return list(chosen)
    kept: list[Deal] = []
    playtests_board = playtests_board or []
    for source in failed:
        if source == STEAM_PLAYTESTS:
            pool = playtests_board
        elif source in {STEAM_DEALS, EPIC_DEALS, XBOX_DEALS}:
            pool = paid_board
        else:
            pool = free_board
        if source == PS_STORE:
            pool = free_board + paid_board
        for deal in pool:
            if source_matches(deal, source) and still_valid(
                deal, now=now, client=client, config=config
            ):
                kept.append(deal)
    merged = [deal for deal in chosen if not any(source_matches(deal, source) for source in failed)]
    seen = {deal.key for deal in merged}
    for deal in kept:
        if deal.key in seen:
            continue
        seen.add(deal.key)
        merged.append(deal)
    return merged


def current_payload(state: State, message_id: str) -> dict | None:
    record = state.messages.get(message_id)
    if not record:
        return None
    deals = deals_for_board(state, message_id)
    return rebuild_tracked_payload(
        deals,
        banner_url=record.get("banner_url") or BOARD_BANNERS[classify_record(record)],
    )


def remember_board(
    state: State,
    kind: str,
    message_id: str,
    deals: list[Deal],
    *,
    posted_at: str,
    banner_url: str,
) -> None:
    previous = state.boards.get(kind)
    if previous and previous != message_id:
        state.messages.pop(previous, None)
    state.messages[message_id] = track_message(
        message_id,
        deals,
        banner_url=banner_url,
        posted_at=posted_at,
        paid_layout=PAID_LAYOUT if kind == BOARD_PAID else None,
    )
    state.boards[kind] = message_id


def sync_board(
    state: State,
    kind: str,
    deals: list[Deal],
    *,
    client: HttpClient,
    env: dict[str, str],
    posted_at: str,
    dry_run: bool = False,
) -> str:
    """Edit the tracked board, or post one only when none exists or it 404s.

    Returns "unchanged", "edited", "posted", "skipped", or "failed".
    """

    banner = BOARD_BANNERS[kind]
    payload, kept = fit_board(
        deals,
        paid=kind == BOARD_PAID,
        banner_url=banner,
        board=kind,
    )
    chosen, _extras = resolve_boards(state)
    message_id = chosen.get(kind)
    existing = current_payload(state, message_id) if message_id else None

    if message_id and payloads_equal(existing, payload):
        stored = deals_for_board(state, message_id)
        if [deal.key for deal in stored] == [deal.key for deal in kept]:
            return "unchanged"

    if dry_run:
        if message_id:
            return "edited"
        return "posted"

    try:
        if message_id:
            try:
                edit_message(client, message_id, payload, env=env)
                remember_board(
                    state,
                    kind,
                    message_id,
                    kept,
                    posted_at=state.messages.get(message_id, {}).get("posted_at") or posted_at,
                    banner_url=banner,
                )
                return "edited"
            except DealsError as exc:
                if not is_missing_message(exc):
                    raise
                print(
                    f"Board message {message_id} is gone, so a replacement will be posted.",
                    file=sys.stderr,
                )
                state.messages.pop(message_id, None)
                state.boards.pop(kind, None)
        new_id = post_payload(client, payload, env=env)
        if not new_id:
            raise DealsError("Discord accepted the board but did not return a message id")
        remember_board(state, kind, new_id, kept, posted_at=posted_at, banner_url=banner)
        return "posted"
    except DealsError as exc:
        print(f"Could not update the {kind} board: {exc}", file=sys.stderr)
        return "failed"
    except Exception as exc:
        print(f"Could not update the {kind} board: {exc}", file=sys.stderr)
        return "failed"


def describe_board_plan(kind: str, action: str, deals: list[Deal]) -> str:
    label = BOARD_LABELS.get(kind, kind)
    if action == "unchanged":
        return f"{label}: unchanged."
    if action == "posted":
        return f"{label}: would post a new message with {len(deals)} deal(s)."
    if action == "edited":
        return f"{label}: would edit the tracked message with {len(deals)} deal(s)."
    return f"{label}: {action}."
