"""Develop workflow entrypoints for the PyDex runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydex.workflows.develop.models import (
    DevelopActionReport,
    DevelopCommandReport,
    DevelopDecisionReport,
    DevelopInspectReport,
)

if TYPE_CHECKING:
    from pydex.workflows.develop.service import DevelopWorkflowService

__all__ = [
    "DevelopActionReport",
    "DevelopCommandReport",
    "DevelopDecisionReport",
    "DevelopInspectReport",
    "DevelopWorkflowService",
]


def __getattr__(name: str) -> Any:
    """Load the develop workflow service lazily to avoid import cycles."""

    if name == "DevelopWorkflowService":
        from pydex.workflows.develop.service import DevelopWorkflowService

        return DevelopWorkflowService
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
