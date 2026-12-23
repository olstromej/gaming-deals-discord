"""Decide which parsed deals are worth an alert."""

import math
import re

from deals_bot.config import Config
from deals_bot.models import Deal
from deals_bot.prices import price_to_cents


def steam_notable_score(discount_percent: int, review_count: int) -> float:
    """Favor a deep discount on a game people actually play."""

    if discount_percent <= 0 or review_count <= 0:
        return 0.0
    return discount_percent * math.log10(review_count)


def playstation_notable_score(discount_percent: int, bestseller_rank: int) -> float:
    """Favor a deep discount that is also high in the current best-seller list."""

    if discount_percent <= 0 or bestseller_rank <= 0:
        return 0.0
    return discount_percent * math.log10(1 + 100_000 / bestseller_rank)


def passes_discount(deal: Deal, minimum: int) -> bool:
    """Keep free-to-keep games, PS Plus months, and steep enough sales."""

    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    if deal.discount_percent is None:
        return False
    return deal.discount_percent >= minimum


def _original_cents(deal: Deal) -> int | None:
    if deal.original_price_cents is not None:
        return deal.original_price_cents
    return price_to_cents(deal.original_price)


def passes_reputation(deal: Deal, config: Config) -> bool:
    """Require Very Positive or Metacritic when the source actually provides one.

    PlayStation Store rows from the deals grid have neither, so they skip this
    gate. A Steam row passes when its review summary meets the floor or, if a
    Metacritic score is present, that score meets its floor.
    """

    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    review_known = deal.review_score is not None
    meta_known = deal.metacritic is not None
    if not review_known and not meta_known:
        return True
    review_ok = review_known and deal.review_score >= config.min_steam_review_score
    meta_ok = meta_known and deal.metacritic >= config.min_metacritic
    return bool(review_ok or meta_ok)


def passes_popularity(deal: Deal, config: Config) -> bool:
    """Require enough Steam reviews, or a high PlayStation best-seller rank."""

    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    if deal.source == "steam":
        return (deal.review_count or 0) >= config.min_steam_review_count
    if deal.source == "ps_store":
        if config.ps_max_bestseller_rank <= 0:
            return True
        if deal.popularity is None:
            return False
        return deal.popularity <= config.ps_max_bestseller_rank
    return True


def passes_original_price(deal: Deal, config: Config) -> bool:
    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    cents = _original_cents(deal)
    if cents is None:
        return False
    return cents >= config.min_original_price_cents


def is_notable(deal: Deal, config: Config) -> bool:
    """Paid deals must clear price, reputation, popularity, and the discount floor."""

    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    return (
        passes_discount(deal, config.min_discount_percent)
        and passes_original_price(deal, config)
        and passes_reputation(deal, config)
        and passes_popularity(deal, config)
    )


class AlertSelection(list):
    """Chosen alerts, plus the Steam filter counts for the dry run."""

    def __init__(self, deals: list[Deal], notes: list[str]):
        super().__init__(deals)
        self.notes = notes


def _steam_rank(deal: Deal) -> tuple:
    """Current top-seller position first, then review count, then discount."""

    return (
        deal.popularity if deal.popularity is not None else 10**9,
        -(deal.review_count or 0),
        -(deal.discount_percent or 0),
        deal.title.casefold(),
        deal.key,
    )


def steam_deal_funnel(deals: list[Deal], config: Config) -> tuple[list[Deal], list[str]]:
    """Narrow Steam discounts to a short ranked list and record each cut."""

    current = [deal for deal in deals if deal.kind == "deal" and deal.source == "steam"]
    notes = [f"Steam deal filter ({_dollars(config.steam_min_original_price_cents)} minimum, {config.steam_min_discount_percent}%+):"]
    notes.append("  query asks for base games only, so DLC, soundtracks, software, and bundles are not in the rows below")
    notes.append(f"  {len(current):5d}  global top-seller rows scanned")

    def cut(label: str, predicate) -> None:
        nonlocal current
        kept = [deal for deal in current if predicate(deal)]
        removed = len(current) - len(kept)
        current = kept
        notes.append(f"  {len(current):5d}  after {label} ({removed} removed)")

    cut("keeping base games only", lambda deal: deal.base_game)
    cut(
        f"discount at least {config.steam_min_discount_percent}%",
        lambda deal: (deal.discount_percent or 0) >= config.steam_min_discount_percent,
    )
    cut(
        f"regular price at least {_dollars(config.steam_min_original_price_cents)}",
        lambda deal: (_original_cents(deal) or 0) >= config.steam_min_original_price_cents,
    )
    cut(
        f"Very Positive or better and at least {config.steam_min_percent_positive}% positive",
        lambda deal: (deal.review_score or 0) >= config.min_steam_review_score
        and (deal.percent_positive or 0) >= config.steam_min_percent_positive,
    )
    cut(
        f"at least {config.min_steam_review_count:,} reviews",
        lambda deal: (deal.review_count or 0) >= config.min_steam_review_count,
    )
    qualified = len(current)
    ranked = sorted(current, key=_steam_rank)
    if config.steam_max_deals > 0:
        picked = ranked[: config.steam_max_deals]
    else:
        picked = ranked
    removed = qualified - len(picked)
    cap = config.steam_max_deals if config.steam_max_deals > 0 else qualified
    notes.append(
        f"  {len(picked):5d}  selected, ranked by Steam top-seller position, then review count, then discount "
        f"(cap {cap}, {removed} left out)"
    )
    return picked, notes


def _dollars(cents: int) -> str:
    return f"${cents / 100:.2f}"


def normalize_title(title: str) -> str:
    text = (title or "").casefold()
    for mark in ("™", "®", "©"):
        text = text.replace(mark, "")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _sale_cents(deal: Deal) -> int | None:
    return price_to_cents(deal.price)


def epic_deal_funnel(
    deals: list[Deal],
    config: Config,
    steam_picked: list[Deal],
) -> tuple[list[Deal], list[str]]:
    """Keep notable Epic top sellers and drop Steam overlaps unless Epic is cheaper."""

    current = [deal for deal in deals if deal.kind == "deal" and deal.source == "epic"]
    notes = [
        "Epic deal filter "
        f"({_dollars(config.epic_min_original_price_cents)} minimum, "
        f"{config.epic_min_discount_percent}%+):"
    ]
    notes.append(f"  {len(current):5d}  top-seller rows scanned")

    def cut(label: str, predicate) -> None:
        nonlocal current
        kept = [deal for deal in current if predicate(deal)]
        removed = len(current) - len(kept)
        current = kept
        notes.append(f"  {len(current):5d}  after {label} ({removed} removed)")

    cut("keeping base games only", lambda deal: deal.base_game)
    cut(
        f"discount at least {config.epic_min_discount_percent}%",
        lambda deal: (deal.discount_percent or 0) >= config.epic_min_discount_percent
        and (deal.discount_percent or 0) < 100,
    )
    cut(
        f"regular price at least {_dollars(config.epic_min_original_price_cents)}",
        lambda deal: (_original_cents(deal) or 0) >= config.epic_min_original_price_cents,
    )
    if config.epic_max_topseller_rank > 0:
        cut(
            f"Epic top-seller rank at most {config.epic_max_topseller_rank}",
            lambda deal: deal.popularity is not None
            and deal.popularity <= config.epic_max_topseller_rank,
        )

    steam_by_title = {normalize_title(deal.title): deal for deal in steam_picked}

    def cheaper_or_unique(deal: Deal) -> bool:
        steam = steam_by_title.get(normalize_title(deal.title))
        if steam is None:
            return True
        epic_price = _sale_cents(deal)
        steam_price = _sale_cents(steam)
        if epic_price is None or steam_price is None:
            return False
        return epic_price < steam_price

    cut("dropping Steam overlaps unless Epic is cheaper", cheaper_or_unique)
    ranked = sorted(
        current,
        key=lambda deal: (
            deal.popularity if deal.popularity is not None else 10**9,
            -(deal.discount_percent or 0),
            deal.title.casefold(),
            deal.key,
        ),
    )
    if config.epic_max_deals > 0:
        picked = ranked[: config.epic_max_deals]
    else:
        picked = ranked
    notes.append(
        f"  {len(picked):5d}  selected, ranked by Epic top-seller position, then discount "
        f"(cap {config.epic_max_deals if config.epic_max_deals > 0 else len(ranked)}, "
        f"{len(ranked) - len(picked)} left out)"
    )
    return picked, notes


def xbox_deal_funnel(deals: list[Deal], config: Config) -> tuple[list[Deal], list[str]]:
    """Keep notable Xbox Game Deals and cap the roundup."""

    current = [deal for deal in deals if deal.kind == "deal" and deal.source == "xbox"]
    notes = [
        "Xbox deal filter "
        f"({_dollars(config.xbox_min_original_price_cents)} minimum, "
        f"{config.xbox_min_discount_percent}%+):"
    ]
    notes.append(f"  {len(current):5d}  Game Deals rows scanned")

    def cut(label: str, predicate) -> None:
        nonlocal current
        kept = [deal for deal in current if predicate(deal)]
        removed = len(current) - len(kept)
        current = kept
        notes.append(f"  {len(current):5d}  after {label} ({removed} removed)")

    cut("keeping base games only", lambda deal: deal.base_game)
    cut(
        f"discount at least {config.xbox_min_discount_percent}%",
        lambda deal: (deal.discount_percent or 0) >= config.xbox_min_discount_percent
        and (deal.discount_percent or 0) < 100,
    )
    cut(
        f"regular price at least {_dollars(config.xbox_min_original_price_cents)}",
        lambda deal: (_original_cents(deal) or 0) >= config.xbox_min_original_price_cents,
    )
    ranked = sorted(
        current,
        key=lambda deal: (
            deal.popularity if deal.popularity is not None else 10**9,
            -(deal.discount_percent or 0),
            deal.title.casefold(),
            deal.key,
        ),
    )
    if config.xbox_max_deals > 0:
        picked = ranked[: config.xbox_max_deals]
    else:
        picked = ranked
    notes.append(
        f"  {len(picked):5d}  selected, ranked by Xbox Game Deals position, then discount "
        f"(cap {config.xbox_max_deals if config.xbox_max_deals > 0 else len(ranked)}, "
        f"{len(ranked) - len(picked)} left out)"
    )
    return picked, notes


def choose_alerts(deals: list[Deal], config: Config) -> AlertSelection:
    """Keep free games and PS Plus months. Paid deals only when enable_deals is on."""

    always = [deal for deal in deals if deal.kind in {"free_to_keep", "psplus", "playtest"}]
    picked: list[Deal] = []
    notes: list[str] = []
    if config.enable_deals:
        steam_picked, notes = steam_deal_funnel(deals, config)
        picked.extend(steam_picked)
        pool = [
            deal
            for deal in deals
            if deal.kind == "deal" and deal.source == "ps_store" and is_notable(deal, config)
        ]
        pool.sort(
            key=lambda deal: (
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.discount_percent or 0),
                deal.title.casefold(),
                deal.key,
            )
        )
        if config.ps_max_deals > 0:
            pool = pool[: config.ps_max_deals]
        picked.extend(pool)
        epic_picked, epic_notes = epic_deal_funnel(deals, config, steam_picked)
        picked.extend(epic_picked)
        notes.extend(epic_notes)
        xbox_picked, xbox_notes = xbox_deal_funnel(deals, config)
        picked.extend(xbox_picked)
        notes.extend(xbox_notes)
    else:
        notes = ["Paid Steam deal alerts are off (enable_deals is false)."]
    return AlertSelection(_order(always + picked), notes)


def _order(deals: list[Deal]) -> list[Deal]:
    def rank(deal: Deal) -> tuple:
        if deal.kind == "psplus":
            group = 0
        elif deal.kind == "free_to_keep":
            group = 1
        elif deal.kind == "playtest":
            group = 6
        elif deal.source == "ps_store":
            group = 2
        elif deal.source == "epic" and deal.kind == "deal":
            group = 3
        elif deal.source == "xbox" and deal.kind == "deal":
            group = 4
        else:
            group = 5
        if deal.source == "steam" and deal.kind == "deal":
            secondary = (
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.review_count or 0),
                -(deal.discount_percent or 0),
            )
        elif deal.source == "ps_store" and deal.kind == "deal":
            secondary = (
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.discount_percent or 0),
                0,
            )
        elif deal.source == "epic" and deal.kind == "deal":
            secondary = (
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.discount_percent or 0),
                0,
            )
        elif deal.source == "xbox" and deal.kind == "deal":
            secondary = (
                deal.popularity if deal.popularity is not None else 10**9,
                -(deal.discount_percent or 0),
                0,
            )
        elif deal.kind == "playtest":
            secondary = (
                deal.popularity if deal.popularity is not None else 10**9,
                0,
                0,
            )
        else:
            secondary = (-deal.score, 0, 0)
        return (group, secondary, deal.title.casefold(), deal.key)

    ordered: list[Deal] = []
    seen: set[str] = set()
    for deal in sorted(deals, key=rank):
        if deal.key in seen:
            continue
        seen.add(deal.key)
        ordered.append(deal)
    # PS Plus months: newer announcement URL first, which _order's score sort
    # does not know. Stable-sort those to the front by post date separately.
    psplus = [deal for deal in ordered if deal.kind == "psplus"]
    rest = [deal for deal in ordered if deal.kind != "psplus"]
    psplus.sort(key=lambda deal: (_psplus_age(deal), deal.title.casefold()))
    return psplus + rest


def _psplus_age(deal: Deal) -> int:
    match = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", deal.url)
    if not match:
        return 0
    return 99999999 - int("".join(match.groups()))
