"""Paid-deals roundup timing, in Eastern Time."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deals_bot.cli import run
from deals_bot.config import load_config
from deals_bot.schedule import deals_due, format_eastern, format_sale_end_eastern, full_check_due
from deals_bot.state import load_state
from tests.conftest import make_deal


def test_roundup_is_due_after_the_72_hour_interval():
    last = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
    after_one_day = last + timedelta(hours=24)
    almost = last + timedelta(hours=71)
    ready = last + timedelta(hours=72)
    due, nxt = deals_due(last, after_one_day, 72)
    assert due is False
    assert nxt == ready
    assert deals_due(last, almost, 72)[0] is False
    assert deals_due(last, ready, 72)[0] is True
    assert deals_due(None, ready, 72) == (True, None)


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


def test_repo_config_sets_the_roundup_interval_to_72_hours():
    loaded = load_config(Path("config.json"), {})
    assert loaded.deals_interval_hours == 72


def test_eastern_clock_uses_standard_time_in_december():
    moment = datetime(2026, 12, 14, 0, 43, tzinfo=timezone.utc)
    assert format_eastern(moment) == "December 13, 2026 7:43 PM ET"


def test_steam_sale_end_format_uses_eastern_time():
    moment = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
    assert format_sale_end_eastern(moment) == "Jan 4, 2027 at 1:00 PM ET"


class _QuietClient:
    def post_json(self, url, payload, headers=None):
        raise AssertionError("dry-run must not post")

    def pause(self, seconds):
        return None


class _RecordingClient:
    def __init__(self):
        self.payloads = []

    def post_json(self, url, payload, headers=None):
        self.payloads.append(payload)
        return None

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


def test_dry_run_skips_deals_until_the_interval_and_force_shows_them(tmp_path, capsys):
    state = tmp_path / "seen.json"
    recent = datetime.now(timezone.utc) - timedelta(hours=24)
    _write_state(state, recent)
    before = state.read_text(encoding="utf-8")
    paid = _paid_deal()
    env = {"ENABLE_DEALS": "true"}

    assert run(["--dry-run", "--state", str(state)], env, _QuietClient(), lambda config, client: [paid]) == 0
    skipped = capsys.readouterr().out
    assert "Deals roundup skipped until" in skipped
    assert "Resident Evil 4" not in skipped
    assert state.read_text(encoding="utf-8") == before

    assert (
        run(
            ["--dry-run", "--force-deals", "--state", str(state)],
            env,
            _QuietClient(),
            lambda config, client: [paid],
        )
        == 0
    )
    forced = capsys.readouterr().out
    assert "Showing it because --force-deals" in forced
    assert "Resident Evil 4" in forced
    assert "Steam Top Deals" in forced
    assert state.read_text(encoding="utf-8") == before
    assert load_state(state).last_deals_post is not None


def test_roundup_is_skipped_before_72_hours_and_free_alerts_still_post(tmp_path):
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
    assert not any(title and "Steam Top Deals" in title for title in titles)
    assert "Resident Evil 4" not in json.dumps(client.payloads)
    loaded = load_state(state)
    assert "steam:9:100:0" in loaded.seen
    assert "psplus:2026-12" in loaded.seen
    assert "steam-deal:2050650:1" not in loaded.seen


def test_roundup_posts_after_72_hours(tmp_path):
    state = tmp_path / "seen.json"
    _write_state(state, datetime.now(timezone.utc) - timedelta(hours=72, minutes=1))
    client = _RecordingClient()
    env = {
        "ENABLE_DEALS": "true",
        "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret",
    }
    paid = _paid_deal()

    assert run(["--state", str(state)], env, client, lambda config, client: [paid]) == 0

    assert len(client.payloads) == 1
    digest = client.payloads[0]["embeds"][1]
    assert digest["title"] and "Steam Top Deals" in digest["title"]
    assert "Resident Evil 4" in digest["description"]
    loaded = load_state(state)
    assert "steam-deal:2050650:1" in loaded.seen
    assert loaded.last_deals_post is not None
