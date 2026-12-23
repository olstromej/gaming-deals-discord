"""Tracked-message cleanup: expiry, edits, deletes, and safe failures."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from deals_bot.cli import run
from deals_bot.config import Config
from deals_bot.errors import HttpError
from deals_bot.expiry import deal_has_ended, psplus_window_end
from deals_bot.format import BANNER_FREE_URL, BANNER_PAID_URL, alert_batches
from deals_bot.http_client import HttpResponse
from deals_bot.state import load_state, save_state
from deals_bot.tracking import snapshot_deal, track_message
from tests.conftest import FIXTURES, make_deal

WEBHOOK = "https://discord.com/api/webhooks/123/super-secret-token"
ENV = {"DISCORD_WEBHOOK_URL": WEBHOOK, "ENABLE_DEALS": "true"}
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
FREE_ID = "1584765726319972493"
PAID_ID = "1584765736151416935"


def _steam(**overrides):
    base = dict(
        kind="deal",
        source="steam",
        key="steam-deal:1091500:1799085600",
        external_id="1091500",
        title="Cyberpunk 2077",
        price="$17.99",
        original_price="$59.99",
        discount_percent=70,
        url="https://store.steampowered.com/app/1091500",
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        popularity=8,
        review_count=409000,
        percent_positive=89,
        review_label="Very Positive",
    )
    base.update(overrides)
    return make_deal(**base)


def _ps(**overrides):
    base = dict(
        kind="deal",
        source="ps_store",
        platform="PS5",
        key="psn:UP0082-PPSA08666_00-0783148264580163:85",
        external_id="UP0082-PPSA08666_00-0783148264580163",
        title="FINAL FANTASY VII REBIRTH",
        price="$7.49",
        original_price="$49.99",
        discount_percent=85,
        url="https://store.playstation.com/en-us/product/UP0082-PPSA08666_00-0783148264580163",
        ends_at=None,
        popularity=12,
        review_label=None,
        review_count=None,
        percent_positive=None,
    )
    base.update(overrides)
    return make_deal(**base)


def _epic(**overrides):
    base = dict(
        kind="deal",
        source="epic",
        platform="Epic Games Store",
        key="epic-deal:helloneighbor:d76580cab11b4216bfa1a16ee820d680:80:2027-01-04T18:00:00Z",
        external_id="helloneighbor:d76580cab11b4216bfa1a16ee820d680",
        title="Hello Neighbor",
        price="$5.99",
        original_price="$29.99",
        discount_percent=80,
        url="https://store.epicgames.com/en-US/p/hello-neighbor",
        ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        popularity=4,
        review_label=None,
        review_count=None,
        percent_positive=None,
    )
    base.update(overrides)
    return make_deal(**base)


def _psplus(**overrides):
    base = dict(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        external_id="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
        price="Included with PS Plus Essential",
        original_price=None,
        url="https://blog.playstation.com/2026/11/25/playstation-plus-monthly-games-for-december/",
        ends_at=None,
        ends_label="Tuesday, December 1 to Monday January 4",
        blurb="• Tony Hawk’s Pro Skater 3+4 (PS5, PS4)\n• Dragon Ball Xenoverse 2 (PS5, PS4)",
        platform="PS5, PS4",
        review_label=None,
        review_count=None,
        percent_positive=None,
    )
    base.update(overrides)
    return make_deal(**base)


def _epic_free(**overrides):
    base = dict(
        kind="free_to_keep",
        source="epic",
        platform="Epic Games Store",
        key="epic:d5241c76f178492ea1540fce45616757:74af9838712c44f7a8c3fd70a42b8acb:2026-12-21T16:00:00Z:2026-12-22T16:00:00Z",
        external_id="d5241c76f178492ea1540fce45616757:74af9838712c44f7a8c3fd70a42b8acb",
        title="Demonic Mahjong",
        price="Free",
        original_price=None,
        discount_percent=100,
        url="https://store.epicgames.com/en-US/p/demonic-mahjong",
        ends_at=datetime(2026, 12, 22, 16, 0, tzinfo=timezone.utc),
        review_label=None,
        review_count=None,
        percent_positive=None,
    )
    base.update(overrides)
    return make_deal(**base)


class CleanupClient:
    def __init__(self, *, missing=None, fail_edit=False, ps_html=None, steam=None, epic=None):
        self.payloads = []
        self.edits = []
        self.deletes = []
        self.gets = []
        self.pauses = []
        self.missing = set(missing or [])
        self.fail_edit = fail_edit
        self.ps_html = ps_html
        self.steam = steam or {}
        self.epic = epic or {}
        self.next_id = 2000000000000000001

    def pause(self, seconds):
        self.pauses.append(seconds)

    def post_json(self, url, payload, headers=None):
        self.payloads.append(payload)
        body = json.dumps({"id": str(self.next_id)}).encode("utf-8")
        self.next_id += 1
        return HttpResponse(200, body, {})

    def get_json(self, url, headers=None):
        self.gets.append(url)
        if "IStoreBrowseService/GetItems" in url:
            return self.steam
        raise HttpError(f"unexpected GET {url}")

    def get_bytes(self, url, headers=None):
        self.gets.append(url)
        if self.ps_html is None:
            raise HttpError("HTTP 503 from https://store.playstation.com/en-us/product/x")
        if isinstance(self.ps_html, Exception):
            raise self.ps_html
        return self.ps_html

    def post_json_data(self, url, payload, headers=None):
        self.gets.append(url)
        offer_id = ((payload or {}).get("variables") or {}).get("id")
        if offer_id in self.epic:
            return self.epic[offer_id]
        raise HttpError("Epic catalog lookup failed")

    def patch_json(self, url, payload, headers=None):
        message_id = url.rstrip("/").rsplit("/", 1)[-1]
        if message_id in self.missing:
            raise HttpError("HTTP 404 from https://discord.com/api/webhooks/[redacted]: Unknown Message")
        if self.fail_edit:
            raise HttpError("HTTP 500 from https://discord.com/api/webhooks/[redacted]: nope")
        self.edits.append((message_id, payload))
        return HttpResponse(200, b"{}", {})

    def delete(self, url, headers=None):
        message_id = url.rstrip("/").rsplit("/", 1)[-1]
        if message_id in self.missing:
            raise HttpError("HTTP 404 from https://discord.com/api/webhooks/[redacted]: Unknown Message")
        self.deletes.append(message_id)
        return HttpResponse(204, b"", {})


def _write_tracked(path: Path, records: list[dict], seen_deals: list) -> None:
    seen = {
        deal.key: {"title": deal.title, "source": deal.source, "seen_at": "2026-12-22T02:53:14Z"}
        for deal in seen_deals
    }
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "last_deals_post": "2026-12-22T02:53:12Z",
                "seen": seen,
                "messages": {record["id"]: record for record in records},
            }
        ),
        encoding="utf-8",
    )


def _record(message_id, deals, banner):
    paid = bool(deals) and all(deal.kind == "deal" for deal in deals)
    return track_message(
        message_id,
        deals,
        banner_url=banner,
        posted_at="2026-12-22T02:53:14Z",
        paid_layout=2 if paid else None,
    )


def _steam_live(appid="1091500", price="1799", original="5999", percent=70, end=1799085600):
    return {
        "response": {
            "store_items": [
                {
                    "appid": int(appid),
                    "success": 1,
                    "best_purchase_option": {
                        "final_price_in_cents": price,
                        "original_price_in_cents": original,
                        "discount_pct": percent,
                        "active_discounts": [{"discount_end_date": end}] if end else [],
                    },
                }
            ]
        }
    }


def _epic_live(offer_id, sale, original, end):
    return {
        "data": {
            "Catalog": {
                "catalogOffer": {
                    "id": offer_id,
                    "price": {
                        "totalPrice": {"discountPrice": sale, "originalPrice": original},
                        "lineOffers": [{"appliedRules": [{"endDate": end}]}],
                    },
                    "promotions": {"promotionalOffers": []},
                }
            }
        }
    }


def test_psplus_window_waits_until_the_us_store_cutoff():
    deal = _psplus()
    ends = psplus_window_end(deal)
    assert ends == datetime(2027, 1, 5, 17, 0, tzinfo=timezone.utc)
    assert deal_has_ended(deal, now=datetime(2027, 1, 4, 23, 0, tzinfo=timezone.utc), client=None, config=Config()) is False
    assert deal_has_ended(deal, now=datetime(2027, 1, 5, 16, 59, tzinfo=timezone.utc), client=None, config=Config()) is False
    assert deal_has_ended(deal, now=datetime(2027, 1, 5, 17, 0, tzinfo=timezone.utc), client=None, config=Config()) is True


def test_partial_expiry_edits_the_message_and_keeps_seen_keys(tmp_path, monkeypatch):
    state = tmp_path / "seen.json"
    live = _steam()
    ended = _steam(
        key="steam-deal:1174180:1",
        external_id="1174180",
        title="Red Dead Redemption 2",
        url="https://store.steampowered.com/app/1174180",
        ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
    )
    _write_tracked(state, [_record(PAID_ID, [live, ended], BANNER_PAID_URL)], [live, ended])
    client = CleanupClient(steam=_steam_live())
    monkeypatch.setattr("deals_bot.cli.collect_deals", lambda config, client: [])
    monkeypatch.setattr("deals_bot.expiry._live_offer", lambda deal, client, config: {
        "price_cents": 1799,
        "ends_at": live.ends_at,
        "free": False,
        "on_sale": True,
    } if deal.external_id == "1091500" else None)

    assert run(["--state", str(state)], ENV, client, lambda config, client: [live, ended]) == 0
    assert client.deletes == []
    assert client.edits
    payload = client.edits[0][1]
    assert payload["embeds"][0] == {"image": {"url": BANNER_PAID_URL}}
    description = payload["embeds"][1]["description"]
    assert "Cyberpunk 2077" in description
    assert "Red Dead Redemption 2" not in description
    assert "$17.99" in description
    loaded = load_state(state)
    assert ended.key in loaded.seen
    assert live.key in loaded.seen
    assert [deal["title"] for deal in loaded.messages[PAID_ID]["deals"]] == ["Cyberpunk 2077"]


def test_full_expiry_keeps_the_board_with_an_empty_line(tmp_path):
    state = tmp_path / "seen.json"
    ended = _epic_free(ends_at=datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc))
    psplus = _psplus()
    _write_tracked(
        state,
        [_record(FREE_ID, [psplus, ended], BANNER_FREE_URL)],
        [psplus, ended],
    )
    # Force both deals ended by moving the clock through a patched now in cleanup.
    client = CleanupClient()
    # PS Plus is still active, so expire only the Epic game by using its known end.
    # Make Epic already over, keep PS Plus: that is partial. For full expiry, expire both.
    ended_month = _psplus(ends_label="Tuesday, November 3 to Monday November 30", key="psplus:2026-11", title="PlayStation Plus Essential — November 2026")
    _write_tracked(
        state,
        [_record(FREE_ID, [ended_month, ended], BANNER_FREE_URL)],
        [ended_month, ended],
    )
    assert run(["--state", str(state)], ENV, client, lambda config, client: []) == 0
    assert client.deletes == []
    assert client.edits
    payload = client.edits[0][1]
    assert payload["embeds"][0] == {"image": {"url": BANNER_FREE_URL}}
    assert payload["embeds"][1]["description"] == "Nothing is on offer right now."
    loaded = load_state(state)
    assert FREE_ID in loaded.messages
    assert loaded.messages[FREE_ID]["deals"] == []
    assert ended.key in loaded.seen
    assert ended_month.key in loaded.seen


def test_empty_store_section_is_dropped_and_other_stores_stay(tmp_path, monkeypatch):
    state = tmp_path / "seen.json"
    steam = _steam()
    playstation = _ps()
    epic = _epic(ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc))
    _write_tracked(
        state,
        [_record(PAID_ID, [steam, playstation, epic], BANNER_PAID_URL)],
        [steam, playstation, epic],
    )
    html = (FIXTURES / "ps_product_offer.html").read_bytes()
    client = CleanupClient(ps_html=html, steam=_steam_live())
    monkeypatch.setattr(
        "deals_bot.expiry._live_offer",
        lambda deal, client, config: {
            "price_cents": 1799 if deal.source == "steam" else 749,
            "ends_at": datetime(2027, 1, 9, 7, 59, tzinfo=timezone.utc),
            "free": False,
            "on_sale": True,
        },
    )
    assert run(["--state", str(state)], ENV, client, lambda config, client: []) == 0
    assert client.edits
    titles = [embed.get("title") or "" for embed in client.edits[0][1]["embeds"]]
    assert any("Steam Top Deals" in title for title in titles)
    assert any("PlayStation 5 Top Deals" in title for title in titles)
    assert not any("Epic Top Deals" in title for title in titles)
    assert client.edits[0][1]["embeds"][0]["image"]["url"] == BANNER_PAID_URL


def test_ps5_without_an_end_date_uses_the_product_page(tmp_path):
    state = tmp_path / "seen.json"
    deal = _ps()
    _write_tracked(state, [_record(PAID_ID, [deal], BANNER_PAID_URL)], [deal])
    html = (FIXTURES / "ps_product_offer.html").read_bytes()
    client = CleanupClient(ps_html=html)
    assert deal_has_ended(deal, now=NOW, client=client, config=Config()) is False

    ended_html = html.replace(b"2027-01-09T07:59:00.000Z", b"2026-12-22T07:59:00.000Z")
    client = CleanupClient(ps_html=ended_html)
    assert deal_has_ended(deal, now=NOW, client=client, config=Config()) is True

    worse = html.replace(b"$7.49", b"$19.99")
    client = CleanupClient(ps_html=worse)
    assert deal_has_ended(deal, now=NOW, client=client, config=Config()) is True


def test_failed_product_fetch_leaves_the_ps5_deal_up(tmp_path):
    deal = _ps()
    client = CleanupClient(ps_html=HttpError("HTTP 429 from https://store.playstation.com"))
    assert deal_has_ended(deal, now=NOW, client=client, config=Config()) is False
    empty = CleanupClient(ps_html=b"")
    assert deal_has_ended(deal, now=NOW, client=empty, config=Config()) is False
    missing = CleanupClient(ps_html=b"<html>no offers here</html>")
    assert deal_has_ended(deal, now=NOW, client=missing, config=Config()) is False


def test_404_recreates_the_missing_board(tmp_path):
    state = tmp_path / "seen.json"
    deal = _steam(ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc))
    live = _steam()
    _write_tracked(state, [_record(PAID_ID, [deal], BANNER_PAID_URL)], [deal, live])
    client = CleanupClient(missing={PAID_ID})
    assert run(["--state", str(state)], ENV, client, lambda config, client: [live]) == 0
    loaded = load_state(state)
    assert PAID_ID not in loaded.messages
    assert loaded.boards["paid"] != PAID_ID
    assert loaded.boards["paid"] in loaded.messages
    assert live.key in loaded.seen
    assert client.payloads


def test_old_state_file_loads_without_reseeding_or_reposting(tmp_path, capsys):
    state = tmp_path / "seen.json"
    deal = _steam()
    state.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "last_deals_post": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "seen": {
                    deal.key: {
                        "title": deal.title,
                        "source": deal.source,
                        "seen_at": "2026-12-22T02:53:14Z",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = load_state(state)
    assert loaded.messages == {}
    client = CleanupClient(steam=_steam_live())
    assert run(["--state", str(state)], ENV, client, lambda config, client: [deal]) == 0
    assert client.payloads
    loaded = load_state(state)
    assert loaded.seeded is True
    assert loaded.boards["paid"]
    assert "Cyberpunk 2077" in json.dumps(client.payloads)


def test_cleanup_runs_when_the_paid_roundup_is_skipped(tmp_path, monkeypatch):
    state = tmp_path / "seen.json"
    ended = _steam(ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc))
    _write_tracked(state, [_record(PAID_ID, [ended], BANNER_PAID_URL)], [ended])
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [ended]) == 0
    assert client.deletes == []
    assert client.edits
    assert client.edits[0][1]["embeds"][1]["description"] == "Nothing is on offer right now."
    assert ended.key in load_state(state).seen
    assert PAID_ID in load_state(state).messages


def test_dry_run_shows_cleanup_without_editing_or_writing_state(tmp_path, capsys):
    state = tmp_path / "seen.json"
    ended = _steam(ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc))
    live = _steam()
    _write_tracked(state, [_record(PAID_ID, [live, ended], BANNER_PAID_URL)], [live, ended])
    before = state.read_text(encoding="utf-8")
    client = CleanupClient(steam=_steam_live())
    assert run(["--dry-run", "--state", str(state)], ENV, client, lambda config, client: []) == 0
    out = capsys.readouterr().out
    assert f"Message {PAID_ID}: would edit" in out
    assert "Red Dead" not in out or "Cyberpunk 2077" in out
    assert client.edits == []
    assert client.deletes == []
    assert state.read_text(encoding="utf-8") == before


def test_cleanup_error_does_not_include_the_webhook_token(tmp_path, capsys):
    state = tmp_path / "seen.json"
    live = _steam()
    ended = _steam(
        key="steam-deal:2:1",
        external_id="2",
        title="Ended Game",
        url="https://store.steampowered.com/app/2",
        ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
    )
    _write_tracked(state, [_record(PAID_ID, [live, ended], BANNER_PAID_URL)], [live, ended])
    client = CleanupClient(fail_edit=True, steam=_steam_live())
    assert run(["--state", str(state)], ENV, client, lambda config, client: []) == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "super-secret-token" not in combined
    assert WEBHOOK not in combined
    assert PAID_ID in load_state(state).messages
    posted_banners = {
        payload["embeds"][0]["image"]["url"]
        for payload in client.payloads
        if payload.get("embeds")
    }
    assert posted_banners <= {
        BANNER_FREE_URL,
        "https://raw.githubusercontent.com/olstromej/gaming-deals-discord/main/assets/banner-playtests.png",
    }


def test_cleanup_failure_does_not_block_new_posts(tmp_path):
    state = tmp_path / "seen.json"
    live = _steam()
    ended = _steam(
        key="steam-deal:2:1",
        external_id="2",
        title="Ended Game",
        url="https://store.steampowered.com/app/2",
        ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
    )
    fresh = make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="New Free Game",
        discount_percent=100,
        price="Free",
        url="https://store.steampowered.com/app/9",
    )
    _write_tracked(state, [_record(PAID_ID, [live, ended], BANNER_PAID_URL)], [live, ended])
    client = CleanupClient(fail_edit=True, steam=_steam_live())
    assert run(["--state", str(state)], ENV, client, lambda config, client: [fresh]) == 1
    assert client.payloads
    assert "New Free Game" in json.dumps(client.payloads)
    loaded = load_state(state)
    assert PAID_ID in loaded.messages
    assert all(
        payload["embeds"][0]["image"]["url"] != BANNER_PAID_URL for payload in client.payloads
    )


def test_dropping_out_of_the_top_list_does_not_end_a_ps5_deal(tmp_path):
    deal = _ps()
    html = (FIXTURES / "ps_product_offer.html").read_bytes()
    client = CleanupClient(ps_html=html)
    # The current scan can omit the game; the product page still shows the sale.
    assert deal_has_ended(deal, now=NOW, client=client, config=Config()) is False


def test_tracked_paid_message_is_refreshed_once_with_end_dates(tmp_path):
    state = tmp_path / "seen.json"
    steam = _steam()
    playstation = _ps()
    epic = _epic()
    record = track_message(
        PAID_ID,
        [steam, playstation, epic],
        banner_url=BANNER_PAID_URL,
        posted_at="2026-12-22T02:53:14Z",
    )
    assert "paid_layout" not in record
    _write_tracked(state, [record], [steam, playstation, epic])
    html = (FIXTURES / "ps_product_offer.html").read_bytes()
    client = CleanupClient(ps_html=html, steam=_steam_live())
    keys_before = set(load_state(state).seen)

    assert run(["--state", str(state)], ENV, client, lambda config, client: [steam, playstation, epic]) == 0
    assert client.edits
    assert len(client.edits) >= 1
    payload = client.edits[0][1]
    descriptions = "\n".join(embed.get("description") or "" for embed in payload["embeds"])
    assert "Ends Jan 4, 2027 at 1:00 PM ET" in descriptions
    assert "Deals Rank #12 · Ends Jan 9, 2027 at 2:59 AM ET" in descriptions
    assert "#4 Top Seller · Ends Jan 4, 2027 at 1:00 PM ET" in descriptions
    steam_footer = next(
        embed["footer"]["text"]
        for embed in payload["embeds"]
        if embed.get("title") and "Steam Top Deals" in embed["title"]
    )
    assert steam_footer == "Steam"
    loaded = load_state(state)
    assert set(loaded.seen) == keys_before
    assert playstation.key in loaded.seen
    assert loaded.messages[PAID_ID]["paid_layout"] == 2
    stored_ps = next(
        deal for deal in loaded.messages[PAID_ID]["deals"] if deal["source"] == "ps_store"
    )
    assert stored_ps["key"] == playstation.key
    assert stored_ps["ends_at"] == "2027-01-09T07:59:00Z"

    client.edits.clear()
    client.payloads.clear()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [steam, playstation, epic]) == 0
    assert client.edits == []
    assert client.payloads == []
    assert set(load_state(state).seen) == keys_before


def test_refresh_leaves_a_playstation_date_off_when_the_product_page_cannot_be_read(tmp_path):
    state = tmp_path / "seen.json"
    playstation = _ps()
    record = track_message(
        PAID_ID,
        [playstation],
        banner_url=BANNER_PAID_URL,
        posted_at="2026-12-22T02:53:14Z",
    )
    _write_tracked(state, [record], [playstation])
    client = CleanupClient(ps_html=b"<html>no offers here</html>")
    assert run(["--state", str(state)], ENV, client, lambda config, client: [playstation]) == 0
    assert len(client.edits) == 1
    description = client.edits[0][1]["embeds"][1]["description"]
    assert "FINAL FANTASY VII REBIRTH" in description
    assert "Deals Rank #12" in description
    assert "Ends " not in description
    loaded = load_state(state)
    assert loaded.messages[PAID_ID]["deals"][0]["ends_at"] is None
    assert playstation.key in loaded.seen
