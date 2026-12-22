"""Command line: fetch, compare with seen-state, post or print."""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.adopt import adopt_messages
from deals_bot.cleanup import run_cleanup
from deals_bot.collect import collect_deals
from deals_bot.config import load_config, load_dotenv
from deals_bot.discord import deliver, parse_message_ids, post_payload
from deals_bot.errors import DealsError, PartialDelivery
from deals_bot.filtering import choose_alerts
from deals_bot.format import alert_batches, message_payloads, render_alerts, render_roundup
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.schedule import deals_due, format_eastern, full_check_due
from deals_bot.sources.playstation import enrich_playstation_sale_ends
from deals_bot.sources.steam import enrich_steam_sale_ends
from deals_bot.state import load_state, save_state
from deals_bot.tracking import banner_url_from_payload, track_message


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
        elif deal.source == "steam":
            counts["steam_deals"] += 1
    return counts


def _summary(chosen: list[Deal], *, deals_enabled: bool) -> str:
    """Counts of what this run would actually post."""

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
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Post new Steam, PlayStation, and Epic Games Store deals to Discord."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be posted. Does not send messages or update state.",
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
        help="Most notable paid deals to post per platform this run. 0 means no cap. Default is 5.",
    )
    parser.add_argument(
        "--min-price",
        type=float,
        help="Minimum original price in dollars for paid deals. Default is 19.99.",
    )
    parser.add_argument("--state", help="Path to the seen-state JSON file.")
    parser.add_argument("--config", help="Path to config.json.")
    parser.add_argument(
        "--force-deals",
        action="store_true",
        help="With --dry-run, show the deals roundup even when the roundup interval would skip it.",
    )
    parser.add_argument(
        "--scheduled",
        action="store_true",
        help="Scheduled attempt: clean up ended deals, and skip the full scan when a recent successful check is already recorded.",
    )
    return parser


def _remember_messages(state, records: list[dict]) -> None:
    for record in records:
        message_id = str(record.get("id") or "")
        if message_id:
            state.messages[message_id] = record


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
    if args.force_deals and not args.dry_run:
        raise DealsError("--force-deals only works with --dry-run")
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

    scanned = fetch(config, client)
    deals = choose_alerts(scanned, config)
    if config.enable_deals:
        deals = enrich_steam_sale_ends(client, deals, config)
        deals = enrich_playstation_sale_ends(client, deals, config)
    print(_summary(deals, deals_enabled=config.enable_deals), file=sys.stderr)

    if args.seed:
        if not deals:
            print(
                "Warning: nothing currently qualifies. Seeding an empty list "
                "means the next qualifying deals will all look new.",
                file=sys.stderr,
            )
        added = state.mark(deals, _now())
        state.seeded = True
        save_state(state_path, state)
        print(
            f"Seeded {len(deals)} current alerts "
            f"({added} new, {len(deals) - added} already recorded). "
            "Nothing was posted."
        )
        return 0

    free_alerts = [deal for deal in deals if deal.kind != "deal"]
    paid_alerts = [deal for deal in deals if deal.kind == "deal"]
    posting_free = state.unseen(free_alerts)
    now = datetime.now(timezone.utc)
    due, next_at = deals_due(state.last_deals_post, now, config.deals_interval_hours)
    show_paid = config.enable_deals and (due or (args.dry_run and args.force_deals))
    posting_paid = state.unseen(paid_alerts) if show_paid else []

    if args.dry_run:
        print("Dry run. Nothing will be posted and the seen-state will not change.")
        print(_summary(deals, deals_enabled=config.enable_deals))
        if not state.seeded:
            print(
                "State has not been seeded. A real run refuses to post until you pass --seed."
            )
        _print_deals_schedule(
            enabled=config.enable_deals,
            due=due,
            next_at=next_at,
            forced=args.force_deals,
        )
        if config.enable_deals and show_paid:
            for note in getattr(deals, "notes", []):
                print(note)
        preview = list(posting_free) + list(posting_paid)
        messages = len(alert_batches(preview, config.discord_batch_size))
        if messages == 0:
            print("No new deals.")
            return 0
        print(f"Would post {messages} message(s).")
        if posting_free:
            print()
            print(render_alerts(posting_free, config.discord_batch_size))
        if posting_paid:
            print()
            print(render_roundup(posting_paid))
        elif config.enable_deals and show_paid:
            print("No new deals in the roundup.")
        return 0

    if not state.seeded:
        print(
            "State has not been seeded, so nothing was posted. "
            "Run `python -m deals_bot --seed` once to mark current deals as seen.",
            file=sys.stderr,
        )
        return 2

    if not posting_free and not posting_paid:
        print("No new deals.")
        _record_full_check(state_path, state, now)
        return 0

    stamp = _now()
    paid_sent = False
    try:
        if posting_free:
            _count, records = deliver(
                client,
                posting_free,
                batch_size=config.discord_batch_size,
                pause_seconds=config.discord_pause_seconds,
                env=env,
                posted_at=stamp,
            )
            _remember_messages(state, records)
    except PartialDelivery as exc:
        posted_free = exc.sent_deals or posting_free[: exc.sent_count]
        state.mark(posted_free, stamp)
        _remember_messages(state, exc.sent_messages)
        save_state(state_path, state)
        print(f"error: {exc}", file=sys.stderr)
        print(
            f"Saved {len(posted_free)} posted deals so they are not sent again.",
            file=sys.stderr,
        )
        return 1
    try:
        if posting_paid:
            if posting_free:
                client.pause(config.discord_pause_seconds)
            payload = message_payloads(posting_paid, config.discord_batch_size)[0]
            message_id = post_payload(client, payload, env=env)
            paid_sent = True
            if message_id:
                _remember_messages(
                    state,
                    [
                        track_message(
                            message_id,
                            posting_paid,
                            banner_url=banner_url_from_payload(payload),
                            posted_at=stamp,
                            paid_layout=2,
                        )
                    ],
                )
    except DealsError as exc:
        if posting_free:
            state.mark(posting_free, stamp)
            save_state(state_path, state)
            print(f"error: {exc}", file=sys.stderr)
            print("Saved the free-game posts. The deals roundup was not sent.", file=sys.stderr)
            return 1
        raise

    state.mark(posting_free, stamp)
    if paid_sent:
        state.mark(posting_paid, stamp)
        state.last_deals_post = now
    state.last_full_check = now
    save_state(state_path, state)
    posted = len(alert_batches(posting_free, config.discord_batch_size)) + (
        1 if paid_sent else 0
    )
    print(f"Posted {posted} message(s).")
    return 0


def _record_full_check(state_path: Path, state, now: datetime) -> None:
    """Remember a successful full scan so later scheduled attempts can skip it."""

    state.last_full_check = now
    save_state(state_path, state)


def _print_deals_schedule(*, enabled: bool, due: bool, next_at: datetime | None, forced: bool) -> None:
    if not enabled:
        return
    if due:
        print("Deals roundup would post this run.")
        return
    when = format_eastern(next_at) if next_at is not None else "later"
    if forced:
        print(
            f"Deals roundup skipped until {when} on a real run. "
            "Showing it because --force-deals."
        )
        return
    print(f"Deals roundup skipped until {when}.")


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
