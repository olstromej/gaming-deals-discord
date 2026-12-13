"""Errors the bot raises for bad config, sources, or Discord."""


class DealsError(Exception):
    """A problem the operator should see, with a short message."""


class HttpError(DealsError):
    """A request failed after retries."""


class PartialDelivery(DealsError):
    """Some Discord messages were accepted before a later one failed."""

    def __init__(self, sent_count: int, message: str):
        super().__init__(message)
        self.sent_count = sent_count
