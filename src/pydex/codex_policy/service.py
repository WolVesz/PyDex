"""Read-only Codex policy inspection and safe config rendering."""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import cast

from pydex.codex_policy.models import CodexPolicyInspectReport, CodexPolicyRenderReport
from pydex.config import (
    CodexPolicyProfile,
    CodexPolicyProfileName,
    CodexPolicySettings,
    CodexWorkflowName,
    load_operator_settings,
)

_CODEX_CONFIG_PATH_ENV = "PYDEX_CODEX_CONFIG_PATH"


class CodexPolicyService:
    """Inspect local Codex config against repo-owned PyDex policy."""

    def __init__(
        self,
        start: Path | None = None,
        *,
        codex_config_path: Path | None = None,
    ):
        self.loaded = load_operator_settings(start, allow_uninitialized=True)
        self.policy = self.loaded.settings.codex_policy
        self.codex_config_path = codex_config_path or _default_codex_config_path()

    def inspect(self) -> CodexPolicyInspectReport:
        """Inspect Codex config without mutating it."""

        blocked_reasons: list[str] = []
        notes: list[str] = [
            "PyDex inspects Codex config read-only and never mutates global Codex settings."
        ]
        config_exists = self.codex_config_path.is_file()
        if not config_exists:
            notes.append(
                "No Codex config file was found; policy is reported from project defaults."
            )
        else:
            document, error = _load_toml_document(self.codex_config_path)
            if error is not None:
                blocked_reasons.append(error)
            elif self.policy.forbid_fast_mode:
                blocked_reasons.extend(_fast_mode_blockers(document))

        return CodexPolicyInspectReport(
            status="blocked" if blocked_reasons else "ready",
            project_root=str(self.loaded.project_root),
            codex_config_path=str(self.codex_config_path),
            codex_config_exists=config_exists,
            forbid_fast_mode=self.policy.forbid_fast_mode,
            profiles=self.policy.profiles,
            workflow_profiles=dict(self.policy.workflow_profiles),
            blocked_reasons=blocked_reasons,
            notes=notes,
        )

    def render(self, profile_name: CodexPolicyProfileName) -> CodexPolicyRenderReport:
        """Render safe Codex settings guidance for one PyDex profile."""

        profile = self.policy.profiles[profile_name]
        return CodexPolicyRenderReport(
            profile_name=profile_name,
            profile=profile,
            forbid_fast_mode=self.policy.forbid_fast_mode,
            config_snippet=_render_profile_snippet(self.policy, profile_name),
        )

    def profile_name_for_workflow(
        self,
        workflow_name: CodexWorkflowName,
    ) -> CodexPolicyProfileName:
        """Return the configured policy profile name for one PyDex workflow."""

        return self.policy.workflow_profiles[workflow_name]

    def profile_for_workflow(self, workflow_name: CodexWorkflowName) -> CodexPolicyProfile:
        """Return model and reasoning settings for one PyDex workflow."""

        return self.policy.profiles[self.profile_name_for_workflow(workflow_name)]


def _default_codex_config_path() -> Path:
    """Return the Codex config path, with a testable PyDex override."""

    override = os.getenv(_CODEX_CONFIG_PATH_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".codex" / "config.toml"


def _load_toml_document(path: Path) -> tuple[dict[str, object], str | None]:
    """Load one TOML document, returning a public-safe error on failure."""

    try:
        raw_text = path.read_text(encoding="utf-8")
        loaded = tomllib.loads(raw_text)
    except OSError as exc:
        return {}, f"Could not read Codex config at {path}: {exc}"
    except tomllib.TOMLDecodeError as exc:
        return {}, f"Codex config at {path} is not valid TOML: {exc}"
    return cast(dict[str, object], loaded), None


def _fast_mode_blockers(document: dict[str, object]) -> list[str]:
    """Return all policy blockers for Codex Fast-mode settings."""

    blockers: list[str] = []
    root_service_tier = document.get("service_tier")
    if _is_fast_service_tier(root_service_tier):
        blockers.append("Codex Fast mode is disallowed: root service_tier selects fast.")

    features = document.get("features")
    if _fast_mode_enabled(features):
        blockers.append("Codex Fast mode is disallowed: features.fast_mode is true.")

    profiles = document.get("profiles")
    if isinstance(profiles, dict):
        profile_map = cast(dict[object, object], profiles)
        for raw_name, raw_profile in sorted(
            profile_map.items(),
            key=lambda entry: str(entry[0]),
        ):
            if not isinstance(raw_profile, dict):
                continue
            profile = cast(dict[object, object], raw_profile)
            name = str(raw_name)
            if _is_fast_service_tier(profile.get("service_tier")):
                blockers.append(
                    "Codex Fast mode is disallowed: "
                    f"profiles.{name}.service_tier selects fast."
                )
            if _fast_mode_enabled(profile.get("features")):
                blockers.append(
                    "Codex Fast mode is disallowed: "
                    f"profiles.{name}.features.fast_mode is true."
                )
    return blockers


def _is_fast_service_tier(value: object) -> bool:
    """Return whether a Codex service tier value selects Fast mode."""

    return isinstance(value, str) and value.casefold() == "fast"


def _fast_mode_enabled(value: object) -> bool:
    """Return whether a feature table explicitly enables Fast mode."""

    if not isinstance(value, dict):
        return False
    feature_map = cast(dict[object, object], value)
    return feature_map.get("fast_mode") is True


def _render_profile_snippet(
    policy: CodexPolicySettings,
    profile_name: CodexPolicyProfileName,
) -> str:
    """Render a safe Codex TOML snippet for one policy profile."""

    profile = policy.profiles[profile_name]
    lines = [
        f"model = {_toml_string(profile.model)}",
        f"model_reasoning_effort = {_toml_string(profile.model_reasoning_effort)}",
    ]
    if profile.plan_mode_reasoning_effort is not None:
        lines.append(
            "plan_mode_reasoning_effort = "
            f"{_toml_string(profile.plan_mode_reasoning_effort)}"
        )
    if policy.forbid_fast_mode:
        lines.extend(["", "[features]", "fast_mode = false"])
    return "\n".join(lines) + "\n"


def _toml_string(value: str) -> str:
    """Return a TOML-compatible basic string literal."""

    return json.dumps(value)
