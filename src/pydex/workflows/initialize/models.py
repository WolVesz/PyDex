"""Typed reports for the PyDex initialize workflow."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

type InitializeProfile = Literal["cli", "api", "data", "ml"]
type InitializeInspectStatus = Literal["ready", "blocked"]
type InitializeRunStatus = Literal["initialized", "blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_command_list() -> list[InitializeCommandReport]:
    """Return an empty initialize-command list with a concrete type."""

    return []


class InitializeCommandReport(BaseModel):
    """One initialize command or validation result."""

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


class InitializeInspectReport(BaseModel):
    """Inspection report for the initialize workflow."""

    model_config = ConfigDict(extra="forbid")

    status: InitializeInspectStatus
    project_root: str
    project_name: str
    module_name: str
    profile: InitializeProfile
    python_version: str
    python_version_source: str
    requires_python: str | None = None
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    worktree_policy: str | None = None
    pydantic_heavy: bool
    missing_paths: list[str] = Field(default_factory=_empty_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    validation_commands: list[InitializeCommandReport] = Field(default_factory=_empty_command_list)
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
            f"profile={self.profile}",
            f"python_version={self.python_version}",
            f"python_version_source={self.python_version_source}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"worktree_policy={self.worktree_policy}",
        ]
        lines.extend(f"missing_path={path}" for path in self.missing_paths)
        lines.extend(f"blocked={reason}" for reason in self.blocked_reasons)
        lines.extend(f"note={note}" for note in self.notes)
        lines.extend(
            f"validation={command.name}: {command.display}"
            for command in self.validation_commands
        )
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines


class InitializeRunReport(BaseModel):
    """Apply report for the initialize workflow."""

    model_config = ConfigDict(extra="forbid")

    status: InitializeRunStatus
    project_root: str
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    created_files: list[str] = Field(default_factory=_empty_list)
    updated_files: list[str] = Field(default_factory=_empty_list)
    preserved_files: list[str] = Field(default_factory=_empty_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)
    toolchain_results: list[InitializeCommandReport] = Field(default_factory=_empty_command_list)
    validation_results: list[InitializeCommandReport] = Field(default_factory=_empty_command_list)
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
        ]
        lines.extend(f"created={path}" for path in self.created_files)
        lines.extend(f"updated={path}" for path in self.updated_files)
        lines.extend(f"preserved={path}" for path in self.preserved_files)
        lines.extend(f"blocked={reason}" for reason in self.blocked_reasons)
        lines.extend(f"note={note}" for note in self.notes)
        lines.extend(
            f"toolchain={result.name}:{result.returncode}:{result.display}"
            for result in self.toolchain_results
        )
        lines.extend(
            f"validation={result.name}:{result.returncode}:{result.display}"
            for result in self.validation_results
        )
        lines.append(f"evidence_ready={self.evidence_ready}")
        lines.append(f"missing_evidence={self.missing_evidence}")
        lines.append(f"stale_evidence={self.stale_evidence}")
        lines.append(f"reusable_evidence={self.reusable_evidence}")
        return lines
