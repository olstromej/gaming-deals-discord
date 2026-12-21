"""Daily deals roundup timing, in Eastern Time."""

import json
from datetime import datetime, timedelta, timezone

from deals_bot.cli import run
from deals_bot.schedule import deals_due, format_eastern, format_sale_end_eastern
from deals_bot.state import load_state
from tests.conftest import make_deal


def test_roundup_is_due_after_the_interval():
    last = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)
    almost = last + timedelta(hours=23)
    ready = last + timedelta(hours=24)
    due, nxt = deals_due(last, almost, 24)
    assert due is False
    assert nxt == ready
    assert deals_due(last, ready, 24)[0] is True
    assert deals_due(None, ready, 24) == (True, None)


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


def test_dry_run_skips_deals_until_the_interval_and_force_shows_them(tmp_path, capsys):
    state = tmp_path / "seen.json"
    recent = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    state.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "last_deals_post": recent,
                "seen": {},
            }
        ),
        encoding="utf-8",
    )
    before = state.read_text(encoding="utf-8")
    paid = make_deal(title="Resident Evil 4", key="steam-deal:2050650:1")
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
