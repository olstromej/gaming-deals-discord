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


def choose_alerts(deals: list[Deal], config: Config) -> list[Deal]:
    """Keep free games and PS Plus months. Paid deals only when enable_deals is on."""

    always = [deal for deal in deals if deal.kind in {"free_to_keep", "psplus"}]
    picked: list[Deal] = []
    if config.enable_deals:
        for source in ("ps_store", "steam"):
            pool = [
                deal
                for deal in deals
                if deal.kind == "deal" and deal.source == source and is_notable(deal, config)
            ]
            pool.sort(key=lambda deal: (-deal.score, deal.title.casefold(), deal.key))
            if config.max_deals_per_platform > 0:
                pool = pool[: config.max_deals_per_platform]
            picked.extend(pool)
    return _order(always + picked)


def _order(deals: list[Deal]) -> list[Deal]:
    def rank(deal: Deal) -> tuple:
        if deal.kind == "psplus":
            group = 0
        elif deal.kind == "free_to_keep":
            group = 1
        elif deal.source == "ps_store":
            group = 2
        else:
            group = 3
        return (group, -deal.score, deal.title.casefold(), deal.key)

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
