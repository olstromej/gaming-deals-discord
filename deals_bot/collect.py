"""Fetch every source and record which lookups failed."""

from __future__ import annotations

import sys

from deals_bot.config import Config
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.epic import fetch_epic, fetch_epic_deals
from deals_bot.sources.playstation import fetch_ps_deals, fetch_psplus
from deals_bot.sources.playtests import fetch_steam_playtests
from deals_bot.sources.steam import fetch_steam_deals, fetch_steam_free
from deals_bot.sources.xbox import fetch_xbox_deals

STEAM_FREE = "steam_free"
STEAM_DEALS = "steam_deals"
PSPLUS = "psplus"
PS_STORE = "ps_store"
EPIC_FREE = "epic_free"
EPIC_DEALS = "epic_deals"
XBOX_DEALS = "xbox_deals"
STEAM_PLAYTESTS = "steam_playtests"

SOURCE_LABELS = {
    STEAM_FREE: "Steam free-to-keep games",
    STEAM_DEALS: "Steam paid deals",
    PSPLUS: "PlayStation Plus monthly games",
    PS_STORE: "PlayStation Store deals",
    EPIC_FREE: "Epic Games Store free games",
    EPIC_DEALS: "Epic Games Store paid deals",
    XBOX_DEALS: "Xbox Store paid deals",
    STEAM_PLAYTESTS: "Steam playtests",
}


class ScanResult(list):
    """Deals from a scan, plus the lookups that failed.

    An empty list from a successful lookup is not a failure. Callers must
    check ``failed`` before treating a missing store as "nothing on offer".
    """

    def __init__(self, deals: list[Deal] | None = None, failed: set[str] | None = None):
        super().__init__(deals or [])
        self.failed = set(failed or [])

    @property
    def complete(self) -> bool:
        return not self.failed


def as_scan_result(value) -> ScanResult:
    """Accept a ScanResult or a plain list from tests and older callers."""

    if isinstance(value, ScanResult):
        return value
    if value is None:
        return ScanResult()
    return ScanResult(list(value))


def collect_deals(config: Config, client: HttpClient) -> ScanResult:
    deals: list[Deal] = []
    failed: set[str] = set()

    def take(source: str, fetcher) -> None:
        try:
            deals.extend(fetcher(client, config))
        except Exception as exc:
            failed.add(source)
            label = SOURCE_LABELS.get(source, source)
            print(f"{label} were not available: {exc}", file=sys.stderr)

    take(STEAM_FREE, fetch_steam_free)
    if config.enable_deals:
        take(STEAM_DEALS, fetch_steam_deals)
    take(PSPLUS, fetch_psplus)
    take(PS_STORE, fetch_ps_deals)
    take(EPIC_FREE, fetch_epic)
    if config.enable_deals:
        take(EPIC_DEALS, fetch_epic_deals)
        take(XBOX_DEALS, fetch_xbox_deals)
    take(STEAM_PLAYTESTS, fetch_steam_playtests)
    return ScanResult(deals, failed)
