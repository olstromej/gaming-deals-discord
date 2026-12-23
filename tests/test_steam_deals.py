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
        _deal(key="shallow", title="Shallow", discount_percent=39),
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
    assert "global top-seller rows scanned" in text
    assert "keeping base games only (1 removed)" in text
    assert "discount at least 40% (1 removed)" in text
    assert "regular price at least $10.00 (1 removed)" in text
    assert "at least 1,000 reviews (1 removed)" in text
    assert "ranked by Steam top-seller position" in text
    assert len(picked) == 5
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
    assert payloads[0]["embeds"][1]["title"] and "Steam Top Deals" in payloads[0]["embeds"][1]["title"]
    rendered = render_steam_digest(list(chosen))
    assert "Portal" in rendered
    assert "`-60%`" in rendered or "`-70%`" in rendered
    assert "[Portal](https://store.steampowered.com/app/1)" in rendered


def test_repo_config_enables_paid_deals_by_default():
    from pathlib import Path

    from deals_bot.config import load_config

    loaded = load_config(Path("config.json"), {})
    assert loaded.enable_deals is True


def test_whole_dollar_minimum_is_ten_dollars_not_ten_cents(tmp_path):
    from deals_bot.config import load_config

    path = tmp_path / "config.json"
    path.write_text('{"enable_deals": true, "steam": {"min_original_price": 10}}', encoding="utf-8")
    loaded = load_config(path, {})
    assert loaded.steam_min_original_price_cents == 1000
    assert loaded.steam_min_discount_percent == 40
    assert loaded.steam_topseller_rows == 200
    assert loaded.steam_min_percent_positive == 80
    assert loaded.min_steam_review_count == 1000
    assert loaded.steam_max_deals == 5
    assert loaded.ps_max_deals == 3
    assert loaded.xbox_max_deals == 3
    assert loaded.xbox_min_discount_percent == 40
    assert loaded.xbox_min_original_price_cents == 1000
    assert not hasattr(loaded, "deals_interval_hours")


def test_topseller_position_outranks_a_larger_review_count():
    niche = _deal(
        key="niche",
        title="New Release",
        popularity=8,
        review_count=59285,
        percent_positive=96,
        review_score=9,
        discount_percent=43,
        original_price="$69.99",
        original_price_cents=6999,
    )
    older = _deal(
        key="older",
        title="Old Favorite",
        popularity=40,
        review_count=500000,
        percent_positive=97,
        discount_percent=80,
    )
    too_small = _deal(key="tiny", title="Small Cut", popularity=1, discount_percent=39)
    picked, notes = steam_deal_funnel([older, too_small, niche], Config())
    assert [deal.title for deal in picked] == ["New Release", "Old Favorite"]
    assert "ranked by Steam top-seller position" in "\n".join(notes)


def test_topseller_html_keeps_chart_position_and_review_text():
    from deals_bot.sources.steam import parse_topseller_html

    html = """
    <a href="https://store.steampowered.com/app/3764200/Resident_Evil_Requiem/?snr=1">
      <img src="https://shared.example/header.jpg">
      <span class="title">Resident Evil Requiem</span>
      <div data-discount="43" data-price-final="3989">
        <div class="discount_original_price">$69.99</div>
        <div class="discount_final_price">$39.89</div>
      </div>
      <span data-tooltip-html="Overwhelmingly Positive&lt;br&gt;96% of the 59,285 user reviews for this game are positive."></span>
    </a>
    <a href="https://store.steampowered.com/app/10/Full_Price/">
      <span class="title">Full Price Game</span>
      <div class="discount_final_price">$59.99</div>
    </a>
    """
    deals = parse_topseller_html(html, start_rank=8)
    requiem, full = deals
    assert requiem.external_id == "3764200"
    assert requiem.popularity == 8
    assert requiem.discount_percent == 43
    assert requiem.original_price_cents == 6999
    assert requiem.review_score == 9
    assert requiem.percent_positive == 96
    assert requiem.review_count == 59285
    assert full.popularity == 9
    assert full.discount_percent == 0


def test_deals_flag_off_omits_the_steam_list():
    chosen = choose_alerts([_deal(title="On Sale")], Config(enable_deals=False))
    assert chosen == []
    assert any("off" in note for note in chosen.notes)
