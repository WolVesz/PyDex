"""Typed models for PyDex merge supervision and integration reporting."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type IntegrationCandidateStatus = Literal["ready", "blocked", "merged", "conflicted"]
type IntegrationPlanStatus = Literal["ready", "blocked"]
type IntegrationRecordStatus = Literal["recorded", "blocked"]
type IntegrationOutcome = Literal["merged", "conflicted"]
type IntegrationErrorStatus = Literal["blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_candidate_list() -> list[IntegrationCandidate]:
    """Return an empty integration-candidate list with a concrete type."""

    return []


def _empty_record_list() -> list[IntegrationLedgerRecord]:
    """Return an empty integration-record list with a concrete type."""

    return []


class IntegrationLedgerRecord(BaseModel):
    """One durable integration outcome record."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    integration_id: str
    work_id: str
    outcome: IntegrationOutcome
    summary: str
    branch: str
    base_branch: str
    merge_priority: str
    integration_strategy: str
    provenance: list[str] = Field(default_factory=_empty_list)
    conflict_paths: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)


class IntegrationCandidate(BaseModel):
    """One candidate lane considered by merge supervision."""

    model_config = ConfigDict(extra="forbid")

    work_id: str
    title: str
    packet_status: str
    status: IntegrationCandidateStatus
    merge_priority: str | None = None
    integration_strategy: str | None = None
    branch: str | None = None
    base_branch: str | None = None
    worktree_status: str | None = None
    latest_outcome: IntegrationOutcome | None = None
    dirty: bool | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)


class IntegrationPlanReport(BaseModel):
    """Inspection or planning report for current merge-supervision posture."""

    model_config = ConfigDict(extra="forbid")

    status: IntegrationPlanStatus
    project_root: str
    runtime_owner_root: str
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    next_integration_work_id: str | None = None
    current_plan_path: str | None = None
    candidates: list[IntegrationCandidate] = Field(default_factory=_empty_candidate_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"next_integration_work_id={self.next_integration_work_id}",
            f"current_plan_path={self.current_plan_path}",
        ]
        lines.extend(
            (
                "candidate="
                f"{entry.work_id}:{entry.status}:{entry.integration_strategy}:{entry.branch}:"
                f"base={entry.base_branch}:packet={entry.packet_status}:"
                f"latest={entry.latest_outcome}:dirty={entry.dirty}"
            )
            for entry in self.candidates
        )
        lines.extend(
            f"candidate_blocked={entry.work_id}:{'; '.join(entry.blocked_reasons)}"
            for entry in self.candidates
            if entry.blocked_reasons
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class IntegrationRecordReport(BaseModel):
    """Result of recording one merge-supervision outcome."""

    model_config = ConfigDict(extra="forbid")

    status: IntegrationRecordStatus
    project_root: str
    runtime_owner_root: str
    plan_revision: str | None = None
    work_id: str | None = None
    outcome: IntegrationOutcome | None = None
    summary: str
    latest_record_path: str | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"plan_revision={self.plan_revision}",
            f"work_id={self.work_id}",
            f"outcome={self.outcome}",
            f"summary={self.summary}",
            f"latest_record_path={self.latest_record_path}",
        ]
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class IntegrationHistoryReport(BaseModel):
    """Recent integration-outcome history."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    entries: list[IntegrationLedgerRecord] = Field(default_factory=_empty_record_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""

        lines = [f"project_root={self.project_root}"]
        lines.extend(
            f"record={entry.work_id}:{entry.outcome}:{entry.integration_strategy}:{entry.branch}"
            for entry in self.entries
        )
        return lines


class IntegrationErrorReport(BaseModel):
    """Operator-facing CLI error report for standalone integration commands."""

    model_config = ConfigDict(extra="forbid")

    status: IntegrationErrorStatus = "blocked"
    command: str
    project_root: str | None = None
    runtime_owner_root: str | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""

        lines = [
            f"status={self.status}",
            f"command={self.command}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
        ]
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        return lines
