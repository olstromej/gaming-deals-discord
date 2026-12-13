"""Load config.json and let environment variables and flags override it."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from deals_bot.errors import DealsError

DEFAULT_PS_CATEGORY = "3f772501-f6f8-49b7-abac-874a88ca4897"
DEFAULT_PS_HASH = "4e41660b6732f35c99fc5541926b7502a09557924e8c2cfebd1beb1a5c8c8f81"
DEFAULT_PS_FEED = "https://blog.playstation.com/category/ps-plus/feed/"
DEFAULT_CLASSIFICATIONS = ("FULL_GAME", "GAME_BUNDLE", "PREMIUM_EDITION")


@dataclass(frozen=True)
class Config:
    min_discount_percent: int = 75
    max_posts_per_run: int = 0
    state_path: str = "state/seen.json"
    request_pause_seconds: float = 0.2
    discord_batch_size: int = 10
    discord_pause_seconds: float = 2.0
    steam_country: str = "US"
    steam_language: str = "english"
    steam_page_size: int = 100
    ps_locale: str = "en-us"
    ps_deals_category_id: str = DEFAULT_PS_CATEGORY
    ps_graphql_sha256: str = DEFAULT_PS_HASH
    ps_feed_url: str = DEFAULT_PS_FEED
    ps_page_size: int = 100
    ps5_only: bool = True
    ps_classifications: tuple[str, ...] = DEFAULT_CLASSIFICATIONS


def load_dotenv(path: Path) -> None:
    """Set variables from a local .env file without overriding the environment."""

    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _require_int(value: object, name: str) -> int:
    try:
        if isinstance(value, bool) or value is None:
            raise ValueError
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise DealsError(f"{name} must be an integer") from exc


def _require_float(value: object, name: str) -> float:
    try:
        if isinstance(value, bool) or value is None:
            raise ValueError
        return float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise DealsError(f"{name} must be a number") from exc


def load_config(
    path: Path | None,
    env: dict[str, str],
    *,
    min_discount: int | None = None,
    max_posts: int | None = None,
    state_path: str | None = None,
) -> Config:
    """Build a Config from a JSON file, then env vars, then CLI flags."""

    data: dict = {}
    config_path = path
    if config_path is None and env.get("DEALS_CONFIG"):
        config_path = Path(env["DEALS_CONFIG"])
    elif config_path is None and Path("config.json").is_file():
        config_path = Path("config.json")
    if config_path is not None:
        if not config_path.is_file():
            raise DealsError(f"Config file not found: {config_path}")
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise DealsError(f"Config file is not valid JSON: {config_path}") from exc
        if not isinstance(loaded, dict):
            raise DealsError(f"Config file must be a JSON object: {config_path}")
        data = loaded

    steam = data.get("steam") or {}
    playstation = data.get("playstation") or {}
    discord = data.get("discord") or {}
    if not isinstance(steam, dict) or not isinstance(playstation, dict) or not isinstance(discord, dict):
        raise DealsError("steam, playstation, and discord config values must be objects")

    minimum = _require_int(data.get("min_discount_percent", 75), "min_discount_percent")
    if env.get("MIN_DISCOUNT_PERCENT"):
        minimum = _require_int(env["MIN_DISCOUNT_PERCENT"], "MIN_DISCOUNT_PERCENT")
    if min_discount is not None:
        minimum = min_discount
    if minimum < 1 or minimum > 100:
        raise DealsError("min_discount_percent must be from 1 to 100")

    cap = _require_int(data.get("max_posts_per_run", 0), "max_posts_per_run")
    if env.get("MAX_POSTS_PER_RUN"):
        cap = _require_int(env["MAX_POSTS_PER_RUN"], "MAX_POSTS_PER_RUN")
    if max_posts is not None:
        cap = max_posts
    if cap < 0:
        raise DealsError("max_posts_per_run cannot be negative")

    state = str(data.get("state_path") or "state/seen.json")
    if env.get("STATE_PATH"):
        state = env["STATE_PATH"].strip()
    if state_path:
        state = state_path

    classifications = playstation.get("classifications", list(DEFAULT_CLASSIFICATIONS))
    if not isinstance(classifications, list) or not all(isinstance(item, str) and item for item in classifications):
        raise DealsError("playstation.classifications must be a list of strings")

    sha = str(playstation.get("graphql_sha256") or DEFAULT_PS_HASH)
    if len(sha) != 64 or any(char not in "0123456789abcdefABCDEF" for char in sha):
        raise DealsError("playstation.graphql_sha256 must be 64 hex characters")

    country = str(steam.get("country") or "US").upper()
    if len(country) != 2 or not country.isalpha():
        raise DealsError("steam.country must be a two-letter country code")

    locale = str(playstation.get("locale") or "en-us").lower()
    if len(locale) != 5 or locale[2] != "-" or not locale.replace("-", "").isalpha():
        raise DealsError("playstation.locale must look like en-us")

    ps5_only = playstation.get("ps5_only", True)
    if not isinstance(ps5_only, bool):
        raise DealsError("playstation.ps5_only must be true or false")

    page_size = _require_int(steam.get("page_size", 100), "steam.page_size")
    ps_page_size = _require_int(playstation.get("page_size", 100), "playstation.page_size")
    if not 1 <= page_size <= 100 or not 1 <= ps_page_size <= 100:
        raise DealsError("page_size must be from 1 to 100")

    batch = _require_int(discord.get("batch_size", 10), "discord.batch_size")
    if not 1 <= batch <= 10:
        raise DealsError("discord.batch_size must be from 1 to 10")

    return Config(
        min_discount_percent=minimum,
        max_posts_per_run=cap,
        state_path=state,
        request_pause_seconds=max(0.0, _require_float(data.get("request_pause_seconds", 0.2), "request_pause_seconds")),
        discord_batch_size=batch,
        discord_pause_seconds=max(0.0, _require_float(discord.get("pause_seconds", 2), "discord.pause_seconds")),
        steam_country=country,
        steam_language=str(steam.get("language") or "english"),
        steam_page_size=page_size,
        ps_locale=locale,
        ps_deals_category_id=str(playstation.get("deals_category_id") or DEFAULT_PS_CATEGORY),
        ps_graphql_sha256=sha,
        ps_feed_url=str(playstation.get("feed_url") or DEFAULT_PS_FEED),
        ps_page_size=ps_page_size,
        ps5_only=ps5_only,
        ps_classifications=tuple(classifications),
    )
