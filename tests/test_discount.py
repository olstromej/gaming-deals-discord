"""Discount cutoff, independent of a particular store payload."""

from deals_bot.filtering import passes_discount
from tests.conftest import make_deal


def test_minimum_keeps_the_boundary_and_drops_what_is_below():
    assert passes_discount(make_deal(discount_percent=75), 75)
    assert not passes_discount(make_deal(discount_percent=74), 75)
    assert passes_discount(make_deal(discount_percent=100, kind="deal"), 75)


def test_free_and_ps_plus_ignore_the_minimum():
    free = make_deal(kind="free_to_keep", discount_percent=100, price="Free")
    monthly = make_deal(
        kind="psplus",
        source="psplus",
        discount_percent=None,
        key="psplus:post:game",
    )
    assert passes_discount(free, 100)
    assert passes_discount(monthly, 100)
    assert not passes_discount(make_deal(discount_percent=None, kind="deal"), 75)
