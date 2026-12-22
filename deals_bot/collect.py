"""Fetch every source."""

import sys

from deals_bot.config import Config
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.epic import fetch_epic, fetch_epic_deals
from deals_bot.sources.playstation import fetch_ps_deals, fetch_psplus
from deals_bot.sources.steam import fetch_steam


def collect_deals(config: Config, client: HttpClient) -> list[Deal]:
    deals = (
        fetch_steam(client, config)
        + fetch_psplus(client, config)
        + fetch_ps_deals(client, config)
    )
    try:
        deals.extend(fetch_epic(client, config))
    except Exception as exc:
        # Steam and PlayStation alerts still go out if Epic is down or odd.
        print(f"Epic Games Store free games were not available: {exc}", file=sys.stderr)
    if config.enable_deals:
        try:
            deals.extend(fetch_epic_deals(client, config))
        except Exception as exc:
            print(f"Epic Games Store paid deals were not available: {exc}", file=sys.stderr)
    return deals
