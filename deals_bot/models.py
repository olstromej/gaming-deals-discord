"""A deal ready to show in Discord."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Deal:
    """One alertable item.

    ``key`` is what the seen-state stores. It includes the discount (and, for
    Steam, the sale end timestamp) so a deeper discount or a new sale window
    can alert again, while the same offer does not.
    """

    key: str
    external_id: str
    title: str
    platform: str
    source: str
    kind: str
    price: str
    original_price: str | None
    discount_percent: int | None
    ends_at: datetime | None
    ends_label: str | None
    url: str
    image_url: str | None
    blurb: str
    original_price_cents: int | None = None
    review_count: int | None = None
    review_score: int | None = None
    review_label: str | None = None
    percent_positive: int | None = None
    base_game: bool = True
    metacritic: int | None = None
    # Steam: review count. PlayStation: 1-based best-seller rank (lower is more popular).
    popularity: int | None = None
    score: float = 0.0

    @property
    def price_line(self) -> str:
        if self.kind == "psplus":
            return "Included with PlayStation Plus Essential"
        if self.kind == "free_to_keep":
            if self.original_price:
                return f"Free (was {self.original_price}, 100% off)"
            return "Free (100% off)"
        off = (
            f"{self.discount_percent}% off"
            if self.discount_percent is not None
            else "on sale"
        )
        if self.original_price:
            return f"{self.price} (was {self.original_price}, {off})"
        return f"{self.price} ({off})"

    @property
    def ends_text(self) -> str | None:
        if self.ends_label:
            return self.ends_label
        if self.ends_at is None:
            return None
        when = self.ends_at
        return f"{when.strftime('%B')} {when.day}, {when.year} {when.strftime('%H:%M')} UTC"
