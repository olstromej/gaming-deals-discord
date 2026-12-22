"""Errors the bot raises for bad config, sources, or Discord."""


class DealsError(Exception):
    """A problem the operator should see, with a short message."""


class HttpError(DealsError):
    """A request failed after retries."""
