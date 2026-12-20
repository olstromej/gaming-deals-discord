"""Embed shape, mention suppression, and batching."""

from datetime import datetime, timezone

from deals_bot.format import embed_for, message_payloads, render_deal
from tests.conftest import make_deal


def test_embed_has_the_fields_a_channel_needs():
    deal = make_deal(
        title="Portal",
        platform="Steam",
        price="$0.99",
        original_price="$9.99",
        discount_percent=90,
        ends_at=datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc),
        url="https://store.steampowered.com/app/400",
        image_url="https://cdn.example/header.jpg",
    )
    embed = embed_for(deal)
    assert embed["title"] == "Portal"
    assert embed["url"] == "https://store.steampowered.com/app/400"
    assert embed["image"]["url"] == "https://cdn.example/header.jpg"
    fields = {field["name"]: field["value"] for field in embed["fields"]}
    assert fields["Platform"] == "Steam"
    assert fields["Price"] == "$0.99 (was $9.99, 90% off)"
    assert fields["Ends"] == "December 16, 2026 18:00 UTC"
    assert "@" not in embed["title"]


def test_missing_end_time_omits_the_field_and_insecure_images_are_dropped():
    deal = make_deal(ends_at=None, ends_label=None, image_url="http://insecure.example/a.jpg")
    embed = embed_for(deal)
    assert "Ends" not in {field["name"] for field in embed["fields"]}
    assert "image" not in embed

    labeled = make_deal(
        ends_label="Tuesday, December 1 to Monday January 4",
        kind="psplus",
        source="psplus",
        review_label=None,
        review_count=None,
    )
    fields = {field["name"]: field["value"] for field in embed_for(labeled)["fields"]}
    assert fields["Ends"].startswith("Tuesday, December 1")


def test_messages_batch_embeds_and_disable_mentions():
    deals = [
        make_deal(kind="free_to_keep", key=f"steam:{index}:100:0", title=f"Game {index}", discount_percent=100, price="Free")
        for index in range(11)
    ]
    payloads = message_payloads(deals, batch_size=10)
    assert len(payloads) == 2
    assert len(payloads[0]["embeds"]) == 10
    assert len(payloads[1]["embeds"]) == 1
    for payload in payloads:
        assert payload["allowed_mentions"] == {"parse": []}
        assert "content" not in payload
    assert message_payloads([], 10) == []


def test_dry_run_text_includes_link_price_and_platform():
    text = render_deal(
        make_deal(
            title="Portal",
            platform="Steam",
            url="https://store.steampowered.com/app/400",
            image_url="https://cdn.example/header.jpg",
        ),
        1,
    )
    assert "Portal" in text
    assert "platform: Steam" in text
    assert "price:" in text
    assert "https://store.steampowered.com/app/400" in text
    assert "https://cdn.example/header.jpg" in text
