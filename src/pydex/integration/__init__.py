"""Merge-supervision surfaces for the PyDex runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydex.integration.models import (
    IntegrationCandidate,
    IntegrationHistoryReport,
    IntegrationLedgerRecord,
    IntegrationPlanReport,
    IntegrationRecordReport,
)

if TYPE_CHECKING:
    from pydex.integration.service import IntegrationService

__all__ = [
    "IntegrationCandidate",
    "IntegrationHistoryReport",
    "IntegrationLedgerRecord",
    "IntegrationPlanReport",
    "IntegrationRecordReport",
    "IntegrationService",
]


def __getattr__(name: str) -> Any:
    """Load the integration service lazily to avoid import cycles."""

    if name == "IntegrationService":
        from pydex.integration.service import IntegrationService

        return IntegrationService
    message = f"module {__name__!r} has no attribute {name!r}"
    raise AttributeError(message)
