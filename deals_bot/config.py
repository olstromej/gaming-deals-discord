"""Load config.json and let environment variables and flags override it."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from deals_bot.errors import DealsError
from deals_bot.prices import dollars_to_cents, review_score_floor

DEFAULT_PS_CATEGORY = "3f772501-f6f8-49b7-abac-874a88ca4897"
DEFAULT_PS_HASH = "4e41660b6732f35c99fc5541926b7502a09557924e8c2cfebd1beb1a5c8c8f81"
DEFAULT_PS_FEED = "https://blog.playstation.com/category/ps-plus/feed/"
DEFAULT_CLASSIFICATIONS = ("FULL_GAME", "GAME_BUNDLE", "PREMIUM_EDITION")


@dataclass(frozen=True)
class Config:
    enable_deals: bool = True
    min_discount_percent: int = 75
    min_original_price_cents: int = 1999
    max_deals_per_platform: int = 5
    min_steam_review_score: int = 8
    min_steam_review_count: int = 1000
    steam_min_discount_percent: int = 40
    steam_topseller_rows: int = 200
    steam_min_original_price_cents: int = 1000
    steam_min_percent_positive: int = 80
    steam_max_deals: int = 5
    steam_max_playtests: int = 8
    ps_max_deals: int = 3
    epic_max_deals: int = 3
    epic_min_discount_percent: int = 40
    epic_min_original_price_cents: int = 1000
    epic_max_topseller_rank: int = 100
    xbox_max_deals: int = 3
    xbox_min_discount_percent: int = 40
    xbox_min_original_price_cents: int = 1000
    min_metacritic: int = 75
    ps_max_bestseller_rank: int = 200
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


def _as_bool(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
    raise DealsError(f"{name} must be true or false")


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
    max_deals: int | None = None,
    min_price: float | None = None,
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
    epic = data.get("epic") or {}
    xbox = data.get("xbox") or {}
    discord = data.get("discord") or {}
    if (
        not isinstance(steam, dict)
        or not isinstance(playstation, dict)
        or not isinstance(epic, dict)
        or not isinstance(xbox, dict)
        or not isinstance(discord, dict)
    ):
        raise DealsError("steam, playstation, epic, xbox, and discord config values must be objects")

    enable_deals = _as_bool(data.get("enable_deals", True), "enable_deals")
    if "ENABLE_DEALS" in env:
        enable_deals = _as_bool(env.get("ENABLE_DEALS", ""), "ENABLE_DEALS")

    minimum = _require_int(data.get("min_discount_percent", 75), "min_discount_percent")
    if env.get("MIN_DISCOUNT_PERCENT"):
        minimum = _require_int(env["MIN_DISCOUNT_PERCENT"], "MIN_DISCOUNT_PERCENT")
    if min_discount is not None:
        minimum = min_discount
    if minimum < 1 or minimum > 100:
        raise DealsError("min_discount_percent must be from 1 to 100")

    price_cents = dollars_to_cents(data.get("min_original_price", 19.99), "min_original_price")
    if env.get("MIN_ORIGINAL_PRICE"):
        price_cents = dollars_to_cents(env["MIN_ORIGINAL_PRICE"], "MIN_ORIGINAL_PRICE")
    if min_price is not None:
        price_cents = dollars_to_cents(min_price, "--min-price")

    cap = _require_int(data.get("max_deals_per_platform", 5), "max_deals_per_platform")
    if env.get("MAX_DEALS_PER_PLATFORM"):
        cap = _require_int(env["MAX_DEALS_PER_PLATFORM"], "MAX_DEALS_PER_PLATFORM")
    if max_deals is not None:
        cap = max_deals
    if cap < 0:
        raise DealsError("max_deals_per_platform cannot be negative")

    review_floor = review_score_floor(steam.get("min_review_score", "very_positive"))
    if env.get("MIN_STEAM_REVIEW_SCORE"):
        review_floor = review_score_floor(env["MIN_STEAM_REVIEW_SCORE"])

    review_count = _require_int(steam.get("min_review_count", 1000), "steam.min_review_count")
    if env.get("MIN_STEAM_REVIEW_COUNT"):
        review_count = _require_int(env["MIN_STEAM_REVIEW_COUNT"], "MIN_STEAM_REVIEW_COUNT")
    if review_count < 0:
        raise DealsError("steam.min_review_count cannot be negative")

    steam_discount = _require_int(steam.get("min_discount_percent", 40), "steam.min_discount_percent")
    if env.get("STEAM_MIN_DISCOUNT_PERCENT"):
        steam_discount = _require_int(env["STEAM_MIN_DISCOUNT_PERCENT"], "STEAM_MIN_DISCOUNT_PERCENT")
    if min_discount is not None:
        steam_discount = min_discount
    if steam_discount < 1 or steam_discount > 100:
        raise DealsError("steam.min_discount_percent must be from 1 to 100")

    steam_price = dollars_to_cents(steam.get("min_original_price", 10), "steam.min_original_price")
    if env.get("STEAM_MIN_ORIGINAL_PRICE"):
        steam_price = dollars_to_cents(env["STEAM_MIN_ORIGINAL_PRICE"], "STEAM_MIN_ORIGINAL_PRICE")
    if min_price is not None:
        steam_price = dollars_to_cents(min_price, "--min-price")

    steam_positive = _require_int(steam.get("min_percent_positive", 80), "steam.min_percent_positive")
    if env.get("STEAM_MIN_PERCENT_POSITIVE"):
        steam_positive = _require_int(env["STEAM_MIN_PERCENT_POSITIVE"], "STEAM_MIN_PERCENT_POSITIVE")
    if steam_positive < 0 or steam_positive > 100:
        raise DealsError("steam.min_percent_positive must be from 0 to 100")

    steam_cap = _require_int(steam.get("max_deals", 5), "steam.max_deals")
    if env.get("STEAM_MAX_DEALS"):
        steam_cap = _require_int(env["STEAM_MAX_DEALS"], "STEAM_MAX_DEALS")
    if max_deals is not None:
        steam_cap = max_deals
    if steam_cap < 0:
        raise DealsError("steam.max_deals cannot be negative")

    playtest_cap = _require_int(steam.get("max_playtests", 8), "steam.max_playtests")
    if env.get("STEAM_MAX_PLAYTESTS"):
        playtest_cap = _require_int(env["STEAM_MAX_PLAYTESTS"], "STEAM_MAX_PLAYTESTS")
    if playtest_cap < 0:
        raise DealsError("steam.max_playtests cannot be negative")

    topseller_rows = _require_int(steam.get("topseller_rows", 200), "steam.topseller_rows")
    if env.get("STEAM_TOPSELLER_ROWS"):
        topseller_rows = _require_int(env["STEAM_TOPSELLER_ROWS"], "STEAM_TOPSELLER_ROWS")
    if topseller_rows < 1 or topseller_rows > 1000:
        raise DealsError("steam.topseller_rows must be from 1 to 1000")

    ps_cap = _require_int(playstation.get("max_deals", 3), "playstation.max_deals")
    if env.get("PS_MAX_DEALS"):
        ps_cap = _require_int(env["PS_MAX_DEALS"], "PS_MAX_DEALS")
    if ps_cap < 0:
        raise DealsError("playstation.max_deals cannot be negative")

    epic_cap = _require_int(epic.get("max_deals", 3), "epic.max_deals")
    if env.get("EPIC_MAX_DEALS"):
        epic_cap = _require_int(env["EPIC_MAX_DEALS"], "EPIC_MAX_DEALS")
    if epic_cap < 0:
        raise DealsError("epic.max_deals cannot be negative")

    epic_discount = _require_int(epic.get("min_discount_percent", 40), "epic.min_discount_percent")
    if env.get("EPIC_MIN_DISCOUNT_PERCENT"):
        epic_discount = _require_int(env["EPIC_MIN_DISCOUNT_PERCENT"], "EPIC_MIN_DISCOUNT_PERCENT")
    if epic_discount < 1 or epic_discount > 99:
        raise DealsError("epic.min_discount_percent must be from 1 to 99")

    epic_price = dollars_to_cents(epic.get("min_original_price", 10), "epic.min_original_price")
    if env.get("EPIC_MIN_ORIGINAL_PRICE"):
        epic_price = dollars_to_cents(env["EPIC_MIN_ORIGINAL_PRICE"], "EPIC_MIN_ORIGINAL_PRICE")

    epic_rank = _require_int(epic.get("max_topseller_rank", 100), "epic.max_topseller_rank")
    if env.get("EPIC_MAX_TOPSELLER_RANK"):
        epic_rank = _require_int(env["EPIC_MAX_TOPSELLER_RANK"], "EPIC_MAX_TOPSELLER_RANK")
    if epic_rank < 0:
        raise DealsError("epic.max_topseller_rank cannot be negative")

    xbox_cap = _require_int(xbox.get("max_deals", 3), "xbox.max_deals")
    if env.get("XBOX_MAX_DEALS"):
        xbox_cap = _require_int(env["XBOX_MAX_DEALS"], "XBOX_MAX_DEALS")
    if xbox_cap < 0:
        raise DealsError("xbox.max_deals cannot be negative")

    xbox_discount = _require_int(xbox.get("min_discount_percent", 40), "xbox.min_discount_percent")
    if env.get("XBOX_MIN_DISCOUNT_PERCENT"):
        xbox_discount = _require_int(env["XBOX_MIN_DISCOUNT_PERCENT"], "XBOX_MIN_DISCOUNT_PERCENT")
    if xbox_discount < 1 or xbox_discount > 99:
        raise DealsError("xbox.min_discount_percent must be from 1 to 99")

    xbox_price = dollars_to_cents(xbox.get("min_original_price", 10), "xbox.min_original_price")
    if env.get("XBOX_MIN_ORIGINAL_PRICE"):
        xbox_price = dollars_to_cents(env["XBOX_MIN_ORIGINAL_PRICE"], "XBOX_MIN_ORIGINAL_PRICE")

    metacritic = _require_int(data.get("min_metacritic", 75), "min_metacritic")
    if env.get("MIN_METACRITIC"):
        metacritic = _require_int(env["MIN_METACRITIC"], "MIN_METACRITIC")
    if metacritic < 0 or metacritic > 100:
        raise DealsError("min_metacritic must be from 0 to 100")

    bestseller_rank = _require_int(
        playstation.get("max_bestseller_rank", 200),
        "playstation.max_bestseller_rank",
    )
    if env.get("PS_MAX_BESTSELLER_RANK"):
        bestseller_rank = _require_int(env["PS_MAX_BESTSELLER_RANK"], "PS_MAX_BESTSELLER_RANK")
    if bestseller_rank < 0:
        raise DealsError("playstation.max_bestseller_rank cannot be negative")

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
        enable_deals=enable_deals,
        min_discount_percent=minimum,
        min_original_price_cents=price_cents,
        max_deals_per_platform=cap,
        min_steam_review_score=review_floor,
        min_steam_review_count=review_count,
        steam_min_discount_percent=steam_discount,
        steam_topseller_rows=topseller_rows,
        steam_min_original_price_cents=steam_price,
        steam_min_percent_positive=steam_positive,
        steam_max_deals=steam_cap,
        steam_max_playtests=playtest_cap,
        ps_max_deals=ps_cap,
        epic_max_deals=epic_cap,
        epic_min_discount_percent=epic_discount,
        epic_min_original_price_cents=epic_price,
        epic_max_topseller_rank=epic_rank,
        xbox_max_deals=xbox_cap,
        xbox_min_discount_percent=xbox_discount,
        xbox_min_original_price_cents=xbox_price,
        min_metacritic=metacritic,
        ps_max_bestseller_rank=bestseller_rank,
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
