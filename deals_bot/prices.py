"""Price and Steam review-score parsing shared by config and filters."""

from decimal import Decimal, ROUND_HALF_UP

from deals_bot.errors import DealsError

REVIEW_SCORES = {
    "overwhelmingly negative": 1,
    "very negative": 2,
    "negative": 3,
    "mostly negative": 4,
    "mixed": 5,
    "mostly positive": 6,
    "positive": 7,
    "very positive": 8,
    "overwhelmingly positive": 9,
}


def price_to_cents(value: object) -> int | None:
    """Parse '$19.99', '19.99', or an integer cent value into cents."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().replace(",", "").replace("$", "")
    if not text:
        return None
    if text.casefold() == "free":
        return 0
    try:
        amount = Decimal(text)
    except Exception:
        return None
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def dollars_to_cents(value: object, name: str) -> int:
    """Interpret a config price as dollars, including a whole number like 10."""

    if isinstance(value, bool) or value is None:
        raise DealsError(f"{name} must be a price in dollars, like 19.99")
    text = str(value).strip().replace("$", "").replace(",", "")
    if not text:
        raise DealsError(f"{name} must be a price in dollars, like 19.99")
    try:
        amount = Decimal(text)
    except Exception as exc:
        raise DealsError(f"{name} must be a price in dollars, like 19.99") from exc
    if amount < 0:
        raise DealsError(f"{name} must be a price in dollars, like 19.99")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def review_score_floor(value: object) -> int:
    """Accept 'very_positive', 'Very Positive', or a Steam score from 1 to 9."""

    if isinstance(value, int) and not isinstance(value, bool):
        score = value
    else:
        text = str(value).strip().lower().replace("_", " ").replace("-", " ")
        if text.isdigit():
            score = int(text)
        elif text in REVIEW_SCORES:
            score = REVIEW_SCORES[text]
        else:
            known = ", ".join(sorted(REVIEW_SCORES))
            raise DealsError(f"min_review_score must be one of: {known}")
    if score < 1 or score > 9:
        raise DealsError("min_review_score must be from 1 to 9")
    return score
