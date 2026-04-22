"""Planning workflow entrypoints for the PyDex runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydex.workflows.plan.models import (
    IntentContract,
    PlanDraftReport,
    PlanningProfile,
    PlanningRequest,
    PlanQuestion,
    PlanReviewIssue,
    PlanReviewReport,
    PlanShowReport,
    WorkPacketSummary,
)

if TYPE_CHECKING:
    from pydex.workflows.plan.service import PlanningService

__all__ = [
    "IntentContract",
    "PlanDraftReport",
    "PlanQuestion",
    "PlanReviewIssue",
    "PlanReviewReport",
    "PlanShowReport",
    "PlanningProfile",
    "PlanningRequest",
    "PlanningService",
    "WorkPacketSummary",
]


def __getattr__(name: str) -> Any:
    """Load the planning service lazily to avoid import cycles."""

    if name == "PlanningService":
        from pydex.workflows.plan.service import PlanningService

        return PlanningService
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
