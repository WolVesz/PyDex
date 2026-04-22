"""Typed reports and durable state for PyDex hook management."""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_managed_files() -> list[HookManagedFile]:
    """Return an empty managed-file list with a concrete type."""

    return []


class HookManagedFile(BaseModel):
    """One project-local hook file managed by PyDex."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str
    sha256: str
    size_bytes: int

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        """Require a non-empty relative path that stays under the hook root."""

        if not value.strip():
            raise ValueError("Managed hook paths must not be empty.")
        posix_path = PurePosixPath(value.replace("\\", "/"))
        windows_path = PureWindowsPath(value)
        if posix_path.is_absolute() or windows_path.is_absolute():
            raise ValueError("Managed hook paths must be relative.")
        if any(part in {"", ".", ".."} for part in posix_path.parts):
            raise ValueError("Managed hook paths must stay within the hook root.")
        return value


class HookInstallManifest(BaseModel):
    """Durable manifest for installed project-local hooks."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    installed_at: datetime
    updated_at: datetime
    hook_event: Literal["PostToolUse"] = "PostToolUse"
    matcher: str
    command: str
    mode: Literal["observational"] = "observational"
    managed_files: list[HookManagedFile] = Field(default_factory=_empty_managed_files)


class HookOperationReport(BaseModel):
    """Operator-facing report for hook install, remove, and status commands."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["install", "remove", "status"]
    status: Literal["installed", "removed", "present", "absent", "blocked"]
    project_root: str
    project_hook_root: str
    manifest_path: str
    hooks_json_path: str
    managed_files: list[str] = Field(default_factory=_empty_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"action={self.action}",
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"project_hook_root={self.project_hook_root}",
            f"manifest_path={self.manifest_path}",
            f"hooks_json_path={self.hooks_json_path}",
        ]
        lines.extend(f"managed_file={entry}" for entry in self.managed_files)
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class HookPostToolUseReport(BaseModel):
    """Operator-facing report for the observational post-tool-use hook."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["observed"]
    project_root: str
    project_hook_root: str
    notification_scan_status: str
    emitted_count: int
    deduped_count: int
    warnings: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"project_hook_root={self.project_hook_root}",
            f"notification_scan_status={self.notification_scan_status}",
            f"emitted_count={self.emitted_count}",
            f"deduped_count={self.deduped_count}",
        ]
        lines.extend(f"warning={entry}" for entry in self.warnings)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines
