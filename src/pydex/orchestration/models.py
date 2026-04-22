"""Typed reports for the PyDex team-orchestration workflow."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type TeamPlanStatus = Literal["ready", "serial_fallback", "blocked"]
type TeamProvisionStatus = Literal["provisioned", "serial_fallback", "blocked"]
type TeamStatusValue = Literal["ready", "blocked"]
type TeamCloseStatus = Literal["closed", "blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_candidate_list() -> list[TeamPacketCandidate]:
    """Return an empty team-candidate list with a concrete type."""

    return []


def _empty_assignment_list() -> list[WorktreeAssignment]:
    """Return an empty worktree-assignment list with a concrete type."""

    return []


class TeamPacketCandidate(BaseModel):
    """One packet considered for a worker wave."""

    model_config = ConfigDict(extra="forbid")

    work_id: str
    title: str
    packet_status: str
    handoff_target: str | None = None
    parallel_safe: bool
    worktree_policy: str | None = None
    branch_policy: str | None = None
    worker_count_limit: int | None = None
    merge_priority: str | None = None
    integration_strategy: str | None = None
    allowed_scope_roots: list[str] = Field(default_factory=_empty_list)
    selection_reasons: list[str] = Field(default_factory=_empty_list)


class WorktreeAssignment(BaseModel):
    """One provisioned or observed worktree."""

    model_config = ConfigDict(extra="forbid")

    worktree_id: str
    work_id: str
    branch: str
    base_branch: str
    path: str
    status: str
    wave_id: str | None = None
    notes: list[str] = Field(default_factory=_empty_list)
    dirty: bool | None = None
    git_registered: bool | None = None


class TeamPlanReport(BaseModel):
    """Inspection or planning report for a team-orchestration wave."""

    model_config = ConfigDict(extra="forbid")

    status: TeamPlanStatus
    project_root: str
    runtime_owner_root: str
    runtime_state_root: str
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    worktree_root: str
    base_branch: str | None = None
    wave_id: str | None = None
    selected_packets: list[TeamPacketCandidate] = Field(default_factory=_empty_candidate_list)
    rejected_packets: list[TeamPacketCandidate] = Field(default_factory=_empty_candidate_list)
    serial_fallback_work_id: str | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the plan report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the plan report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"runtime_state_root={self.runtime_state_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"worktree_root={self.worktree_root}",
            f"base_branch={self.base_branch}",
            f"wave_id={self.wave_id}",
            f"serial_fallback_work_id={self.serial_fallback_work_id}",
        ]
        lines.extend(
            f"selected={entry.work_id}:{entry.integration_strategy}:{','.join(entry.allowed_scope_roots)}"
            for entry in self.selected_packets
        )
        lines.extend(
            f"rejected={entry.work_id}:{'; '.join(entry.selection_reasons)}"
            for entry in self.rejected_packets
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class TeamProvisionReport(BaseModel):
    """Provision report for a worker wave."""

    model_config = ConfigDict(extra="forbid")

    status: TeamProvisionStatus
    project_root: str
    runtime_owner_root: str
    plan_revision: str | None = None
    wave_id: str | None = None
    base_branch: str | None = None
    worktree_root: str
    serial_fallback_work_id: str | None = None
    provisioned_worktrees: list[WorktreeAssignment] = Field(default_factory=_empty_assignment_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the provision report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the provision report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"plan_revision={self.plan_revision}",
            f"wave_id={self.wave_id}",
            f"base_branch={self.base_branch}",
            f"worktree_root={self.worktree_root}",
            f"serial_fallback_work_id={self.serial_fallback_work_id}",
        ]
        lines.extend(
            f"worktree={entry.work_id}:{entry.status}:{entry.path}:{entry.branch}"
            for entry in self.provisioned_worktrees
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class TeamStatusReport(BaseModel):
    """Current observed worktree state."""

    model_config = ConfigDict(extra="forbid")

    status: TeamStatusValue
    project_root: str
    runtime_owner_root: str
    worktree_root: str
    entries: list[WorktreeAssignment] = Field(default_factory=_empty_assignment_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the status report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the worktree status as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"worktree_root={self.worktree_root}",
        ]
        lines.extend(
            f"worktree={entry.work_id}:{entry.status}:{entry.path}:{entry.branch}:dirty={entry.dirty}"
            for entry in self.entries
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class TeamCloseReport(BaseModel):
    """Close report for one provisioned worktree."""

    model_config = ConfigDict(extra="forbid")

    status: TeamCloseStatus
    project_root: str
    runtime_owner_root: str
    plan_revision: str | None = None
    closed_worktree: WorktreeAssignment | None = None
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the close report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the close report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_owner_root={self.runtime_owner_root}",
            f"plan_revision={self.plan_revision}",
        ]
        if self.closed_worktree is not None:
            lines.append(
                "closed_worktree="
                f"{self.closed_worktree.work_id}:{self.closed_worktree.path}:{self.closed_worktree.branch}"
            )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines
