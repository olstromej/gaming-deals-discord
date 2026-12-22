"""Seen-state dedupe, seeding, and reload."""

from deals_bot.state import load_state, save_state
from tests.conftest import make_deal


def test_unseen_mark_and_round_trip(tmp_path):
    path = tmp_path / "seen.json"
    state = load_state(path)
    assert state.seeded is False
    assert state.seen == {}

    first = make_deal(key="steam:1:80:0", title="First")
    second = make_deal(key="steam:1:90:5", title="Deeper")
    assert state.unseen([first, second]) == [first, second]
    assert state.mark([first], "2026-12-13T00:00:00Z") == 1
    assert state.mark([first], "2026-12-13T01:00:00Z") == 0
    assert state.unseen([first, second]) == [second]
    assert state.seen["steam:1:80:0"]["seen_at"] == "2026-12-13T00:00:00Z"

    state.seeded = True
    save_state(path, state)
    loaded = load_state(path)
    assert loaded.seeded is True
    assert loaded.unseen([first, second]) == [second]
    assert loaded.seen["steam:1:80:0"]["title"] == "First"
    assert not (tmp_path / "seen.json.tmp").exists()


def test_old_state_without_messages_loads(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(
        '{"version": 1, "seeded": true, "seen": {"steam:1:80:0": {"title": "First", "source": "steam", "seen_at": "2026-12-13T00:00:00Z"}}}',
        encoding="utf-8",
    )
    loaded = load_state(path)
    assert loaded.seeded is True
    assert loaded.messages == {}
    assert loaded.last_full_check is None
    assert "steam:1:80:0" in loaded.seen


def test_same_game_with_a_new_discount_is_not_the_same_key():
    sale = make_deal(key="steam:5:75:100", discount_percent=75)
    deeper = make_deal(key="steam:5:90:100", discount_percent=90, title="Same Game")
    assert sale.key != deeper.key
