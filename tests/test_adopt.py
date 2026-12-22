"""Adopt existing Discord messages without editing or reposting them."""

import json

import pytest

from deals_bot.cli import run
from deals_bot.errors import DealsError, HttpError
from deals_bot.format import alert_batches
from deals_bot.http_client import HttpResponse
from deals_bot.state import load_state
from tests.conftest import make_deal
from tests.test_cleanup import (
    ENV,
    FREE_ID,
    PAID_ID,
    WEBHOOK,
    _epic,
    _epic_free,
    _ps,
    _psplus,
    _steam,
)

class AdoptClient:
    def __init__(self, messages):
        self.messages = messages
        self.payloads = []
        self.edits = []
        self.deletes = []
        self.gets = []

    def pause(self, seconds):
        return None

    def post_json(self, url, payload, headers=None):
        self.payloads.append(payload)
        raise AssertionError("adopt must not post")

    def patch_json(self, url, payload, headers=None):
        self.edits.append(payload)
        raise AssertionError("adopt must not edit")

    def delete(self, url, headers=None):
        self.deletes.append(url)
        raise AssertionError("adopt must not delete")

    def get_json(self, url, headers=None):
        self.gets.append(url)
        message_id = url.rstrip("/").rsplit("/", 1)[-1]
        if message_id not in self.messages:
            raise HttpError("HTTP 404 from https://discord.com/api/webhooks/[redacted]: Unknown Message")
        return self.messages[message_id]


def _payload_for(deals):
    payload, chunk = alert_batches(deals, 10)[0]
    return {"id": "x", "embeds": payload["embeds"], "timestamp": "2026-12-22T02:53:14.000000+00:00"}


def _write_seen(path, deals):
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "seeded": True,
                "seen": {
                    deal.key: {
                        "title": deal.title,
                        "source": deal.source,
                        "seen_at": "2026-12-22T02:53:14Z",
                    }
                    for deal in deals
                },
            }
        ),
        encoding="utf-8",
    )


def test_adopt_matches_live_posts_and_is_safe_to_run_twice(tmp_path, capsys):
    state = tmp_path / "seen.json"
    free = [_psplus(), _epic_free()]
    paid = [
        _steam(),
        _steam(
            key="steam-deal:1174180:1799085600",
            external_id="1174180",
            title="Red Dead Redemption 2",
            url="https://store.steampowered.com/app/1174180",
        ),
        _ps(),
        _epic(),
    ]
    _write_seen(state, free + paid)
    client = AdoptClient(
        {
            FREE_ID: _payload_for(free),
            PAID_ID: _payload_for(paid),
        }
    )
    ids = f"{FREE_ID},{PAID_ID}"
    assert run(["--adopt", ids, "--state", str(state)], ENV, client, lambda config, client: []) == 0
    loaded = load_state(state)
    assert set(loaded.messages) == {FREE_ID, PAID_ID}
    assert [deal["title"] for deal in loaded.messages[FREE_ID]["deals"]] == [
        "PlayStation Plus Essential — December 2026",
        "Demonic Mahjong",
    ]
    assert "Cyberpunk 2077" in [deal["title"] for deal in loaded.messages[PAID_ID]["deals"]]
    assert client.payloads == []
    assert client.edits == []
    before = state.read_text(encoding="utf-8")
    assert run(["--adopt", ids, "--state", str(state)], ENV, client, lambda config, client: []) == 0
    assert "already tracked" in capsys.readouterr().out
    assert state.read_text(encoding="utf-8") == before
    assert client.payloads == []


def test_adopt_fails_clearly_when_a_deal_cannot_be_matched(tmp_path):
    state = tmp_path / "seen.json"
    known = _steam()
    unknown = _steam(
        key="steam-deal:999:1",
        external_id="999",
        title="Unknown Game",
        url="https://store.steampowered.com/app/999",
    )
    _write_seen(state, [known])
    client = AdoptClient({PAID_ID: _payload_for([unknown])})
    with pytest.raises(DealsError, match="Could not match"):
        run(["--adopt", PAID_ID, "--state", str(state)], ENV, client, lambda config, client: [])
    assert load_state(state).messages == {}


def test_adopt_rejects_invalid_message_ids(tmp_path):
    state = tmp_path / "seen.json"
    _write_seen(state, [_steam()])
    client = AdoptClient({})
    with pytest.raises(DealsError, match="snowflake"):
        run(["--adopt", "not-an-id", "--state", str(state)], ENV, client, lambda config, client: [])
    with pytest.raises(DealsError, match="snowflake"):
        run(
            ["--adopt", WEBHOOK, "--state", str(state)],
            ENV,
            client,
            lambda config, client: [],
        )
    assert client.gets == []
    assert not state.exists() or load_state(state).messages == {}
