"""Decide which parsed deals are worth an alert."""

from deals_bot.models import Deal


def passes_discount(deal: Deal, minimum: int) -> bool:
    """Keep free-to-keep games, PS Plus monthly games, and steep enough sales.

    The minimum applies only to ordinary paid discounts. A game that is
    temporarily free, and a PlayStation Plus Essential monthly game, always
    pass.
    """

    if deal.kind in {"free_to_keep", "psplus"}:
        return True
    if deal.discount_percent is None:
        return False
    return deal.discount_percent >= minimum
