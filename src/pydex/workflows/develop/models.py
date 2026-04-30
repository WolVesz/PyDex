"""Typed reports for the PyDex develop workflow."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type DevelopInspectStatus = Literal["ready", "active", "blocked"]
type DevelopActionStatus = Literal["in_progress", "validated", "done", "blocked"]
type DevelopDecisionStatus = Literal["recorded", "blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_command_list() -> list[DevelopCommandReport]:
    """Return an empty develop-command list with a concrete type."""

    return []


class DevelopCommandReport(BaseModel):
    """One validation command result for the develop workflow."""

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


class DevelopInspectReport(BaseModel):
    """Inspection report for the current develop packet posture."""

    model_config = ConfigDict(extra="forbid")

    status: DevelopInspectStatus
    project_root: str
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    active_work_ids: list[str] = Field(default_factory=_empty_list)
    target_work_id: str | None = None
    title: str | None = None
    packet_status: str | None = None
    objective: str | None = None
    handoff_target: str | None = None
    branch_policy: str | None = None
    worktree_policy: str | None = None
    parallel_safe: bool = False
    dependencies: list[str] = Field(default_factory=_empty_list)
    acceptance_criteria: list[str] = Field(default_factory=_empty_list)
    allowed_write_paths: list[str] = Field(default_factory=_empty_list)
    forbidden_write_paths: list[str] = Field(default_factory=_empty_list)
    validation_commands: list[str] = Field(default_factory=_empty_list)
    stop_conditions: list[str] = Field(default_factory=_empty_list)
    escalation_questions: list[str] = Field(default_factory=_empty_list)
    changed_paths: list[str] = Field(default_factory=_empty_list)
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
            f"branch_policy={self.branch_policy}",
            f"worktree_policy={self.worktree_policy}",
            f"parallel_safe={self.parallel_safe}",
        ]
        lines.extend(f"active_work_id={work_id}" for work_id in self.active_work_ids)
        lines.extend(f"dependency={work_id}" for work_id in self.dependencies)
        lines.extend(f"criterion={criterion}" for criterion in self.acceptance_criteria)
        lines.extend(f"allowed={path}" for path in self.allowed_write_paths)
        lines.extend(f"forbidden={path}" for path in self.forbidden_write_paths)
        lines.extend(f"validation={command}" for command in self.validation_commands)
        lines.extend(f"stop_condition={condition}" for condition in self.stop_conditions)
        lines.extend(f"question={question}" for question in self.escalation_questions)
        lines.extend(f"changed_path={path}" for path in self.changed_paths)
        lines.extend(f"blocked={reason}" for reason in self.blocked_reasons)
        lines.extend(f"note={note}" for note in self.notes)
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class DevelopActionReport(BaseModel):
    """Mutation report for start, validate, complete, or block transitions."""

    model_config = ConfigDict(extra="forbid")

    status: DevelopActionStatus
    project_root: str
    plan_revision: str | None = None
    work_id: str | None = None
    packet_status: str | None = None
    summary: str | None = None
    validation_state: str | None = None
    next_ready_work_id: str | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    done_evidence: list[str] = Field(default_factory=_empty_list)
    validation_results: list[DevelopCommandReport] = Field(default_factory=_empty_command_list)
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
            f"packet_status={self.packet_status}",
            f"summary={self.summary}",
            f"validation_state={self.validation_state}",
            f"next_ready_work_id={self.next_ready_work_id}",
        ]
        lines.extend(f"blocked={reason}" for reason in self.blocked_reasons)
        lines.extend(f"note={note}" for note in self.notes)
        lines.extend(f"done_evidence={evidence}" for evidence in self.done_evidence)
        lines.extend(
            f"validation={result.name}:{result.returncode}:{result.display}"
            for result in self.validation_results
        )
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class DevelopDecisionReport(BaseModel):
    """Result of appending a durable develop-time decision."""

    model_config = ConfigDict(extra="forbid")

    status: DevelopDecisionStatus
    project_root: str
    plan_revision: str | None = None
    work_id: str | None = None
    decision_id: str | None = None
    kind: str
    summary: str
    rationale: list[str] = Field(default_factory=_empty_list)
    consequences: list[str] = Field(default_factory=_empty_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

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
            f"kind={self.kind}",
            f"summary={self.summary}",
        ]
        if self.decision_id is not None:
            lines.append(f"decision_id={self.decision_id}")
        lines.extend(f"rationale={entry}" for entry in self.rationale)
        lines.extend(f"consequence={entry}" for entry in self.consequences)
        lines.extend(f"blocked={reason}" for reason in self.blocked_reasons)
        lines.extend(f"note={note}" for note in self.notes)
        return lines
