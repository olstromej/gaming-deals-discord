"""Hourly scheduled attempts: skip, recover, retry, and manual bypass."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deals_bot.cli import run
from deals_bot.errors import DealsError
from deals_bot.format import BANNER_PAID_URL
from deals_bot.state import load_state
from deals_bot.tracking import track_message
from tests.conftest import make_deal
from tests.test_cleanup import ENV, PAID_ID, CleanupClient, _steam

WORKFLOW = Path(".github/workflows/deals.yml")


def _write_state(path: Path, *, last_full_check: datetime | None = None, records=None, seen=None) -> None:
    payload = {
        "version": 1,
        "seeded": True,
        "seen": seen or {},
        "messages": {record["id"]: record for record in (records or [])},
    }
    if last_full_check is not None:
        payload["last_full_check"] = last_full_check.strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps(payload), encoding="utf-8")


def _scan_bomb(config, client):
    raise AssertionError("full deal scan should have been skipped")


def test_workflow_attempts_hourly_away_from_the_top_of_the_hour():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'cron: "17 * * * *"' in text
    assert "python -m deals_bot --scheduled" in text
    assert "cancel-in-progress: false" in text
    assert "group: deal-alerts" in text


def test_missed_slot_is_recovered_by_a_later_scheduled_attempt(tmp_path, capsys):
    state = tmp_path / "seen.json"
    stale = datetime.now(timezone.utc) - timedelta(hours=12)
    _write_state(state, last_full_check=stale)
    client = CleanupClient()
    scanned = {"n": 0}

    def fetch(config, client):
        scanned["n"] += 1
        return []

    assert run(["--scheduled", "--state", str(state)], ENV, client, fetch) == 0
    assert scanned["n"] == 1
    loaded = load_state(state)
    assert loaded.last_full_check is not None
    assert loaded.last_full_check > stale
    assert loaded.boards["free"]
    assert loaded.boards["paid"]


def test_recent_success_skips_the_scan_but_still_cleans_up(tmp_path, capsys):
    state = tmp_path / "seen.json"
    ended = _steam(ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc))
    recent = datetime.now(timezone.utc) - timedelta(hours=2)
    record = track_message(
        PAID_ID,
        [ended],
        banner_url=BANNER_PAID_URL,
        posted_at="2026-12-22T02:53:14Z",
    )
    _write_state(
        state,
        last_full_check=recent,
        records=[record],
        seen={
            ended.key: {
                "title": ended.title,
                "source": ended.source,
                "seen_at": "2026-12-22T02:53:14Z",
            }
        },
    )
    client = CleanupClient()
    assert run(["--scheduled", "--state", str(state)], ENV, client, _scan_bomb) == 0
    out = capsys.readouterr().out
    assert "Skipping the deal scan" in out
    assert client.deletes == []
    assert client.edits
    assert client.edits[0][1]["embeds"][1]["description"] == "Nothing is on offer right now."
    loaded = load_state(state)
    assert PAID_ID in loaded.messages
    assert loaded.messages[PAID_ID]["deals"] == []
    assert ended.key in loaded.seen
    assert loaded.last_full_check is not None
    assert abs((loaded.last_full_check - recent).total_seconds()) < 2


def test_failed_check_is_retried_by_the_next_scheduled_attempt(tmp_path):
    state = tmp_path / "seen.json"
    stale = datetime.now(timezone.utc) - timedelta(hours=12)
    _write_state(state, last_full_check=stale)
    client = CleanupClient()

    def boom(config, client):
        raise DealsError("Steam query failed")

    try:
        run(["--scheduled", "--state", str(state)], ENV, client, boom)
    except DealsError:
        pass
    else:
        raise AssertionError("expected the failed scan to raise")
    loaded = load_state(state)
    assert loaded.last_full_check is not None
    assert abs((loaded.last_full_check - stale).total_seconds()) < 2

    scanned = {"n": 0}

    def fetch(config, client):
        scanned["n"] += 1
        return []

    assert run(["--scheduled", "--state", str(state)], ENV, client, fetch) == 0
    assert scanned["n"] == 1
    assert load_state(state).last_full_check > stale


def test_manual_run_seed_and_adopt_are_not_skipped(tmp_path):
    state = tmp_path / "seen.json"
    recent = datetime.now(timezone.utc) - timedelta(hours=1)
    deal = make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="Free Keep",
        discount_percent=100,
        price="Free",
    )
    _write_state(
        state,
        last_full_check=recent,
        seen={
            deal.key: {
                "title": deal.title,
                "source": deal.source,
                "seen_at": "2026-12-22T02:53:14Z",
            }
        },
    )
    client = CleanupClient()
    scanned = {"n": 0}

    def fetch(config, client):
        scanned["n"] += 1
        return [deal]

    assert run(["--state", str(state)], ENV, client, fetch) == 0
    assert scanned["n"] == 1

    scanned["n"] = 0
    assert run(["--seed", "--state", str(state)], ENV, client, fetch) == 0
    assert scanned["n"] == 1

    adopt_state = tmp_path / "adopt.json"
    adopt_state.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "last_full_check": recent.strftime("%Y-%m-%dT%H:%M:%SZ"),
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

    class Adoptish(CleanupClient):
        def get_json(self, url, headers=None):
            raise AssertionError("adopt is exercised through --adopt, not a scan")

    # Adopt still reads the message and is not blocked by a recent full check.
    from tests.test_adopt import AdoptClient, _payload_for

    payload = _payload_for(
        [
            make_deal(
                kind="free_to_keep",
                key="steam:9:100:0",
                title="Free Keep",
                discount_percent=100,
                price="Free",
                url="https://store.steampowered.com/app/9",
            )
        ]
    )
    adopt_client = AdoptClient({"1584765726319972493": payload})
    # The free-game payload uses the free banner and Steam Free Games heading.
    assert (
        run(
            ["--adopt", "1584765726319972493", "--state", str(adopt_state)],
            ENV,
            adopt_client,
            _scan_bomb,
        )
        == 0
    )
    assert "1584765726319972493" in load_state(adopt_state).messages


def test_older_state_file_without_last_full_check_still_loads_and_scans(tmp_path):
    state = tmp_path / "seen.json"
    state.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "seen": {
                    "steam:1:80:0": {
                        "title": "First",
                        "source": "steam",
                        "seen_at": "2026-12-13T00:00:00Z",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = load_state(state)
    assert loaded.last_full_check is None
    assert loaded.messages == {}
    client = CleanupClient()
    scanned = {"n": 0}

    def fetch(config, client):
        scanned["n"] += 1
        return []

    assert run(["--scheduled", "--state", str(state)], ENV, client, fetch) == 0
    assert scanned["n"] == 1
    assert load_state(state).last_full_check is not None
    assert "steam:1:80:0" in load_state(state).seen
