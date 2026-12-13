"""Command line: fetch, compare with seen-state, post or print."""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.collect import collect_deals
from deals_bot.config import load_config, load_dotenv
from deals_bot.discord import deliver
from deals_bot.errors import DealsError, PartialDelivery
from deals_bot.filtering import choose_alerts
from deals_bot.format import render_deal, render_steam_digest
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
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
    }
    for deal in deals:
        if deal.kind == "psplus":
            counts["psplus"] += 1
        elif deal.kind == "free_to_keep" and deal.source == "steam":
            counts["steam_free"] += 1
        elif deal.kind == "free_to_keep":
            counts["ps_free"] += 1
        elif deal.source == "ps_store":
            counts["ps_store"] += 1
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
        ]
    )
    if deals_enabled:
        lines.append(f"Steam notable deals: {picked['steam_deals']}")
        lines.append(f"PlayStation Store notable deals: {picked['ps_store']}")
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Post new Steam and PlayStation deals to Discord."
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
    return parser


def run(
    argv: list[str],
    env: dict[str, str],
    client: HttpClient,
    fetch,
) -> int:
    args = _parser().parse_args(argv)
    if args.dry_run and args.seed:
        raise DealsError("Use either --dry-run or --seed, not both")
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
    scanned = fetch(config, client)
    deals = choose_alerts(scanned, config)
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

    posting = state.unseen(deals)

    if args.dry_run:
        print("Dry run. Nothing will be posted and the seen-state will not change.")
        print(_summary(deals, deals_enabled=config.enable_deals))
        if not state.seeded:
            print(
                "State has not been seeded. A real run refuses to post until you pass --seed."
            )
        print(f"New: {len(posting)}. Already seen: {len(deals) - len(posting)}.")
        for note in getattr(deals, "notes", []):
            print(note)
        individuals = [deal for deal in posting if not (deal.kind == "deal" and deal.source == "steam")]
        steam_deals = [deal for deal in posting if deal.kind == "deal" and deal.source == "steam"]
        messages = len(individuals) + (1 if steam_deals else 0)
        if messages == 0:
            print("No new deals.")
            return 0
        print(f"Would post {messages} message(s).")
        for index, deal in enumerate(individuals, start=1):
            print()
            print(render_deal(deal, index))
        if steam_deals:
            print()
            print(render_steam_digest(steam_deals))
        return 0

    if not state.seeded:
        print(
            "State has not been seeded, so nothing was posted. "
            "Run `python -m deals_bot --seed` once to mark current deals as seen.",
            file=sys.stderr,
        )
        return 2

    if not posting:
        print("No new deals.")
        return 0

    try:
        deliver(
            client,
            posting,
            batch_size=config.discord_batch_size,
            pause_seconds=config.discord_pause_seconds,
            env=env,
        )
    except PartialDelivery as exc:
        state.mark(posting[: exc.sent_count], _now())
        save_state(state_path, state)
        print(f"error: {exc}", file=sys.stderr)
        print(
            f"Saved {exc.sent_count} posted deals so they are not sent again.",
            file=sys.stderr,
        )
        return 1

    state.mark(posting, _now())
    save_state(state_path, state)
    print(f"Posted {len(posting)} new deals.")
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
