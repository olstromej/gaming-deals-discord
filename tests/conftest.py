"""Shared helpers for parser and state tests."""

import json
from pathlib import Path

from deals_bot.models import Deal

FIXTURES = Path(__file__).parent / "fixtures"


def load_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_deal(**overrides) -> Deal:
    base = dict(
        key="steam:1:80:0",
        external_id="1",
        title="Example Game",
        platform="Steam",
        source="steam",
        kind="deal",
        price="$4.00",
        original_price="$20.00",
        discount_percent=80,
        ends_at=None,
        ends_label=None,
        url="https://store.steampowered.com/app/1",
        image_url="https://example.com/header.jpg",
        blurb="Steam deal.",
        original_price_cents=2000,
        review_count=5000,
        review_score=8,
        review_label="Very Positive",
        percent_positive=90,
        base_game=True,
        popularity=5000,
        score=296.0,
    )
    base.update(overrides)
    return Deal(**base)
