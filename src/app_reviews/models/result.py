"""Fetch result and related models."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from math import isfinite
from typing import Any

from app_reviews.models._json import fields_to_dict
from app_reviews.models._validate import require_count
from app_reviews.models.review import Review
from app_reviews.models.types import (
    RETRYABLE_KINDS,
    ErrorKind,
    FeedFormat,
    Sort,
    StopReason,
)

ENVELOPE_SCHEMA_VERSION = 1
"""The ``"schema_version"`` ``FetchResult.to_dict`` writes, so a consumer that
stored an envelope can tell which shape it holds. Bump it when a key is removed
or changes meaning; adding a key does not."""


@dataclass(frozen=True, slots=True)
class FetchError:
    """A per-country fetch failure.

    Branch retry policy on ``kind``; ``retryable`` is only this package's opinion
    about the same fact.
    """

    country: str | None
    message: str
    kind: ErrorKind
    status: int | None = None

    @property
    def retryable(self) -> bool:
        """Whether this kind of failure is worth retrying."""
        return self.kind in RETRYABLE_KINDS

    def to_dict(self) -> dict[str, Any]:
        """Return the complete JSON-safe error contract."""
        return {**fields_to_dict(self), "retryable": self.retryable}


_OUTCOME_KEY_ORDER = (
    "country",
    "pages",
    "reviews_fetched",
    "skipped_reviews",
    "stopped_because",
    "elapsed",
    "error",
    "feed_format",
    "xml_fallback_error",
)
"""The key order ``to_dict`` has always emitted, which consumers write out as is."""


@dataclass(frozen=True, slots=True)
class CountryOutcome:
    """What one country's fetch actually did.

    ``stopped_because`` distinguishes "there is no more data" (``exhausted``)
    from "we stopped asking" (``limit``, ``since``).

    ``reviews_fetched`` is what this country's walk pulled off the wire, before
    filtering, so it can exceed ``len(result.reviews)``.

    ``feed_format`` is ``"xml"`` if any App Store RSS page of this walk came
    from the XML fallback, ``"json"`` if every page a feed answered came from
    the JSON feed, and None for other sources or a walk no feed answered.

    ``xml_fallback_error`` carries the first page whose empty JSON answer the XML
    feed could not confirm. It never changes ``stopped_because`` or ``error``.
    """

    country: str | None
    pages: int
    reviews_fetched: int
    stopped_because: StopReason
    elapsed: float
    error: FetchError | None = None
    skipped_reviews: int = 0
    feed_format: FeedFormat | None = None
    xml_fallback_error: FetchError | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        if not isfinite(self.elapsed) or self.elapsed < 0:
            raise ValueError("elapsed must be finite and non-negative")
        require_count(self.skipped_reviews, "skipped_reviews")

    def to_dict(self) -> dict[str, Any]:
        """Return the complete JSON-safe per-country outcome."""
        return fields_to_dict(self, key_order=_OUTCOME_KEY_ORDER)


@dataclass(frozen=True, slots=True)
class FetchResult:
    """Structured result container for a fetch operation."""

    reviews: list[Review] = field(default_factory=list)
    outcomes: list[CountryOutcome] = field(default_factory=list)

    @property
    def errors(self) -> list[FetchError]:
        """Every failure, in country order.

        Read-only, so a filtered or truncated result cannot lose or contradict
        them: there is one copy, on the outcomes.
        """
        return [o.error for o in self.outcomes if o.error is not None]

    @property
    def ok(self) -> bool:
        """True when no country reported a fetch failure.

        Equivalent to ``not result.errors``. ``xml_fallback_errors`` are
        diagnostics, not failures, so they do not affect ``ok``. An empty
        result may be filtered, truncated, or fetched with a zero limit;
        ``ok`` does not prove that the app has no reviews.
        """
        return not self.errors

    @property
    def xml_fallback_errors(self) -> list[FetchError]:
        """Every empty App Store RSS answer the XML feed could not confirm.

        Diagnostics, not failures: these outcomes still count as successful and
        are absent from ``errors``.
        """
        return [
            outcome.xml_fallback_error
            for outcome in self.outcomes
            if outcome.xml_fallback_error is not None
        ]

    @property
    def skipped_reviews(self) -> int:
        """Total malformed or unusable review rows reported by all outcomes."""
        return sum(outcome.skipped_reviews for outcome in self.outcomes)

    def __iter__(self) -> Iterator[Review]:
        return iter(self.reviews)

    def __len__(self) -> int:
        return len(self.reviews)

    def __bool__(self) -> bool:
        return bool(self.reviews)

    def filter(
        self,
        *,
        ratings: list[int] | None = None,
        since: date | datetime | None = None,
        until: date | datetime | None = None,
    ) -> FetchResult:
        """Return a new FetchResult with filtered reviews (non-destructive)."""
        matches_filters = build_review_predicate(
            ratings=ratings, since=since, until=until
        )
        if matches_filters is None:
            filtered = list(self.reviews)
        else:
            filtered = [review for review in self.reviews if matches_filters(review)]
        return FetchResult(reviews=filtered, outcomes=self.outcomes)

    def sort(self, order: Sort = Sort.NEWEST) -> FetchResult:
        """Return a new FetchResult with sorted reviews (non-destructive)."""
        key, reverse = self._sort_key(order)
        return FetchResult(
            reviews=sorted(self.reviews, key=key, reverse=reverse),
            outcomes=self.outcomes,
        )

    def _sort_key(self, order: Sort) -> tuple[Callable[[Review], Any], bool]:
        """The key function and direction for one ordering.

        Date orderings read ``dated_at`` rather than either timestamp directly,
        so they compare whichever field the source actually ordered by. ``order``
        is coerced so an equivalent plain string still works (``Sort`` is a
        ``StrEnum``), and an unusable one says so instead of raising ``KeyError``.
        """
        coerced = Sort(order)
        if coerced is Sort.RATING:
            return (lambda review: review.rating), True
        return (lambda review: review.dated_at), coerced is Sort.NEWEST

    def limit(self, n: int | None) -> FetchResult:
        """Return a new FetchResult truncated to n reviews. No-op if n is None.

        Zero means none; a negative value is invalid rather than Python's
        surprising slice-from-the-tail behavior.
        """
        if n is not None and n < 0:
            raise ValueError("limit must be >= 0")
        if n is None or n >= len(self.reviews):
            return self
        if n == 0:
            return FetchResult(reviews=[], outcomes=self.outcomes)
        return FetchResult(reviews=self.reviews[:n], outcomes=self.outcomes)

    def to_dicts(self, *, include_raw: bool = False) -> list[dict[str, Any]]:
        """JSON-serialisable plain dicts, one per review.

        Delegates to ``Review.to_dict``, which is the package's only
        Review-to-dict conversion. See it for why ``raw`` is opt-in.
        """
        return [r.to_dict(include_raw=include_raw) for r in self.reviews]

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return a complete JSON-safe result envelope.

        ``to_dicts`` remains the compatibility API for callers that only need
        review rows. This envelope also preserves diagnostics so an empty
        success cannot be confused with a provider failure. The first key,
        ``"schema_version"``, versions the envelope for stored copies.
        """
        return {
            "schema_version": ENVELOPE_SCHEMA_VERSION,
            "reviews": self.to_dicts(include_raw=include_raw),
            "outcomes": [outcome.to_dict() for outcome in self.outcomes],
            "errors": [error.to_dict() for error in self.errors],
            "xml_fallback_errors": [
                error.to_dict() for error in self.xml_fallback_errors
            ],
            "skipped_reviews": self.skipped_reviews,
        }


def build_review_predicate(
    *,
    ratings: list[int] | None = None,
    since: date | datetime | None = None,
    until: date | datetime | None = None,
) -> Callable[[Review], bool] | None:
    """One test for "does this review pass these filters", or None for no filters.

    Shared by ``FetchResult.filter``, ``fetch``'s early stop and the streaming
    ``since`` check, so all three agree on inclusive bounds: ``since`` keeps
    reviews at or after it, and a date ``until`` keeps that whole UTC day.
    """
    if ratings is None and since is None and until is None:
        return None

    rating_set = set(ratings) if ratings is not None else None
    since_boundary = to_aware_datetime(since) if since is not None else None
    until_boundary = (
        to_aware_datetime(until, end_of_day=True) if until is not None else None
    )

    def matches_filters(review: Review) -> bool:
        if rating_set is not None and review.rating not in rating_set:
            return False
        if since_boundary is not None and review.dated_at < since_boundary:
            return False
        return until_boundary is None or review.dated_at <= until_boundary

    return matches_filters


def to_aware_datetime(
    boundary: date | datetime, *, end_of_day: bool = False
) -> datetime:
    """Convert a date or naive datetime to a UTC-aware datetime.

    The one implementation, so the page walk's early stop and ``filter``'s
    boundary check cannot disagree about what ``since``/``until`` means. A date
    used as an inclusive upper bound resolves to the final microsecond of that
    UTC day; datetime inputs retain their precise instant.
    """
    if isinstance(boundary, datetime):
        return boundary if boundary.tzinfo else boundary.replace(tzinfo=UTC)
    boundary_time = time.max if end_of_day else time.min
    return datetime.combine(boundary, boundary_time, tzinfo=UTC)
