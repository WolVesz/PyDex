"""Typed reports for PyDex Codex policy surfaces."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pydex.config import (
    CodexPolicyProfile,
    CodexPolicyProfileName,
    CodexPolicySettings,
    CodexWorkflowName,
)

type CodexPolicyStatus = Literal["ready", "blocked"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


class CodexPolicyInspectReport(BaseModel):
    """Read-only report comparing project policy with local Codex config."""

    model_config = ConfigDict(extra="forbid")

    status: CodexPolicyStatus
    project_root: str
    codex_config_path: str
    codex_config_exists: bool
    forbid_fast_mode: bool
    profiles: dict[CodexPolicyProfileName, CodexPolicyProfile]
    workflow_profiles: dict[CodexWorkflowName, CodexPolicyProfileName]
    blocked_reasons: list[str] = Field(default_factory=_empty_list)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text key-value lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"codex_config_path={self.codex_config_path}",
            f"codex_config_exists={self.codex_config_exists}",
            f"forbid_fast_mode={self.forbid_fast_mode}",
        ]
        lines.extend(
            f"profile={name}:model={profile.model}:reasoning={profile.model_reasoning_effort}"
            for name, profile in self.profiles.items()
        )
        lines.extend(
            f"workflow_profile={workflow}:{profile}"
            for workflow, profile in self.workflow_profiles.items()
        )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class CodexPolicyRenderReport(BaseModel):
    """Safe rendered guidance for one configured Codex policy profile."""

    model_config = ConfigDict(extra="forbid")

    profile_name: CodexPolicyProfileName
    profile: CodexPolicyProfile
    forbid_fast_mode: bool
    config_snippet: str

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as a copyable safe config snippet."""

        header = [
            f"profile={self.profile_name}",
            f"model={self.profile.model}",
            f"model_reasoning_effort={self.profile.model_reasoning_effort}",
            f"forbid_fast_mode={self.forbid_fast_mode}",
            "snippet_begin",
        ]
        return [*header, *self.config_snippet.rstrip().splitlines(), "snippet_end"]


def policy_summary(settings: CodexPolicySettings) -> dict[str, object]:
    """Return the compact public form of a Codex policy configuration."""

    return settings.model_dump(mode="json")
