"""Typed reports and durable records for the PyDex review workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pydex.models.state import ReadinessContract

type ReviewInspectStatus = Literal["ready", "blocked"]
type ReviewPrepareStatus = Literal["ready", "blocked"]
type ReviewRunStatus = Literal["clean", "needs_fixes", "blocked"]
type FindingSeverity = Literal["high", "medium", "low"]
type FindingClassification = Literal[
    "in_scope",
    "out_of_scope",
    "scope_creep",
    "needs_user_decision",
]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_command_list() -> list[ReviewCommandReport]:
    """Return an empty command-report list with a concrete type."""

    return []


def _empty_finding_list() -> list[ReviewFinding]:
    """Return an empty finding list with a concrete type."""

    return []


def _empty_reviewer_list() -> list[ReviewerOutcome]:
    """Return an empty reviewer list with a concrete type."""

    return []


def _empty_history_list() -> list[ReviewPassRecord]:
    """Return an empty review-history list with a concrete type."""

    return []


class ReviewCommandReport(BaseModel):
    """One executed validation command for the review workflow."""

    model_config = ConfigDict(extra="forbid")

    name: str
    display: str
    argv: list[str] = Field(default_factory=_empty_list)
    returncode: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    evidence_id: str | None = None
    reused_from_evidence_id: str | None = None
    evidence_status: str | None = None


class ReviewFinding(BaseModel):
    """One deterministic local review finding."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    severity: FindingSeverity
    classification: FindingClassification
    title: str
    rationale: str
    recommendation: str
    source_roles: list[str] = Field(default_factory=_empty_list)
    artifact_paths: list[str] = Field(default_factory=_empty_list)


class ReviewerOutcome(BaseModel):
    """One reviewer-role outcome in the local review pass."""

    model_config = ConfigDict(extra="forbid")

    role: str
    quality_score: float
    complexity_score: float
    confidence: float
    verdict: str
    findings: list[str] = Field(default_factory=_empty_list)
    missing_or_weak_tests: list[str] = Field(default_factory=_empty_list)
    safe_simplifications: list[str] = Field(default_factory=_empty_list)


class ReviewInspectReport(BaseModel):
    """Inspection report for the native review workflow."""

    model_config = ConfigDict(extra="forbid")

    status: ReviewInspectStatus
    project_root: str
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    target_work_id: str | None = None
    title: str | None = None
    packet_status: str | None = None
    objective: str | None = None
    handoff_target: str | None = None
    dependencies: list[str] = Field(default_factory=_empty_list)
    acceptance_criteria: list[str] = Field(default_factory=_empty_list)
    validation_commands: list[str] = Field(default_factory=_empty_list)
    reviewer_roles: list[str] = Field(default_factory=_empty_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    evidence_ready: bool = False
    missing_evidence: int = 0
    stale_evidence: int = 0
    reusable_evidence: int = 0

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"target_work_id={self.target_work_id}",
            f"packet_status={self.packet_status}",
            f"title={self.title}",
            f"handoff_target={self.handoff_target}",
        ]
        lines.extend(f"dependency={entry}" for entry in self.dependencies)
        lines.extend(f"criterion={entry}" for entry in self.acceptance_criteria)
        lines.extend(f"validation={entry}" for entry in self.validation_commands)
        lines.extend(f"reviewer={entry}" for entry in self.reviewer_roles)
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class ReviewPrepareReport(BaseModel):
    """Prepared review bundle for a packet-ready QA pass."""

    model_config = ConfigDict(extra="forbid")

    status: ReviewPrepareStatus
    project_root: str
    plan_revision: str | None = None
    work_id: str | None = None
    title: str | None = None
    objective: str | None = None
    scope_statement: str | None = None
    goals: list[str] = Field(default_factory=_empty_list)
    non_goals: list[str] = Field(default_factory=_empty_list)
    decision_rule: str | None = None
    reviewer_roles: list[str] = Field(default_factory=_empty_list)
    artifact_paths: list[str] = Field(default_factory=_empty_list)
    target_artifact_paths: list[str] = Field(default_factory=_empty_list)
    changed_artifact_paths: list[str] = Field(default_factory=_empty_list)
    readiness_contract: ReadinessContract | None = None
    scope_readiness_contracts: dict[str, ReadinessContract] = Field(default_factory=dict)
    pass_number: int = 1
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    validation_results: list[ReviewCommandReport] = Field(default_factory=_empty_command_list)
    bundle_path: str | None = None
    evidence_ready: bool = False
    missing_evidence: int = 0
    stale_evidence: int = 0
    reusable_evidence: int = 0

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"plan_revision={self.plan_revision}",
            f"work_id={self.work_id}",
            f"title={self.title}",
            f"pass_number={self.pass_number}",
            f"bundle_path={self.bundle_path}",
            f"scope={self.scope_statement}",
            f"decision_rule={self.decision_rule}",
        ]
        lines.extend(f"goal={entry}" for entry in self.goals)
        lines.extend(f"non_goal={entry}" for entry in self.non_goals)
        lines.extend(f"reviewer={entry}" for entry in self.reviewer_roles)
        lines.extend(f"artifact={entry}" for entry in self.artifact_paths)
        lines.extend(f"target_artifact={entry}" for entry in self.target_artifact_paths)
        lines.extend(f"changed_artifact={entry}" for entry in self.changed_artifact_paths)
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        lines.extend(
            f"validation={entry.name}:{entry.returncode}:{entry.display}"
            for entry in self.validation_results
        )
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class ReviewRunReport(BaseModel):
    """Result of one local recursive-review pass."""

    model_config = ConfigDict(extra="forbid")

    status: ReviewRunStatus
    project_root: str
    plan_revision: str | None = None
    work_id: str | None = None
    pass_number: int = 1
    summary: str
    next_action: str | None = None
    in_scope_findings: list[ReviewFinding] = Field(default_factory=_empty_finding_list)
    out_of_scope_findings: list[ReviewFinding] = Field(default_factory=_empty_finding_list)
    reviewer_outcomes: list[ReviewerOutcome] = Field(default_factory=_empty_reviewer_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    validation_results: list[ReviewCommandReport] = Field(default_factory=_empty_command_list)
    latest_pass_path: str | None = None
    evidence_ready: bool = False
    missing_evidence: int = 0
    stale_evidence: int = 0
    reusable_evidence: int = 0

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"plan_revision={self.plan_revision}",
            f"work_id={self.work_id}",
            f"pass_number={self.pass_number}",
            f"summary={self.summary}",
            f"next_action={self.next_action}",
            f"latest_pass_path={self.latest_pass_path}",
        ]
        lines.extend(
            f"in_scope={entry.finding_id}:{entry.severity}:{entry.title}"
            for entry in self.in_scope_findings
        )
        lines.extend(
            f"out_of_scope={entry.finding_id}:{entry.severity}:{entry.title}"
            for entry in self.out_of_scope_findings
        )
        lines.extend(
            f"reviewer={entry.role}:{entry.quality_score}:{entry.complexity_score}:{entry.verdict}"
            for entry in self.reviewer_outcomes
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        lines.extend(
            f"validation={entry.name}:{entry.returncode}:{entry.display}"
            for entry in self.validation_results
        )
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class ReviewPassRecord(BaseModel):
    """One durable local-review pass record."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    pass_id: str
    work_id: str
    plan_revision: str | None = None
    status: ReviewRunStatus
    pass_number: int
    summary: str
    in_scope_finding_ids: list[str] = Field(default_factory=_empty_list)
    out_of_scope_finding_ids: list[str] = Field(default_factory=_empty_list)
    reviewer_roles: list[str] = Field(default_factory=_empty_list)
    latest_pass_path: str | None = None


class ReviewHistoryReport(BaseModel):
    """Recent local review-pass history."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    entries: list[ReviewPassRecord] = Field(default_factory=_empty_history_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the history as plain-text lines."""

        lines = [f"project_root={self.project_root}"]
        lines.extend(
            f"pass={entry.pass_number}:{entry.work_id}:{entry.status}:{entry.summary}"
            for entry in self.entries
        )
        return lines
