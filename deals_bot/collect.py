"""Fetch every source."""

from deals_bot.config import Config
from deals_bot.http_client import HttpClient
from deals_bot.models import Deal
from deals_bot.sources.playstation import fetch_ps_deals, fetch_psplus
from deals_bot.sources.steam import fetch_steam


def collect_deals(config: Config, client: HttpClient) -> list[Deal]:
    return (
        fetch_steam(client, config)
        + fetch_psplus(client, config)
        + fetch_ps_deals(client, config)
    )
