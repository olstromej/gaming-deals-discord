"""Command line: fetch, compare with seen-state, post or print."""

import argparse
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.collect import collect_deals
from deals_bot.config import load_config, load_dotenv
from deals_bot.discord import deliver
from deals_bot.errors import DealsError, PartialDelivery
from deals_bot.format import render_deal
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.state import load_state, save_state


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _psplus_age(deal: Deal) -> int:
    """Smaller means a newer PlayStation Blog post, using the date in the URL."""

    match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", deal.url)
    if not match:
        return 0
    return 99999999 - int("".join(match.groups()))


def prioritize(deals: list[Deal]) -> list[Deal]:
    """PS Plus (newest post first), then free games, then PlayStation, then Steam."""

    def rank(deal: Deal) -> tuple:
        if deal.kind == "psplus":
            group = 0
        elif deal.kind == "free_to_keep":
            group = 1
        elif deal.source == "ps_store":
            group = 2
        else:
            group = 3
        return (
            group,
            _psplus_age(deal),
            -(deal.discount_percent or 0),
            deal.title.casefold(),
            deal.key,
        )

    ordered = sorted(deals, key=rank)
    unique: list[Deal] = []
    seen: set[str] = set()
    for deal in ordered:
        if deal.key in seen:
            continue
        seen.add(deal.key)
        unique.append(deal)
    return unique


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


def _summary(deals: list[Deal]) -> str:
    counts = _counts(deals)
    return "\n".join(
        [
            f"Steam free to keep: {counts['steam_free']}",
            f"Steam deals: {counts['steam_deals']}",
            f"PlayStation Plus Essential games: {counts['psplus']}",
            f"PlayStation Store free to keep: {counts['ps_free']}",
            f"PlayStation Store deals: {counts['ps_store']}",
        ]
    )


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
        "--max-posts",
        type=int,
        help="Most deals to post this run. 0 means no cap.",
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
        max_posts=args.max_posts,
        state_path=args.state,
    )
    state_path = Path(config.state_path)
    state = load_state(state_path)
    deals = prioritize(fetch(config, client))
    print(_summary(deals), file=sys.stderr)

    if args.seed:
        if not deals:
            print(
                "Warning: the sources returned no deals. Seeding an empty list "
                "means the next deals will all look new.",
                file=sys.stderr,
            )
        added = state.mark(deals, _now())
        state.seeded = True
        save_state(state_path, state)
        print(
            f"Seeded {len(deals)} current items "
            f"({added} new, {len(deals) - added} already recorded). "
            "Nothing was posted."
        )
        return 0

    new = state.unseen(deals)
    if config.max_posts_per_run > 0:
        posting = new[: config.max_posts_per_run]
        deferred = new[config.max_posts_per_run :]
    else:
        posting = new
        deferred = []

    if args.dry_run:
        print("Dry run. Nothing will be posted and the seen-state will not change.")
        print(_summary(deals))
        if not state.seeded:
            print(
                "State has not been seeded. A real run refuses to post until you pass --seed."
            )
        print(f"New: {len(new)}. Already seen: {len(deals) - len(new)}.")
        if not posting:
            print("No new deals.")
            return 0
        print(f"Would post {len(posting)}.")
        if deferred:
            print(
                f"Would defer {len(deferred)} because max_posts_per_run is {config.max_posts_per_run}."
            )
        for index, deal in enumerate(posting, start=1):
            print()
            print(render_deal(deal, index))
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
    if deferred:
        print(
            f"{len(deferred)} more new deals were left unseen and will be sent on a later run."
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
