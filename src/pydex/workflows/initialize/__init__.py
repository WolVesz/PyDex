"""Initialize workflow entrypoints for the PyDex runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydex.workflows.initialize.models import (
    InitializeCommandReport,
    InitializeInspectReport,
    InitializeRunReport,
)

if TYPE_CHECKING:
    from pydex.workflows.initialize.service import InitializeWorkflowService

__all__ = [
    "InitializeCommandReport",
    "InitializeInspectReport",
    "InitializeRunReport",
    "InitializeWorkflowService",
]


def __getattr__(name: str) -> Any:
    """Load the initialize workflow service lazily to avoid import cycles."""

    if name == "InitializeWorkflowService":
        from pydex.workflows.initialize.service import InitializeWorkflowService

        return InitializeWorkflowService
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
