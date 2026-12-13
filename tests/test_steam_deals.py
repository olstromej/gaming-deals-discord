"""Steam deal gates, ranking, sale identity, and the one-post digest."""

from deals_bot.config import Config
from deals_bot.filtering import choose_alerts, steam_deal_funnel
from deals_bot.format import message_payloads, render_steam_digest
from tests.conftest import make_deal


def _deal(**overrides):
    base = dict(
        kind="deal",
        source="steam",
        discount_percent=60,
        price="$9.99",
        original_price="$19.99",
        original_price_cents=1999,
        review_score=8,
        review_label="Very Positive",
        percent_positive=90,
        review_count=5000,
        base_game=True,
    )
    base.update(overrides)
    return make_deal(**base)


def test_funnel_reports_each_cut_and_keeps_the_ranked_five():
    deals = [
        _deal(key="keep", title="Keeper", percent_positive=96, review_count=20000, discount_percent=70),
        _deal(key="dlc", title="Soundtrack", base_game=False),
        _deal(key="shallow", title="Shallow", discount_percent=40),
        _deal(key="cheap", title="Cheap", original_price="$9.99", original_price_cents=999),
        _deal(key="mixed", title="Mixed", review_score=5, review_label="Mixed", percent_positive=60),
        _deal(key="short", title="Few Reviews", review_count=999, percent_positive=95),
        _deal(key="edge", title="Ten Dollars", original_price="$10.00", original_price_cents=1000),
    ]
    deals.extend(
        _deal(key=f"extra-{index}", title=f"Extra {index}", percent_positive=81, review_count=1000 + index)
        for index in range(12)
    )
    picked, notes = steam_deal_funnel(deals, Config())
    text = "\n".join(notes)
    assert "rows at 50% off or more" in text
    assert "keeping base games only (1 removed)" in text
    assert "discount at least 50% (1 removed)" in text
    assert "regular price at least $10.00 (1 removed)" in text
    assert "at least 1,000 reviews (1 removed)" in text
    assert len(picked) == 5
    assert [deal.title for deal in picked[:2]] == ["Keeper", "Ten Dollars"]
    assert picked[0].title == "Keeper"
    assert all(deal.base_game for deal in picked)
    assert all((deal.original_price_cents or 0) >= 1000 for deal in picked)
    assert "Ten Dollars" in {deal.title for deal in picked}


def test_same_sale_window_is_one_seen_key_and_digest_is_one_message():
    first = _deal(key="steam-deal:42:1797444000", title="Portal", ends_label=None)
    again = _deal(key="steam-deal:42:1797444000", title="Portal", discount_percent=70)
    chosen = choose_alerts([first, again], Config(enable_deals=True))
    assert [deal.key for deal in chosen] == ["steam-deal:42:1797444000"]
    payloads = message_payloads(list(chosen), batch_size=10)
    assert len(payloads) == 1
    assert payloads[0]["allowed_mentions"] == {"parse": []}
    assert payloads[0]["embeds"][0]["title"] == "Deal roundup"
    rendered = render_steam_digest(list(chosen))
    assert "Portal" in rendered
    assert "60% off" in rendered or "70% off" in rendered


def test_whole_dollar_minimum_is_ten_dollars_not_ten_cents(tmp_path):
    from deals_bot.config import load_config

    path = tmp_path / "config.json"
    path.write_text('{"enable_deals": true, "steam": {"min_original_price": 10}}', encoding="utf-8")
    loaded = load_config(path, {})
    assert loaded.steam_min_original_price_cents == 1000
    assert loaded.steam_min_discount_percent == 50
    assert loaded.steam_min_percent_positive == 80
    assert loaded.min_steam_review_count == 1000
    assert loaded.steam_max_deals == 5
    assert loaded.ps_max_deals == 3
    assert loaded.deals_interval_hours == 24


def test_deals_flag_off_omits_the_steam_list():
    chosen = choose_alerts([_deal(title="On Sale")], Config(enable_deals=False))
    assert chosen == []
    assert any("off" in note for note in chosen.notes)
