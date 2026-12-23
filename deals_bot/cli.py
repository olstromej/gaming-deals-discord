"""Command line: fetch, compare with seen-state, post or print."""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.adopt import adopt_messages
from deals_bot.boards import (
    BOARD_FREE,
    BOARD_PAID,
    BOARD_PLAYTESTS,
    deals_for_board,
    describe_board_plan,
    merge_failed_sources,
    resolve_boards,
    sync_board,
)
from deals_bot.cleanup import run_cleanup
from deals_bot.collect import as_scan_result, collect_deals
from deals_bot.config import load_config, load_dotenv
from deals_bot.discord import parse_message_ids
from deals_bot.errors import DealsError
from deals_bot.expiry import psplus_window_end
from deals_bot.filtering import choose_alerts
from deals_bot.format import render_alerts, render_playtests, render_roundup
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.schedule import format_eastern, full_check_due
from deals_bot.sources.playstation import enrich_playstation_sale_ends
from deals_bot.sources.steam import enrich_steam_sale_ends
from deals_bot.state import load_state, save_state


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _counts(deals: list[Deal]) -> dict[str, int]:
    counts = {
        "steam_free": 0,
        "steam_deals": 0,
        "psplus": 0,
        "ps_free": 0,
        "ps_store": 0,
        "epic_free": 0,
        "epic_deals": 0,
        "xbox_deals": 0,
        "steam_playtests": 0,
    }
    for deal in deals:
        if deal.kind == "psplus":
            counts["psplus"] += 1
        elif deal.kind == "free_to_keep" and deal.source == "steam":
            counts["steam_free"] += 1
        elif deal.kind == "free_to_keep" and deal.source == "epic":
            counts["epic_free"] += 1
        elif deal.kind == "free_to_keep":
            counts["ps_free"] += 1
        elif deal.source == "ps_store":
            counts["ps_store"] += 1
        elif deal.source == "epic":
            counts["epic_deals"] += 1
        elif deal.source == "xbox":
            counts["xbox_deals"] += 1
        elif deal.kind == "playtest":
            counts["steam_playtests"] += 1
        elif deal.source == "steam":
            counts["steam_deals"] += 1
    return counts


def _summary(chosen: list[Deal], *, deals_enabled: bool) -> str:
    """Counts of what this run would put on the boards."""

    picked = _counts(chosen)
    lines = []
    if not deals_enabled:
        lines.append("Paid deal alerts are off (enable_deals is false).")
    lines.extend(
        [
            f"Steam free to keep: {picked['steam_free']}",
            f"PlayStation Plus months: {picked['psplus']}",
            f"PlayStation Store free to keep: {picked['ps_free']}",
            f"Epic Games Store free to keep: {picked['epic_free']}",
        ]
    )
    if deals_enabled:
        lines.append(f"Steam notable deals: {picked['steam_deals']}")
        lines.append(f"PlayStation Store notable deals: {picked['ps_store']}")
        lines.append(f"Epic Games Store notable deals: {picked['epic_deals']}")
        lines.append(f"Xbox Store notable deals: {picked['xbox_deals']}")
    lines.append(f"Steam playtests: {picked['steam_playtests']}")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Keep the Free Loot, Top Deals, and Steam Playtests Discord boards up to date."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be posted or edited. Does not send messages or update state.",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Mark every current deal as seen without posting.",
    )
    parser.add_argument(
        "--adopt",
        metavar="MESSAGE_IDS",
        help="Track existing Discord messages by id. Does not edit or repost them.",
    )
    parser.add_argument(
        "--min-discount",
        type=int,
        help="Minimum percent off for paid deals. Default is 75.",
    )
    parser.add_argument(
        "--max-deals",
        type=int,
        help="Most notable paid deals to keep per platform. 0 means no cap. Default is 5.",
    )
    parser.add_argument(
        "--min-price",
        type=float,
        help="Minimum original price in dollars for paid deals. Default is 19.99.",
    )
    parser.add_argument("--state", help="Path to the seen-state JSON file.")
    parser.add_argument("--config", help="Path to config.json.")
    parser.add_argument(
        "--scheduled",
        action="store_true",
        help="Scheduled attempt: clean up ended deals, and skip the full scan when a recent successful check is already recorded.",
    )
    return parser


def _known_offer_ended(deal: Deal, now: datetime) -> bool:
    """Drop a scanned deal only when its own end timestamp is already past."""

    if deal.kind == "psplus":
        ends = psplus_window_end(deal)
    elif deal.ends_at is not None:
        ends = deal.ends_at
    else:
        ends = None
    if ends is None:
        return False
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now >= ends.astimezone(timezone.utc)


def _board_deals(
    deals: list[Deal], *, enable_deals: bool
) -> tuple[list[Deal], list[Deal], list[Deal]]:
    playtests = [deal for deal in deals if deal.kind == "playtest"]
    free = [deal for deal in deals if deal.kind not in {"deal", "playtest"}]
    paid = [deal for deal in deals if deal.kind == "deal"] if enable_deals else []
    return free, paid, playtests


def run(
    argv: list[str],
    env: dict[str, str],
    client: HttpClient,
    fetch,
) -> int:
    args = _parser().parse_args(argv)
    if args.dry_run and args.seed:
        raise DealsError("Use either --dry-run or --seed, not both")
    if args.seed and args.adopt:
        raise DealsError("Use either --seed or --adopt, not both")
    if args.scheduled and (args.seed or args.adopt):
        raise DealsError("Use --scheduled only for a normal run, not --seed or --adopt")
    config = load_config(
        None if args.config is None else Path(args.config),
        env,
        min_discount=args.min_discount,
        max_deals=args.max_deals,
        min_price=args.min_price,
        state_path=args.state,
    )
    state_path = Path(config.state_path)
    state = load_state(state_path)

    if args.adopt:
        parse_message_ids(args.adopt)
        adopted = adopt_messages(
            state,
            args.adopt,
            client=client,
            env=env,
            dry_run=args.dry_run,
        )
        if not args.dry_run:
            resolve_boards(state)
            save_state(state_path, state)
        print(
            f"Adopted {adopted} message(s). Nothing was edited or posted."
        )
        return 0

    cleanup_changed = False
    if not args.seed:
        try:
            cleanup_changed = run_cleanup(
                state,
                client=client,
                config=config,
                env=env,
                dry_run=args.dry_run,
            )
        except DealsError as exc:
            print(f"Cleanup failed: {exc}", file=sys.stderr)
        except Exception as exc:
            print(f"Cleanup failed: {exc}", file=sys.stderr)
        if cleanup_changed and not args.dry_run:
            save_state(state_path, state)

    now = datetime.now(timezone.utc)
    if args.scheduled and state.seeded:
        due, next_at = full_check_due(state.last_full_check, now)
        if not due:
            when = format_eastern(next_at) if next_at is not None else "later"
            print(
                "Recent successful full check is still fresh. "
                f"Skipping the deal scan until about {when}."
            )
            return 0

    scan = as_scan_result(fetch(config, client))
    deals = choose_alerts(scan, config)
    if config.enable_deals:
        deals = enrich_steam_sale_ends(client, deals, config)
        deals = enrich_playstation_sale_ends(client, deals, config)
    chosen_boards, _extras = resolve_boards(state)
    merged = merge_failed_sources(
        list(deals),
        scan.failed,
        free_board=deals_for_board(state, chosen_boards.get(BOARD_FREE)),
        paid_board=deals_for_board(state, chosen_boards.get(BOARD_PAID)),
        playtests_board=deals_for_board(state, chosen_boards.get(BOARD_PLAYTESTS)),
        now=now,
        client=client,
        config=config,
    )
    print(_summary(merged, deals_enabled=config.enable_deals), file=sys.stderr)

    if args.seed:
        if not merged:
            print(
                "Warning: nothing currently qualifies. Seeding an empty list "
                "means the next qualifying deals will all look new.",
                file=sys.stderr,
            )
        added = state.mark(merged, _now())
        state.seeded = True
        save_state(state_path, state)
        print(
            f"Seeded {len(merged)} current alerts "
            f"({added} new, {len(merged) - added} already recorded). "
            "Nothing was posted."
        )
        return 0

    merged = [deal for deal in merged if not _known_offer_ended(deal, now)]
    free_board, paid_board, playtests_board = _board_deals(
        merged, enable_deals=config.enable_deals
    )

    if args.dry_run:
        print("Dry run. Nothing will be posted and the seen-state will not change.")
        print(_summary(merged, deals_enabled=config.enable_deals))
        if not state.seeded:
            print(
                "State has not been seeded. A real run refuses to post until you pass --seed."
            )
        for note in getattr(deals, "notes", []):
            print(note)
        if scan.failed:
            print(
                "Some store lookups failed, so those sections would keep still-valid deals."
            )
        free_action = sync_board(
            state,
            BOARD_FREE,
            free_board,
            client=client,
            env=env,
            posted_at=_now(),
            dry_run=True,
        )
        print(describe_board_plan(BOARD_FREE, free_action, free_board))
        print()
        print(render_alerts(free_board, config.discord_batch_size) or "Nothing is on offer right now.")
        if config.enable_deals:
            paid_action = sync_board(
                state,
                BOARD_PAID,
                paid_board,
                client=client,
                env=env,
                posted_at=_now(),
                dry_run=True,
            )
            print()
            print(describe_board_plan(BOARD_PAID, paid_action, paid_board))
            print()
            print(render_roundup(paid_board) or "Nothing is on offer right now.")
        playtests_action = sync_board(
            state,
            BOARD_PLAYTESTS,
            playtests_board,
            client=client,
            env=env,
            posted_at=_now(),
            dry_run=True,
        )
        print()
        print(describe_board_plan(BOARD_PLAYTESTS, playtests_action, playtests_board))
        print()
        print(render_playtests(playtests_board) or "Nothing is on offer right now.")
        return 0

    if not state.seeded:
        print(
            "State has not been seeded, so nothing was posted. "
            "Run `python -m deals_bot --seed` once to mark current deals as seen.",
            file=sys.stderr,
        )
        return 2

    stamp = _now()
    free_result = sync_board(
        state,
        BOARD_FREE,
        free_board,
        client=client,
        env=env,
        posted_at=stamp,
    )
    save_state(state_path, state)
    paid_result = "skipped"
    if config.enable_deals:
        if free_result in {"edited", "posted"}:
            client.pause(config.discord_pause_seconds)
        paid_result = sync_board(
            state,
            BOARD_PAID,
            paid_board,
            client=client,
            env=env,
            posted_at=stamp,
        )
        save_state(state_path, state)
    if paid_result in {"edited", "posted"} or (
        paid_result == "skipped" and free_result in {"edited", "posted"}
    ):
        client.pause(config.discord_pause_seconds)
    playtests_result = sync_board(
        state,
        BOARD_PLAYTESTS,
        playtests_board,
        client=client,
        env=env,
        posted_at=stamp,
    )
    save_state(state_path, state)

    boards_ok = (
        free_result != "failed"
        and paid_result != "failed"
        and playtests_result != "failed"
    )
    if boards_ok:
        state.mark(merged, stamp)
    if scan.complete and boards_ok:
        state.last_full_check = now
    save_state(state_path, state)

    if free_result == "failed" or paid_result == "failed" or playtests_result == "failed":
        print("One or more boards could not be updated.", file=sys.stderr)
        return 1
    if scan.failed:
        print(
            "Boards were updated, but a store lookup failed so the full scan "
            "will retry on the next hourly attempt."
        )
        return 0
    print(
        "Updated boards: "
        f"Free Loot {free_result}, Top Deals {paid_result}, "
        f"Steam Playtests {playtests_result}."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv(Path(".env"))
    try:
        return run(
            sys.argv[1:] if argv is None else argv,
            os.environ,
            HttpClient(),
            collect_deals,
        )
    except DealsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
