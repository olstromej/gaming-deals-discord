"""Remember which deals have already been alerted."""

import json
from dataclasses import dataclass
from pathlib import Path

from deals_bot.errors import DealsError
from deals_bot.models import Deal


@dataclass
class State:
    seeded: bool
    seen: dict[str, dict[str, str]]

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
    return State(seeded=bool(data.get("seeded", False)), seen=seen)


def save_state(path: Path, state: State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "seeded": state.seeded,
        "seen": {key: state.seen[key] for key in sorted(state.seen)},
    }
    text = json.dumps(payload, indent=2) + "\n"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
