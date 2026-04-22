"""Review surfaces for the PyDex runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydex.review.models import (
    ReviewCommandReport,
    ReviewerOutcome,
    ReviewFinding,
    ReviewHistoryReport,
    ReviewInspectReport,
    ReviewPassRecord,
    ReviewPrepareReport,
    ReviewRunReport,
)

if TYPE_CHECKING:
    from pydex.review.service import ReviewWorkflowService

__all__ = [
    "ReviewCommandReport",
    "ReviewFinding",
    "ReviewHistoryReport",
    "ReviewInspectReport",
    "ReviewPassRecord",
    "ReviewPrepareReport",
    "ReviewRunReport",
    "ReviewWorkflowService",
    "ReviewerOutcome",
]


def __getattr__(name: str) -> Any:
    """Load the review workflow service lazily to avoid import cycles."""

    if name == "ReviewWorkflowService":
        from pydex.review.service import ReviewWorkflowService

        return ReviewWorkflowService
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
