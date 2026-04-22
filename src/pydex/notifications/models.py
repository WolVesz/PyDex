"""Typed reports and durable records for best-effort PyDex notifications."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

type NotificationEvent = Literal[
    "blocked_state",
    "user_decision_checkpoint",
    "merge_conflict",
    "qa_clean",
    "session_end",
    "custom",
]
type NotificationEmitStatus = Literal["emitted", "deduped"]
type NotificationDeliveryStatus = Literal["local_only", "delivered", "delivery_failed"]
type NotificationScanStatus = Literal["clean", "emitted", "deduped_only", "blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_details() -> dict[str, Any]:
    """Return an empty JSON-like detail mapping with a concrete type."""

    return {}


def _empty_reports() -> list[NotificationEmitReport]:
    """Return an empty emit-report list with a concrete type."""

    return []


def _empty_history() -> list[NotificationDetailRecord]:
    """Return an empty detail-history list with a concrete type."""

    return []


class NotificationDetailRecord(BaseModel):
    """One durable detailed notification record."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    notification_id: str
    event: NotificationEvent
    emit_status: NotificationEmitStatus
    delivery_status: NotificationDeliveryStatus
    summary: str
    dedupe_key: str
    source_ref: str | None = None
    delivery_target: Literal["local_only", "webhook"] = "local_only"
    details: dict[str, Any] = Field(default_factory=_empty_details)
    warnings: list[str] = Field(default_factory=_empty_list)


class NotificationEmitReport(BaseModel):
    """Operator-facing report for one emitted or deduped notification."""

    model_config = ConfigDict(extra="forbid")

    status: NotificationEmitStatus
    project_root: str
    event: NotificationEvent
    summary: str
    dedupe_key: str
    notification_id: str | None = None
    canonical_ledger_path: str
    history_path: str
    latest_event_path: str
    delivery_status: NotificationDeliveryStatus
    warnings: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text key-value lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"event={self.event}",
            f"summary={self.summary}",
            f"dedupe_key={self.dedupe_key}",
            f"notification_id={self.notification_id}",
            f"delivery_status={self.delivery_status}",
        ]
        lines.extend(f"warning={entry}" for entry in self.warnings)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class NotificationScanReport(BaseModel):
    """Result of scanning current PyDex state for notifiable events."""

    model_config = ConfigDict(extra="forbid")

    status: NotificationScanStatus
    project_root: str
    detected_count: int
    emitted_count: int
    deduped_count: int
    reports: list[NotificationEmitReport] = Field(default_factory=_empty_reports)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    warnings: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    latest_scan_path: str

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text key-value lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"detected_count={self.detected_count}",
            f"emitted_count={self.emitted_count}",
            f"deduped_count={self.deduped_count}",
            f"latest_scan_path={self.latest_scan_path}",
        ]
        lines.extend(
            f"event={entry.event}:{entry.status}:{entry.delivery_status}:{entry.summary}"
            for entry in self.reports
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"warning={entry}" for entry in self.warnings)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class NotificationHistoryReport(BaseModel):
    """Recent durable detailed notification history."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    entries: list[NotificationDetailRecord] = Field(default_factory=_empty_history)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render history as plain-text lines."""

        lines = [f"project_root={self.project_root}"]
        lines.extend(
            (
                f"entry={entry.event}:{entry.emit_status}:{entry.delivery_status}:"
                f"{entry.summary}"
            )
            for entry in self.entries
        )
        return lines
