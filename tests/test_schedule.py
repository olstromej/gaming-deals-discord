"""Full-scan timing and Eastern Time formatting."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deals_bot.cli import run
from deals_bot.config import load_config
from deals_bot.http_client import HttpResponse
from deals_bot.schedule import format_eastern, format_sale_end_eastern, full_check_due
from deals_bot.state import load_state
from tests.conftest import make_deal


def test_full_check_is_due_after_the_slack_window_and_missing_success_is_due():
    last = datetime(2026, 12, 22, 6, 20, tzinfo=timezone.utc)
    too_soon = last + timedelta(hours=4)
    ready = last + timedelta(hours=5)
    drifted = last + timedelta(hours=7)
    due, nxt = full_check_due(last, too_soon)
    assert due is False
    assert nxt == last + timedelta(hours=6)
    assert full_check_due(last, ready)[0] is True
    assert full_check_due(last, drifted)[0] is True
    assert full_check_due(None, ready) == (True, None)


def test_repo_config_no_longer_delays_paid_board_edits():
    loaded = load_config(Path("config.json"), {})
    assert not hasattr(loaded, "deals_interval_hours")
    text = Path("config.json").read_text(encoding="utf-8")
    assert "deals_interval_hours" not in text


def test_eastern_clock_uses_standard_time_in_december():
    moment = datetime(2026, 12, 14, 0, 43, tzinfo=timezone.utc)
    assert format_eastern(moment) == "December 13, 2026 7:43 PM ET"


def test_steam_sale_end_format_uses_eastern_time():
    moment = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
    assert format_sale_end_eastern(moment) == "Jan 4, 2027 at 1:00 PM ET"


class _QuietClient:
    def post_json(self, url, payload, headers=None):
        raise AssertionError("dry-run must not post")

    def patch_json(self, url, payload, headers=None):
        raise AssertionError("dry-run must not edit")

    def pause(self, seconds):
        return None


class _RecordingClient:
    def __init__(self):
        self.payloads = []
        self.edits = []
        self.next_id = 2000000000000000001

    def post_json(self, url, payload, headers=None):
        self.payloads.append(payload)
        body = json.dumps({"id": str(self.next_id)}).encode("utf-8")
        self.next_id += 1
        return HttpResponse(200, body, {})

    def patch_json(self, url, payload, headers=None):
        self.edits.append((url, payload))
        return HttpResponse(200, b"{}", {})

    def pause(self, seconds):
        return None


def _write_state(path: Path, last_deals_post: datetime | None) -> None:
    payload = {
        "version": 1,
        "seeded": True,
        "seen": {},
    }
    if last_deals_post is not None:
        payload["last_deals_post"] = last_deals_post.strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps(payload), encoding="utf-8")


def _free_game():
    return make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="Free Weekend Game",
        discount_percent=100,
        price="Free",
    )


def _paid_deal():
    return make_deal(title="Resident Evil 4", key="steam-deal:2050650:1")


def _psplus_month():
    return make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        discount_percent=None,
    )


def test_dry_run_shows_paid_deals_without_a_roundup_interval(tmp_path, capsys):
    state = tmp_path / "seen.json"
    recent = datetime.now(timezone.utc) - timedelta(hours=24)
    _write_state(state, recent)
    before = state.read_text(encoding="utf-8")
    paid = _paid_deal()
    env = {"ENABLE_DEALS": "true"}

    assert run(["--dry-run", "--state", str(state)], env, _QuietClient(), lambda config, client: [paid]) == 0
    out = capsys.readouterr().out
    assert "Resident Evil 4" in out
    assert "Steam Top Deals" in out
    assert "Deals roundup skipped until" not in out
    assert state.read_text(encoding="utf-8") == before


def test_paid_deals_update_even_when_the_old_72_hour_stamp_is_recent(tmp_path):
    state = tmp_path / "seen.json"
    _write_state(state, datetime.now(timezone.utc) - timedelta(hours=24))
    client = _RecordingClient()
    env = {
        "ENABLE_DEALS": "true",
        "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret",
    }
    free = _free_game()
    psplus = _psplus_month()
    paid = _paid_deal()

    assert run(["--state", str(state)], env, client, lambda config, client: [free, psplus, paid]) == 0

    titles = [
        embed.get("title")
        for payload in client.payloads
        for embed in payload.get("embeds", [])
    ]
    descriptions = json.dumps(client.payloads)
    assert any(title and "Steam Free Games" in title for title in titles)
    assert "Free Weekend Game" in descriptions
    assert any(title and "PlayStation Plus Essential — December 2026" in title for title in titles)
    assert any(title and "Steam Top Deals" in title for title in titles)
    assert "Resident Evil 4" in descriptions
    loaded = load_state(state)
    assert "steam:9:100:0" in loaded.seen
    assert "psplus:2026-12" in loaded.seen
    assert "steam-deal:2050650:1" in loaded.seen
    assert loaded.boards["free"]
    assert loaded.boards["paid"]


def test_paid_board_is_created_when_none_has_been_posted(tmp_path):
    state = tmp_path / "seen.json"
    _write_state(state, datetime.now(timezone.utc) - timedelta(hours=72, minutes=1))
    client = _RecordingClient()
    env = {
        "ENABLE_DEALS": "true",
        "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret",
    }
    paid = _paid_deal()

    assert run(["--state", str(state)], env, client, lambda config, client: [paid]) == 0

    paid_payload = next(
        payload
        for payload in client.payloads
        if any(embed.get("title") and "Steam Top Deals" in embed["title"] for embed in payload["embeds"])
    )
    digest = next(embed for embed in paid_payload["embeds"] if embed.get("title"))
    assert digest["title"] and "Steam Top Deals" in digest["title"]
    assert "Resident Evil 4" in digest["description"]
    loaded = load_state(state)
    assert "steam-deal:2050650:1" in loaded.seen
    assert loaded.boards["paid"]
