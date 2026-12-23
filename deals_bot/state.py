"""Remember which deals have already been alerted."""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from deals_bot.errors import DealsError
from deals_bot.models import Deal


@dataclass
class State:
    seeded: bool
    seen: dict[str, dict[str, str]]
    last_deals_post: datetime | None = None
    last_full_check: datetime | None = None
    messages: dict[str, dict] = field(default_factory=dict)
    boards: dict[str, str] = field(default_factory=dict)

    def unseen(self, deals: list[Deal]) -> list[Deal]:
        return [deal for deal in deals if deal.key not in self.seen]

    def mark(self, deals: list[Deal], seen_at: str) -> int:
        added = 0
        for deal in deals:
            if deal.key in self.seen:
                continue
            self.seen[deal.key] = {
                "title": deal.title,
                "source": deal.source,
                "seen_at": seen_at,
            }
            added += 1
        return added


def _parse_time(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _format_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state(path: Path) -> State:
    if not path.exists():
        return State(seeded=False, seen={})
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DealsError(f"State file is not valid JSON: {path}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("seen", {}), dict):
        raise DealsError(f"State file has an unexpected shape: {path}")
    version = data.get("version", 1)
    if version != 1:
        raise DealsError(f"Unsupported state version {version} in {path}")
    seen: dict[str, dict[str, str]] = {}
    for key, value in data.get("seen", {}).items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise DealsError(f"State file has an unexpected shape: {path}")
        seen[key] = {
            "title": str(value.get("title") or ""),
            "source": str(value.get("source") or ""),
            "seen_at": str(value.get("seen_at") or ""),
        }
    messages = _load_messages(data.get("messages"), path)
    boards = _load_boards(data.get("boards"), path)
    return State(
        seeded=bool(data.get("seeded", False)),
        seen=seen,
        last_deals_post=_parse_time(data.get("last_deals_post")),
        last_full_check=_parse_time(data.get("last_full_check")),
        messages=messages,
        boards=boards,
    )


def _load_messages(raw: object, path: Path) -> dict[str, dict]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise DealsError(f"State file has an unexpected shape: {path}")
    messages: dict[str, dict] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise DealsError(f"State file has an unexpected shape: {path}")
        deals = value.get("deals") or []
        if not isinstance(deals, list):
            raise DealsError(f"State file has an unexpected shape: {path}")
        record = {
            "id": str(value.get("id") or key),
            "posted_at": str(value.get("posted_at") or ""),
            "banner_url": value.get("banner_url") or None,
            "deals": [deal for deal in deals if isinstance(deal, dict)],
        }
        if "paid_layout" in value:
            record["paid_layout"] = value.get("paid_layout")
        messages[key] = record
    return messages


def _load_boards(raw: object, path: Path) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise DealsError(f"State file has an unexpected shape: {path}")
    boards: dict[str, str] = {}
    for key, value in raw.items():
        if key not in {"free", "paid", "playtests"}:
            continue
        message_id = str(value or "").strip()
        if message_id:
            boards[str(key)] = message_id
    return boards


def save_state(path: Path, state: State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "seeded": state.seeded,
        "last_full_check": _format_time(state.last_full_check),
        "seen": {key: state.seen[key] for key in sorted(state.seen)},
        "messages": {key: state.messages[key] for key in sorted(state.messages)},
        "boards": {key: state.boards[key] for key in sorted(state.boards)},
    }
    text = json.dumps(payload, indent=2) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
