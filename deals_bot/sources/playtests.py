"""Currently open Steam playtests from public Steam and steamplaytests.com endpoints."""

from __future__ import annotations

import html
import json
import re
import sys
import unicodedata
import urllib.parse
from datetime import datetime, timezone

from deals_bot.config import Config
from deals_bot.errors import DealsError
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.schedule import format_sale_end_eastern
from deals_bot.sources.steam import clean_title

PLAYTESTS_LIST_URL = "https://steamplaytests.com/api/playtests"
STEAM_SEARCH_URL = "https://store.steampowered.com/search/results/"
STEAM_GETITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
STEAM_STORE_URL = "https://store.steampowered.com/app/{appid}/"
PLAYTEST_CATEGORY = "989"
JOIN_PLAYTEST = "Join the Playtest"
REQUEST_ACCESS = "Request Access"
NO_END_DATE = "No end date posted"
GETITEMS_BATCH = 20
SEARCH_PAGE = 50
WISHLIST_ROWS = 100
COMING_SOON_ROWS = 50
FALLBACK_PAGES = 4
SOURCE_RANK_OFFSET = {
    "wishlist": 0,
    "comingsoon": 1000,
    "steamplaytests": 2000,
}

STEAM_PAGE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": (
        "birthtime=568022401; lastagecheckage=1-Jan-1988; "
        "wants_mature_content=1; mature_content=1"
    ),
}

_APPID = re.compile(r'data-ds-appid="(\d+)"')
_TITLE = re.compile(r'<span class="title">(.*?)</span>', re.DOTALL)
_PLAYTESTS_JSON = re.compile(r'"playtests"\s*:\s*(\[[^\]]*\])')
_STORE_COMING_SOON = re.compile(r'"is_coming_soon"\s*:\s*(null|true|false|1|0)', re.IGNORECASE)
_STORE_EARLY_ACCESS = re.compile(r'"is_early_access"\s*:\s*(null|true|false|1|0)', re.IGNORECASE)
_JOIN_BUTTON = re.compile(r"<span>\s*Join the Playtest\s*</span>", re.IGNORECASE)
_REQUEST_BUTTON = re.compile(
    r"<span>\s*Request Access\s*</span>|RequestPlaytestAccess\s*\(",
    re.IGNORECASE,
)
_END_PATTERNS = (
    re.compile(
        r"(?:playtest|beta)\s+(?:ends|closes|available until|until)\s+"
        r"(?P<mon>[A-Za-z]{3,9})\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2})"
        r"(?:\s+(?:at\s+)?(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>AM|PM))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:ends|closes)\s+(?P<mon>[A-Za-z]{3,9})\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2})"
        r"(?:\s+(?:at\s+)?(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>AM|PM))?",
        re.IGNORECASE,
    ),
)
_PLACEHOLDER = re.compile(
    r"^(?:test(?:\s+game)?|sample|placeholder|untitled|asdf+|playtest|coming soon)$",
    re.IGNORECASE,
)
_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_ADULT_MARKERS = ("adult only sexual content",)


def steam_playtest_search_url(
    config: Config,
    start: int,
    count: int,
    filter_name: str,
) -> str:
    """Public Steam search limited to the Playtests category."""

    params = {
        "query": "",
        "start": str(start),
        "count": str(count),
        "infinite": "1",
        "cc": config.steam_country,
        "l": config.steam_language,
        "category1": PLAYTEST_CATEGORY,
        "filter": filter_name,
    }
    return STEAM_SEARCH_URL + "?" + urllib.parse.urlencode(params)


def steam_store_url(appid: str) -> str:
    return STEAM_STORE_URL.format(appid=appid) + "?cc=us&l=english"


def getitems_url(appids: list[str], config: Config) -> str:
    payload = {
        "ids": [{"appid": int(appid)} for appid in appids],
        "context": {
            "language": config.steam_language,
            "country_code": config.steam_country,
            "steam_realm": 1,
        },
        "data_request": {
            "include_basic_info": True,
            "include_release": True,
            "include_reviews": True,
        },
    }
    encoded = urllib.parse.quote(json.dumps(payload, separators=(",", ":")))
    return STEAM_GETITEMS_URL + "?input_json=" + encoded


def playtests_fallback_url(offset: int) -> str:
    params = {"access": "open", "offset": str(offset)}
    return PLAYTESTS_LIST_URL + "?" + urllib.parse.urlencode(params)


def parse_playtest_search_html(raw_html: str) -> list[tuple[str, str]]:
    """Return (appid, title) rows from one Steam search page, in chart order."""

    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    appids = _APPID.findall(raw_html or "")
    titles = [clean_title(html.unescape(title)) for title in _TITLE.findall(raw_html or "")]
    for appid, title in zip(appids, titles):
        if not appid or appid in seen or not title:
            continue
        seen.add(appid)
        rows.append((appid, title))
    return rows


def parse_playtests_api(payload: object) -> list[dict]:
    """Read steamplaytests.com's public open-playtest list."""

    if not isinstance(payload, dict):
        raise DealsError("steamplaytests.com did not return a playtest list")
    items = payload.get("items")
    if not isinstance(items, list):
        raise DealsError("steamplaytests.com playtest list was missing items")
    parsed = []
    for item in items:
        if not isinstance(item, dict):
            continue
        parent = item.get("parentId") or item.get("parent_id")
        name = clean_title(str(item.get("name") or ""))
        if parent is None or not name:
            continue
        parsed.append(
            {
                "appid": str(parent),
                "title": name,
                "instant": bool(item.get("isOpen")),
                "adult": bool(item.get("adult")),
                "release": clean_title(str(item.get("release") or "")),
                "tags": [str(tag) for tag in (item.get("tags") or []) if tag],
                "playtest_appid": str(item.get("id") or ""),
            }
        )
    return parsed


def _unescape_store_html(raw_html: str) -> str:
    return html.unescape(raw_html or "")


def parse_store_playtests(raw_html: str) -> list[dict]:
    """Read the structured playtests list from a Steam store page."""

    text = _unescape_store_html(raw_html)
    found: list[dict] = []
    for match in _PLAYTESTS_JSON.finditer(text):
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, list):
            continue
        for item in payload:
            if isinstance(item, dict) and item.get("appid") is not None:
                found.append(item)
        if found:
            break
    return found


def store_playtest_is_open(raw_html: str) -> bool:
    """True only when the store page currently marks a playtest as open."""

    for item in parse_store_playtests(raw_html):
        if item.get("is_open") in (1, True, "1"):
            return True
    return False


def parse_access_type(raw_html: str) -> str | None:
    """Join the Playtest is instant access. Request Access needs developer approval."""

    text = raw_html or ""
    if _JOIN_BUTTON.search(text):
        return JOIN_PLAYTEST
    if _REQUEST_BUTTON.search(text) and (
        "Playtest" in text or "playtest" in text or "Request Access" in text
    ):
        return REQUEST_ACCESS
    return None


def parse_playtest_end(raw_html: str) -> datetime | None:
    """Return an official playtest end when the store page actually posts one."""

    text = re.sub(r"<[^>]+>", " ", _unescape_store_html(raw_html))
    text = re.sub(r"\s+", " ", text)
    for pattern in _END_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        month = _MONTHS.get(match.group("mon").casefold())
        if month is None:
            continue
        hour = 23
        minute = 59
        if match.group("hour") and match.group("minute") and match.group("ampm"):
            hour = int(match.group("hour"))
            minute = int(match.group("minute"))
            ampm = match.group("ampm").upper()
            if ampm == "PM" and hour != 12:
                hour += 12
            if ampm == "AM" and hour == 12:
                hour = 0
        try:
            from zoneinfo import ZoneInfo

            local = datetime(
                int(match.group("year")),
                month,
                int(match.group("day")),
                hour,
                minute,
                tzinfo=ZoneInfo("America/New_York"),
            )
        except ValueError:
            continue
        return local.astimezone(timezone.utc)
    return None


def playtest_is_open_flag(value: object) -> bool:
    return value in (1, True, "1")


def steam_flag_is_true(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true"}
    return value in (1, True)


def _release_block(item: dict | None) -> dict:
    if not isinstance(item, dict):
        return {}
    release = item.get("release")
    return release if isinstance(release, dict) else {}


def getitems_is_coming_soon(item: dict | None) -> bool:
    """True when Steam still lists the parent game as unreleased."""

    if not isinstance(item, dict):
        return False
    release = _release_block(item)
    return steam_flag_is_true(item.get("is_coming_soon")) or steam_flag_is_true(
        release.get("is_coming_soon")
    )


def getitems_is_early_access(item: dict | None) -> bool:
    """Early Access is a released state, even when Steam also says coming soon."""

    if not isinstance(item, dict):
        return False
    release = _release_block(item)
    return steam_flag_is_true(item.get("is_early_access")) or steam_flag_is_true(
        release.get("is_early_access")
    )


def getitems_is_unreleased(item: dict | None) -> bool:
    """Allow only genuinely unreleased parent games onto the playtests board."""

    if getitems_is_early_access(item):
        return False
    return getitems_is_coming_soon(item)


def store_game_is_unreleased(raw_html: str) -> bool | None:
    """Read the parent game's release flags from a Steam store page.

    True means Steam still marks the game coming soon. False means it is
    already released, including Early Access. None means the page did not
    include those structured flags.
    """

    text = _unescape_store_html(raw_html)
    early = _STORE_EARLY_ACCESS.search(text)
    if early and steam_flag_is_true(early.group(1)):
        return False
    coming = _STORE_COMING_SOON.search(text)
    if coming:
        return steam_flag_is_true(coming.group(1))
    if "game_area_comingsoon" in text:
        return True
    return None


def getitems_open_playtests(item: dict) -> list[dict]:
    related = item.get("related_items") if isinstance(item, dict) else None
    playtests = related.get("playtests") if isinstance(related, dict) else None
    if not isinstance(playtests, list):
        return []
    return [
        entry
        for entry in playtests
        if isinstance(entry, dict) and playtest_is_open_flag(entry.get("is_open"))
    ]


def is_placeholder_title(title: str) -> bool:
    text = clean_title(title)
    if len(text) < 2:
        return True
    return bool(_PLACEHOLDER.match(text))


def is_latin_title(title: str) -> bool:
    """Keep titles a US Discord can read: Latin letters, digits, and punctuation."""

    text = clean_title(title)
    if not text:
        return False
    has_latin = False
    for char in text:
        if not char.isalpha():
            continue
        name = unicodedata.name(char, "")
        if "LATIN" not in name:
            return False
        has_latin = True
    return has_latin


def looks_adult(raw_html: str) -> bool:
    text = _unescape_store_html(raw_html).casefold()
    return any(marker in text for marker in _ADULT_MARKERS)


def release_label(item: dict | None, fallback: str | None = None) -> str | None:
    if fallback:
        return fallback
    if not isinstance(item, dict):
        return None
    release = item.get("release") if isinstance(item.get("release"), dict) else {}
    custom = clean_title(str(release.get("custom_release_date_message") or ""))
    if custom:
        return custom
    if release.get("is_coming_soon"):
        return "Coming soon"
    return None


def genre_label(item: dict | None, tags: list[str] | None = None) -> str | None:
    if tags:
        useful = [
            tag
            for tag in tags
            if tag
            and tag.casefold()
            not in {"singleplayer", "multiplayer", "indie", "early access", "free to play"}
        ]
        if useful:
            return useful[0]
    if not isinstance(item, dict):
        return None
    basic = item.get("basic_info") if isinstance(item.get("basic_info"), dict) else {}
    publishers = basic.get("publishers") if isinstance(basic.get("publishers"), list) else []
    names = [
        clean_title(str(entry.get("name") or ""))
        for entry in publishers
        if isinstance(entry, dict)
    ]
    names = [name for name in names if name]
    if names:
        return names[0]
    return None


def playtest_end_text(deal: Deal) -> str:
    if deal.ends_at is not None:
        return f"Ends {format_sale_end_eastern(deal.ends_at)}"
    if deal.ends_label:
        return deal.ends_label
    return NO_END_DATE


def playtest_deal(
    *,
    appid: str,
    title: str,
    access: str,
    ends_at: datetime | None,
    genre: str | None,
    release: str | None,
    popularity: int | None,
) -> Deal:
    bits = []
    if access == JOIN_PLAYTEST:
        bits.append("Instant access")
    elif access == REQUEST_ACCESS:
        bits.append("Request access")
    if genre:
        bits.append(genre)
    if release:
        bits.append(release)
    bits.append(playtest_end_text_from(ends_at))
    return Deal(
        key=f"steam-playtest:{appid}",
        external_id=str(appid),
        title=title,
        platform="Steam",
        source="steam",
        kind="playtest",
        price=access,
        original_price=None,
        discount_percent=None,
        ends_at=ends_at,
        ends_label=None if ends_at is not None else NO_END_DATE,
        url=f"https://store.steampowered.com/app/{appid}",
        image_url=None,
        blurb=" · ".join(bits),
        popularity=popularity,
    )


def _board_rank(row: dict) -> int:
    offset = SOURCE_RANK_OFFSET.get(str(row.get("source") or ""), 4000)
    rank = row.get("rank")
    try:
        rank_n = int(rank)
    except (TypeError, ValueError):
        rank_n = 999
    return offset + rank_n


def playtest_end_text_from(ends_at: datetime | None) -> str:
    if ends_at is None:
        return NO_END_DATE
    return f"Ends {format_sale_end_eastern(ends_at)}"


def _search_rows(client: HttpClient, config: Config, filter_name: str, limit: int) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    start = 0
    while start < limit:
        count = min(SEARCH_PAGE, limit - start)
        payload = client.get_json(steam_playtest_search_url(config, start, count, filter_name))
        if not isinstance(payload, dict) or not payload.get("success"):
            raise DealsError(f"Steam playtest search ({filter_name}) did not succeed")
        found = parse_playtest_search_html(str(payload.get("results_html") or ""))
        if not found:
            break
        rows.extend(found)
        start += count
        total = payload.get("total_count")
        if isinstance(total, int) and start >= total:
            break
        if start < limit:
            client.pause(config.request_pause_seconds)
    return rows[:limit]


def _collect_ranked_candidates(client: HttpClient, config: Config) -> list[dict]:
    """Upcoming playtest charts only: popular wishlist, then coming soon."""

    ranked: list[dict] = []
    seen: set[str] = set()

    def add(rows: list[tuple[str, str]], source: str, start_rank: int = 1) -> None:
        for offset, (appid, title) in enumerate(rows):
            if appid in seen or is_placeholder_title(title) or not is_latin_title(title):
                continue
            seen.add(appid)
            ranked.append(
                {
                    "appid": appid,
                    "title": title,
                    "source": source,
                    "rank": start_rank + offset,
                }
            )

    add(_search_rows(client, config, "popularwishlist", WISHLIST_ROWS), "wishlist")
    add(_search_rows(client, config, "popularcomingsoon", COMING_SOON_ROWS), "comingsoon")
    return ranked


def _fallback_candidates(client: HttpClient, config: Config) -> list[dict]:
    ranked: list[dict] = []
    seen: set[str] = set()
    offset = 0
    for _page in range(FALLBACK_PAGES):
        payload = client.get_json(playtests_fallback_url(offset))
        items = parse_playtests_api(payload)
        if not items:
            break
        for item in items:
            if (
                item["adult"]
                or item["appid"] in seen
                or is_placeholder_title(item["title"])
                or not is_latin_title(item["title"])
            ):
                continue
            seen.add(item["appid"])
            ranked.append(
                {
                    "appid": item["appid"],
                    "title": item["title"],
                    "source": "steamplaytests",
                    "rank": len(ranked) + 1,
                    "release": item.get("release") or None,
                    "tags": item.get("tags") or [],
                    "instant": item.get("instant"),
                }
            )
        offset += 48
        client.pause(config.request_pause_seconds)
    if not ranked:
        raise DealsError("steamplaytests.com returned no open playtests")
    return ranked


def _getitems_map(client: HttpClient, config: Config, appids: list[str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for index in range(0, len(appids), GETITEMS_BATCH):
        batch = appids[index : index + GETITEMS_BATCH]
        payload = client.get_json(getitems_url(batch, config))
        items = ((payload or {}).get("response") or {}).get("store_items") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise DealsError("Steam GetItems did not return playtest candidates")
        for item in items:
            if not isinstance(item, dict):
                continue
            appid = item.get("appid") or item.get("id")
            if appid is None:
                continue
            found[str(appid)] = item
        if index + GETITEMS_BATCH < len(appids):
            client.pause(config.request_pause_seconds)
    return found


def _store_html(client: HttpClient, appid: str) -> str:
    raw = client.get_bytes(steam_store_url(appid), headers=STEAM_PAGE_HEADERS)
    return raw.decode("utf-8", "replace")


def fetch_steam_playtests(client: HttpClient, config: Config) -> list[Deal]:
    """Return a short list of unreleased games whose Steam playtests are open."""

    print("Fetching Steam playtests...", file=sys.stderr)
    try:
        candidates = _collect_ranked_candidates(client, config)
    except Exception as exc:
        print(f"Steam playtest search was not available: {exc}", file=sys.stderr)
        candidates = _fallback_candidates(client, config)
    if not candidates:
        raise DealsError("Steam playtest search returned no candidates")

    items = _getitems_map(client, config, [row["appid"] for row in candidates])
    open_candidates = []
    for row in candidates:
        item = items.get(row["appid"])
        if item is None:
            continue
        if item.get("success") in (0, False):
            continue
        if not getitems_open_playtests(item):
            continue
        if not getitems_is_unreleased(item):
            continue
        title = clean_title(str(item.get("name") or row["title"]))
        if is_placeholder_title(title) or not is_latin_title(title):
            continue
        open_candidates.append({**row, "title": title, "item": item})

    picked: list[Deal] = []
    store_failures = 0
    store_attempts = 0
    cap = config.steam_max_playtests if config.steam_max_playtests > 0 else 4
    for row in open_candidates:
        if len(picked) >= cap:
            break
        store_attempts += 1
        try:
            page = _store_html(client, row["appid"])
        except Exception as exc:
            store_failures += 1
            print(
                f"Could not verify the {row['title']} playtest on Steam: {exc}",
                file=sys.stderr,
            )
            continue
        if not page.strip() or not store_playtest_is_open(page):
            continue
        if store_game_is_unreleased(page) is False:
            continue
        if looks_adult(page):
            continue
        access = parse_access_type(page)
        if access is None:
            if row.get("instant") is True:
                access = JOIN_PLAYTEST
            elif row.get("instant") is False:
                access = REQUEST_ACCESS
            else:
                continue
        ends_at = parse_playtest_end(page)
        picked.append(
            playtest_deal(
                appid=row["appid"],
                title=row["title"],
                access=access,
                ends_at=ends_at,
                genre=genre_label(row.get("item"), row.get("tags")),
                release=release_label(row.get("item"), row.get("release")),
                popularity=_board_rank(row),
            )
        )
        client.pause(config.request_pause_seconds)

    if store_attempts and store_failures == store_attempts and not picked:
        raise DealsError("Steam store pages could not be checked for open playtests")
    print(f"Steam playtests: {len(picked)}", file=sys.stderr)
    return picked


def live_playtest_state(client: HttpClient, appid: str) -> dict | None:
    """Read whether a tracked playtest is still open. None means unknown."""

    if not appid or not str(appid).isdigit():
        return None
    if not hasattr(client, "get_bytes"):
        return None
    try:
        page = _store_html(client, str(appid))
    except Exception as exc:
        print(f"Could not confirm whether playtest {appid} is still open: {exc}", file=sys.stderr)
        return None
    if not page.strip() or not parse_store_playtests(page):
        return None
    opened = store_playtest_is_open(page)
    if store_game_is_unreleased(page) is False:
        opened = False
    return {
        "open": opened,
        "ends_at": parse_playtest_end(page) if opened else None,
        "access": parse_access_type(page),
    }
