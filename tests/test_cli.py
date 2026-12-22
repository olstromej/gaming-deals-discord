"""Seed, dry-run, dedupe, and Discord delivery without the network."""

import io
import json
import urllib.error

import pytest

from deals_bot.cli import run
from deals_bot.config import Config
from deals_bot.filtering import choose_alerts
from deals_bot.errors import HttpError
from deals_bot.format import BANNER_FREE_URL, BANNER_PAID_URL, store_heading
from deals_bot.http_client import HttpClient, HttpResponse
from deals_bot.state import load_state
from tests.conftest import make_deal


class FakeClient:
    def __init__(self, fail_after=None):
        self.payloads = []
        self.edits = []
        self.fail_after = fail_after
        self.pauses = []
        self.next_id = 2000000000000000001

    def post_json(self, url, payload, headers=None):
        if self.fail_after is not None and len(self.payloads) >= self.fail_after:
            raise HttpError("discord down")
        self.payloads.append(payload)
        body = json.dumps({"id": str(self.next_id)}).encode("utf-8")
        self.next_id += 1
        return HttpResponse(200, body, {})

    def patch_json(self, url, payload, headers=None):
        self.edits.append((url, payload))
        return HttpResponse(200, b"{}", {})

    def pause(self, seconds):
        self.pauses.append(seconds)


def _fetch(deals):
    def fetch(config, client):
        return list(deals)

    return fetch


def test_newer_ps_plus_posts_sort_ahead_of_older_ones():
    older = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-08",
        title="PlayStation Plus Essential — August 2026",
        url="https://blog.playstation.com/2026/07/28/older/",
        discount_percent=None,
    )
    newer = make_deal(
        kind="psplus",
        source="psplus",
        key="psplus:2026-12",
        title="PlayStation Plus Essential — December 2026",
        url="https://blog.playstation.com/2026/11/25/newer/",
        discount_percent=None,
    )
    ordered = choose_alerts([older, newer], Config())
    assert [deal.title for deal in ordered] == [
        "PlayStation Plus Essential — December 2026",
        "PlayStation Plus Essential — August 2026",
    ]


def test_seed_marks_everything_and_a_later_run_is_quiet(tmp_path, capsys):
    state = tmp_path / "seen.json"
    deals = [
        make_deal(
            kind="free_to_keep",
            key="steam:1:100:0",
            title="Kept",
            discount_percent=100,
            price="Free",
        ),
        make_deal(
            kind="psplus",
            source="psplus",
            key="psplus:2026-12",
            title="PlayStation Plus Essential — December 2026",
            discount_percent=None,
        ),
    ]
    client = FakeClient()
    assert run(["--seed", "--state", str(state)], {}, client, _fetch(deals)) == 0
    assert not client.payloads
    loaded = load_state(state)
    assert loaded.seeded is True
    assert set(loaded.seen) == {"steam:1:100:0", "psplus:2026-12"}

    env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret"}
    assert run(["--state", str(state)], env, client, _fetch(deals)) == 0
    assert client.payloads
    first_posts = list(client.payloads)
    client.payloads.clear()
    client.edits.clear()
    assert run(["--state", str(state)], env, client, _fetch(deals)) == 0
    assert client.payloads == []
    assert client.edits == []
    assert first_posts


def test_dry_run_prints_items_without_saving_or_posting(tmp_path, capsys):
    state = tmp_path / "seen.json"
    deal = make_deal(
        kind="free_to_keep",
        key="steam:9:100:0",
        title="Visible Deal",
        discount_percent=100,
        price="Free",
        url="https://store.steampowered.com/app/9",
    )
    client = FakeClient()
    assert run(["--dry-run", "--state", str(state)], {}, client, _fetch([deal])) == 0
    out = capsys.readouterr().out
    assert "Visible Deal" in out
    assert f"[banner] {BANNER_FREE_URL}" in out
    assert f"[{store_heading('Steam Free Games')}]" in out
    assert "https://store.steampowered.com/app/9" in out
    assert "Free Loot: would post" in out
    assert "has not been seeded" in out
    assert not state.exists()
    assert client.payloads == []


def test_unseeded_run_refuses_to_post(tmp_path):
    state = tmp_path / "seen.json"
    client = FakeClient()
    code = run(["--state", str(state)], {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/a/b"}, client, _fetch([make_deal()]))
    assert code == 2
    assert client.payloads == []
    assert not state.exists()


def test_seeded_run_posts_only_new_keys_and_a_deeper_discount_is_new(tmp_path):
    state = tmp_path / "seen.json"
    client = FakeClient()
    original = make_deal(key="steam:5:75:10", title="Sale", discount_percent=75)
    enabled = {"ENABLE_DEALS": "true"}
    assert run(["--seed", "--state", str(state)], enabled, client, _fetch([original])) == 0
    deeper = make_deal(key="steam:5:90:10", title="Sale", discount_percent=90, price="$2.00")
    env = {
        "ENABLE_DEALS": "true",
        "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret",
    }
    assert run(["--state", str(state), "--max-deals", "10"], env, client, _fetch([original, deeper])) == 0
    paid = next(
        payload
        for payload in client.payloads
        if payload["embeds"][0] == {"image": {"url": BANNER_PAID_URL}}
    )
    assert paid["allowed_mentions"] == {"parse": []}
    digest = paid["embeds"][1]
    assert digest["title"] == store_heading("Steam Top Deals")
    assert "[Sale](https://store.steampowered.com/app/1)" in digest["description"]
    assert "`-90%`" in digest["description"]
    assert "`-75%`" in digest["description"]
    assert "https://store.steampowered.com/app/1" in digest["description"]
    assert "secret" not in json.dumps(client.payloads)
    assert "steam:5:90:10" in load_state(state).seen
    assert load_state(state).seen["steam:5:75:10"]["seen_at"]


def test_batches_of_one_record_a_partial_send(tmp_path):
    state = tmp_path / "seen.json"
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "enable_deals": True,
                "discord": {"batch_size": 1, "pause_seconds": 0},
                "max_deals_per_platform": 5,
            }
        ),
        encoding="utf-8",
    )
    deals = [
        make_deal(kind="free_to_keep", key="steam:1:100:0", title="One", discount_percent=100, price="Free"),
        make_deal(
            kind="free_to_keep",
            source="epic",
            platform="Epic Games Store",
            key="epic:2:100:0",
            title="Two",
            discount_percent=100,
            price="Free",
            url="https://store.epicgames.com/en-US/p/two",
        ),
    ]
    client = FakeClient(fail_after=1)
    env = {"DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/123/secret"}
    assert run(["--seed", "--state", str(state), "--config", str(config_path)], {}, FakeClient(), _fetch([])) == 0
    code = run(
        ["--state", str(state), "--config", str(config_path)],
        env,
        client,
        _fetch(deals),
    )
    assert code == 1
    loaded = load_state(state)
    assert loaded.boards.get("free")
    assert "epic:2:100:0" not in loaded.seen or loaded.boards.get("paid") is None
    assert len(client.payloads) == 1
    assert client.pauses == [0]


def test_missing_webhook_does_not_mark_deals_seen(tmp_path):
    state = tmp_path / "seen.json"
    free = make_deal(
        kind="free_to_keep",
        key="steam:1:100:0",
        title="Free",
        discount_percent=100,
        price="Free",
    )
    assert run(["--seed", "--state", str(state)], {}, FakeClient(), _fetch([])) == 0
    assert run(["--state", str(state)], {}, FakeClient(), _fetch([free])) == 1
    assert load_state(state).seen == {}


def test_paid_deals_stay_off_unless_the_flag_is_on():
    paid = make_deal(title="Paid Sale")
    free = make_deal(
        kind="free_to_keep",
        key="steam:3:100:0",
        title="Free Game",
        discount_percent=100,
        price="Free",
    )
    assert [deal.title for deal in choose_alerts([paid, free], Config(enable_deals=False))] == [
        "Free Game"
    ]
    enabled = choose_alerts([paid, free], Config(enable_deals=True))
    assert {deal.title for deal in enabled} == {"Free Game", "Paid Sale"}
    assert Config().enable_deals is True


def test_enabled_deals_keep_only_the_top_scores_per_platform():
    deals = [
        make_deal(
            key=f"steam:{index}:80:0",
            title=f"Game {index}",
            percent_positive=80 + index,
            review_count=1000 + index,
        )
        for index in range(8)
    ]
    chosen = choose_alerts(deals, Config(enable_deals=True, steam_max_deals=5))
    assert [deal.title for deal in chosen] == [f"Game {index}" for index in range(7, 2, -1)]


def test_http_client_retries_429_then_reads_json():
    calls = {"n": 0}
    slept = []

    class Response:
        status = 200
        headers = {}

        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def opener(req, timeout=30):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(
                "https://example.test/deals",
                429,
                "Too Many Requests",
                {"Retry-After": "2"},
                io.BytesIO(b'{"retry_after": 2}'),
            )
        return Response()

    client = HttpClient(opener=opener, sleep=slept.append, max_attempts=3)
    assert client.get_json("https://example.test/deals") == {"ok": True}
    assert calls["n"] == 2
    assert slept == [2.0]


def test_playstation_store_403_is_retried_with_short_backoff():
    calls = {"n": 0}
    slept = []
    url = "https://web.np.playstation.com/api/graphql/v1/op?operationName=categoryGridRetrieve"

    class Response:
        status = 200
        headers = {}

        def read(self):
            return b'{"data": {"ok": true}}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def opener(req, timeout=30):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(
                url,
                403,
                "Forbidden",
                {},
                io.BytesIO(b"Access Denied"),
            )
        return Response()

    client = HttpClient(opener=opener, sleep=slept.append, max_attempts=3)
    assert client.get_json(url) == {"data": {"ok": True}}
    assert calls["n"] == 2
    assert slept == [0.5]


def test_playstation_store_403_fails_after_retries_are_exhausted():
    calls = {"n": 0}
    slept = []
    url = "https://web.np.playstation.com/api/graphql/v1/op"

    def opener(req, timeout=30):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            url,
            403,
            "Forbidden",
            {},
            io.BytesIO(b"Access Denied"),
        )

    client = HttpClient(opener=opener, sleep=slept.append, max_attempts=3)
    with pytest.raises(HttpError, match="HTTP 403"):
        client.get_json(url)
    assert calls["n"] == 3
    assert slept == [0.5, 1.0]


def test_non_playstation_403_is_not_retried():
    calls = {"n": 0}
    slept = []

    def opener(req, timeout=30):
        calls["n"] += 1
        raise urllib.error.HTTPError(
            "https://discord.com/api/webhooks/1/secret",
            403,
            "Forbidden",
            {},
            io.BytesIO(b"Missing Access"),
        )

    client = HttpClient(opener=opener, sleep=slept.append, max_attempts=3)
    with pytest.raises(HttpError, match="HTTP 403"):
        client.get_json("https://discord.com/api/webhooks/1/secret")
    assert calls["n"] == 1
    assert slept == []


def test_dotenv_does_not_override_existing_variables(tmp_path, monkeypatch):
    from deals_bot.config import load_dotenv

    env_file = tmp_path / ".env"
    env_file.write_text('DISCORD_WEBHOOK_URL="https://example.invalid/hook"\nNEW_FLAG=yes\n', encoding="utf-8")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "already-set")
    monkeypatch.delenv("NEW_FLAG", raising=False)
    load_dotenv(env_file)
    assert __import__("os").environ["DISCORD_WEBHOOK_URL"] == "already-set"
    assert __import__("os").environ["NEW_FLAG"] == "yes"
    monkeypatch.delenv("NEW_FLAG", raising=False)
