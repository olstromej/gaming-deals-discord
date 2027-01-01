"""In-place Free Loot and Top Deals boards."""

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from deals_bot.cli import run
from deals_bot.collect import STEAM_DEALS, ScanResult
from deals_bot.format import (
    BANNER_FREE_URL,
    BANNER_PAID_URL,
    BANNER_PLAYTESTS_URL,
    NOTHING_ON_OFFER,
    board_payload,
)
from deals_bot.state import load_state
from deals_bot.tracking import deal_from_snapshot, track_message
from tests.conftest import make_deal
from tests.test_cleanup import (
    ENV,
    FREE_ID,
    PAID_ID,
    CleanupClient,
    _epic,
    _epic_free,
    _ps,
    _psplus,
    _record,
    _steam,
    _write_tracked,
)

LIVE_STATE = Path("state/seen.json")


def _future_steam(**overrides):
    data = dict(ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc))
    data.update(overrides)
    return _steam(**data)


def _discord_posts(client):
    return [payload for payload in client.payloads if isinstance(payload, dict) and "embeds" in payload]


def test_full_scan_edits_tracked_boards_in_place(tmp_path):
    state = tmp_path / "seen.json"
    psplus = _psplus()
    steam = _future_steam()
    _write_tracked(
        state,
        [
            _record(FREE_ID, [psplus], BANNER_FREE_URL),
            _record(PAID_ID, [steam], BANNER_PAID_URL),
        ],
        [psplus, steam],
    )
    client = CleanupClient()
    replacement = _future_steam(
        key="steam-deal:1091500:1799085601",
        title="Cyberpunk 2077",
        price="$14.99",
        discount_percent=75,
    )
    assert run(["--state", str(state)], ENV, client, lambda config, client: [psplus, replacement]) == 0
    posted = _discord_posts(client)
    assert posted
    assert all(
        payload["embeds"][0]["image"]["url"] == BANNER_PLAYTESTS_URL for payload in posted
    )
    assert client.deletes == []
    edited_ids = [message_id for message_id, _payload in client.edits]
    assert FREE_ID in edited_ids or PAID_ID in edited_ids
    paid_edit = next(payload for message_id, payload in client.edits if message_id == PAID_ID)
    assert "$14.99" in paid_edit["embeds"][1]["description"]
    loaded = load_state(state)
    assert loaded.boards["free"] == FREE_ID
    assert loaded.boards["paid"] == PAID_ID
    assert loaded.boards["playtests"]
    assert FREE_ID in loaded.messages
    assert PAID_ID in loaded.messages


def test_unchanged_content_makes_no_discord_request(tmp_path):
    state = tmp_path / "seen.json"
    psplus = _psplus()
    steam = _future_steam()
    free_payload = board_payload([psplus], paid=False)
    paid_payload = board_payload([steam], paid=True)
    _write_tracked(
        state,
        [
            _record(FREE_ID, [psplus], BANNER_FREE_URL),
            _record(PAID_ID, [steam], BANNER_PAID_URL),
        ],
        [psplus, steam],
    )
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [psplus, steam]) == 0
    client.edits.clear()
    client.payloads.clear()
    client.gets.clear()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [psplus, steam]) == 0
    assert client.edits == []
    assert _discord_posts(client) == []
    assert free_payload["embeds"][0]["image"]["url"] == BANNER_FREE_URL
    assert paid_payload["embeds"][0]["image"]["url"] == BANNER_PAID_URL


def test_new_deal_replaces_an_ended_one_on_the_same_message(tmp_path):
    state = tmp_path / "seen.json"
    ended = _future_steam(
        key="steam-deal:1174180:1",
        external_id="1174180",
        title="Red Dead Redemption 2",
        url="https://store.steampowered.com/app/1174180",
        ends_at=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
    )
    fresh = _future_steam()
    _write_tracked(state, [_record(PAID_ID, [ended], BANNER_PAID_URL)], [ended])
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [fresh]) == 0
    assert PAID_ID in load_state(state).messages
    descriptions = " ".join(
        payload["embeds"][1].get("description") or ""
        for message_id, payload in client.edits
        if message_id == PAID_ID
    )
    assert "Cyberpunk 2077" in descriptions
    assert "Red Dead Redemption 2" not in descriptions
    posted_banners = {
        payload["embeds"][0]["image"]["url"] for payload in _discord_posts(client)
    }
    assert posted_banners <= {BANNER_FREE_URL, BANNER_PLAYTESTS_URL}


def test_previously_seen_active_deals_stay_on_the_board(tmp_path):
    state = tmp_path / "seen.json"
    steam = _future_steam()
    _write_tracked(state, [_record(PAID_ID, [steam], BANNER_PAID_URL)], [steam])
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [steam]) == 0
    loaded = load_state(state)
    assert steam.key in loaded.seen
    assert [deal["title"] for deal in loaded.messages[PAID_ID]["deals"]] == ["Cyberpunk 2077"]
    client.edits.clear()
    client.payloads.clear()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [steam]) == 0
    assert [deal["title"] for deal in load_state(state).messages[PAID_ID]["deals"]] == [
        "Cyberpunk 2077"
    ]


def test_one_store_failure_keeps_that_stores_still_valid_deals(tmp_path):
    state = tmp_path / "seen.json"
    steam = _future_steam()
    playstation = _ps(ends_at=datetime(2027, 1, 9, 7, 59, tzinfo=timezone.utc))
    epic = _epic()
    _write_tracked(
        state,
        [_record(PAID_ID, [steam, playstation, epic], BANNER_PAID_URL)],
        [steam, playstation, epic],
    )
    client = CleanupClient()

    def fetch(config, client):
        return ScanResult([playstation, epic], failed={STEAM_DEALS})

    assert run(["--state", str(state)], ENV, client, fetch) == 0
    loaded = load_state(state)
    titles = [deal["title"] for deal in loaded.messages[PAID_ID]["deals"]]
    assert "Cyberpunk 2077" in titles
    assert "FINAL FANTASY VII REBIRTH" in titles
    assert "Hello Neighbor" in titles
    assert loaded.last_full_check is None


def test_empty_board_refills_the_same_message(tmp_path):
    state = tmp_path / "seen.json"
    ended = _epic_free(ends_at=datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc))
    _write_tracked(state, [_record(FREE_ID, [ended], BANNER_FREE_URL)], [ended])
    client = CleanupClient()
    assert run(["--scheduled", "--state", str(state)], ENV, client, lambda config, client: []) == 0
    loaded = load_state(state)
    assert FREE_ID in loaded.messages
    assert loaded.messages[FREE_ID]["deals"] == []
    empty_edit = next(payload for message_id, payload in client.edits if message_id == FREE_ID)
    assert empty_edit["embeds"][1]["description"] == NOTHING_ON_OFFER

    refill = _epic_free(
        key="epic:new:offer:2026-12-23T16:00:00Z:2026-12-24T16:00:00Z",
        title="New Free Epic Game",
        ends_at=datetime.now(timezone.utc) + timedelta(days=2),
        url="https://store.epicgames.com/en-US/p/new-free",
    )
    client.edits.clear()
    client.payloads.clear()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [refill]) == 0
    assert _discord_posts(client) == []
    refill_edit = next(payload for message_id, payload in client.edits if message_id == FREE_ID)
    assert "New Free Epic Game" in json.dumps(refill_edit)
    assert load_state(state).boards["free"] == FREE_ID


def test_404_recreates_only_the_missing_board(tmp_path):
    state = tmp_path / "seen.json"
    steam = _future_steam()
    updated = _future_steam(price="$12.99", discount_percent=78)
    _write_tracked(state, [_record(PAID_ID, [steam], BANNER_PAID_URL)], [steam])
    client = CleanupClient(missing={PAID_ID})
    assert run(["--state", str(state)], ENV, client, lambda config, client: [updated]) == 0
    loaded = load_state(state)
    assert PAID_ID not in loaded.messages
    new_id = loaded.boards["paid"]
    assert new_id != PAID_ID
    assert new_id in loaded.messages
    assert _discord_posts(client)


def test_no_recreation_on_5xx_timeout_or_429(tmp_path):
    steam = _future_steam()

    class Failing(CleanupClient):
        def __init__(self, error):
            super().__init__()
            self.error = error

        def patch_json(self, url, payload, headers=None):
            raise self.error

    for index, error in enumerate(
        (
            Exception("HTTP 500 from https://discord.com/api/webhooks/[redacted]: nope"),
            Exception("Request failed after 4 attempts (timed out): https://discord.com/api/webhooks/[redacted]"),
            Exception("HTTP 429 from https://discord.com/api/webhooks/[redacted]: slow down"),
        )
    ):
        state = tmp_path / f"fail-{index}.json"
        _write_tracked(state, [_record(PAID_ID, [steam], BANNER_PAID_URL)], [steam])
        client = Failing(error)
        updated = _future_steam(price="$12.99", discount_percent=78)
        code = run(["--state", str(state)], ENV, client, lambda config, client: [updated])
        assert code == 1
        loaded = load_state(state)
        assert PAID_ID in loaded.messages
        assert loaded.boards.get("paid") in {None, PAID_ID}
        assert all(
            payload["embeds"][0]["image"]["url"] != BANNER_PAID_URL
            for payload in _discord_posts(client)
        )


def test_size_limits_trim_lowest_ranked_deals_into_one_message():
    deals = [
        make_deal(
            key=f"steam-deal:{index}:1799085600",
            external_id=str(index),
            title=f"Ranked Game {index} " + ("Q" * 80),
            url=f"https://store.steampowered.com/app/{index}",
            popularity=index,
            ends_at=datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc),
        )
        for index in range(1, 40)
    ]
    payload = board_payload(deals, paid=True)
    assert len(payload["embeds"]) <= 10
    chars = 0
    description = ""
    for embed in payload["embeds"]:
        chars += len(str(embed.get("title") or ""))
        chars += len(str(embed.get("description") or ""))
        footer = embed.get("footer") or {}
        chars += len(str(footer.get("text") or ""))
        description += embed.get("description") or ""
    assert chars <= 6000
    assert "Ranked Game 1" in description
    assert "Ranked Game 39" not in description


def test_failed_lookup_is_not_treated_as_an_empty_store(monkeypatch):
    from deals_bot.collect import collect_deals
    from deals_bot.config import Config
    from deals_bot.errors import DealsError

    steam = _future_steam()
    monkeypatch.setattr("deals_bot.collect.fetch_steam_free", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_deals", lambda client, config: [steam])
    monkeypatch.setattr("deals_bot.collect.fetch_psplus", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_ps_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_epic", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_xbox_deals", lambda client, config: [])
    monkeypatch.setattr("deals_bot.collect.fetch_steam_playtests", lambda client, config: [])

    def boom(client, config):
        raise DealsError("Epic Games Store top sellers chart was missing")

    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", boom)
    failed = collect_deals(Config(), client=None)
    assert failed.failed == {"epic_deals"}
    assert [deal.title for deal in failed] == ["Cyberpunk 2077"]

    monkeypatch.setattr("deals_bot.collect.fetch_epic_deals", lambda client, config: [])
    empty = collect_deals(Config(), client=None)
    assert empty.failed == set()
    assert [deal.title for deal in empty] == ["Cyberpunk 2077"]


def test_migration_from_current_seen_state_reuses_live_messages(tmp_path):
    state = tmp_path / "seen.json"
    shutil.copy(LIVE_STATE, state)
    original = json.loads(LIVE_STATE.read_text(encoding="utf-8"))
    deals = []
    for record in original["messages"].values():
        deals.extend(deal_from_snapshot(snapshot) for snapshot in record["deals"])
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: deals) == 0
    loaded = load_state(state)
    assert loaded.boards["free"] == FREE_ID
    assert loaded.boards["paid"] == PAID_ID
    assert FREE_ID in loaded.messages
    assert PAID_ID in loaded.messages
    posted = _discord_posts(client)
    playtests_id = (original.get("boards") or {}).get("playtests")
    if playtests_id:
        assert posted == []
        assert loaded.boards["playtests"] == playtests_id
        assert playtests_id in loaded.messages
    else:
        assert posted
        assert all(
            payload["embeds"][0]["image"]["url"] == BANNER_PLAYTESTS_URL
            for payload in posted
        )
        assert loaded.boards["playtests"]
    assert client.deletes == []
    edited = {message_id for message_id, _payload in client.edits}
    allowed = {FREE_ID, PAID_ID}
    if playtests_id:
        allowed.add(playtests_id)
    assert edited <= allowed


def test_extra_tracked_copy_is_reported_and_left_in_place(tmp_path, capsys):
    state = tmp_path / "seen.json"
    steam = _future_steam()
    extra_id = "1584765736151416999"
    _write_tracked(
        state,
        [
            _record(PAID_ID, [steam], BANNER_PAID_URL),
            track_message(
                extra_id,
                [steam],
                banner_url=BANNER_PAID_URL,
                posted_at="2026-12-22T03:00:00Z",
                paid_layout=2,
            ),
        ],
        [steam],
    )
    client = CleanupClient()
    assert run(["--state", str(state)], ENV, client, lambda config, client: [steam]) == 0
    err = capsys.readouterr().err
    assert extra_id in err
    loaded = load_state(state)
    assert extra_id in loaded.messages
    assert loaded.boards["paid"] == PAID_ID
    assert extra_id not in {message_id for message_id, _payload in client.edits}
