"""Typed runtime configuration for the PyDex operator surface."""

from __future__ import annotations

import ctypes
import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pydex.paths import find_project_root

type OperatorScope = Literal["project", "user"]
type BridgeMode = Literal["off", "import", "export"]
type CodexPolicyProfileName = Literal["planning", "qa", "develop"]
type CodexWorkflowName = Literal[
    "plan",
    "plan_review",
    "team",
    "merge",
    "review",
    "recursive_qa",
    "release_signoff",
    "initialize",
    "develop",
]
type CodexReasoningEffort = Literal["low", "medium", "high", "xhigh"]


class CodexPolicyProfile(BaseModel):
    """Model and reasoning settings for one PyDex workflow class."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1)
    model_reasoning_effort: CodexReasoningEffort
    plan_mode_reasoning_effort: CodexReasoningEffort | None = None


def _default_codex_policy_profiles() -> dict[CodexPolicyProfileName, CodexPolicyProfile]:
    """Return the project-default Codex profile map."""

    return {
        "planning": CodexPolicyProfile(
            model="gpt-5.5",
            model_reasoning_effort="xhigh",
            plan_mode_reasoning_effort="xhigh",
        ),
        "qa": CodexPolicyProfile(
            model="gpt-5.5",
            model_reasoning_effort="xhigh",
        ),
        "develop": CodexPolicyProfile(
            model="gpt-5.5",
            model_reasoning_effort="medium",
        ),
    }


def _default_codex_workflow_profiles() -> dict[CodexWorkflowName, CodexPolicyProfileName]:
    """Return the default workflow-to-Codex-profile mapping."""

    return {
        "plan": "planning",
        "plan_review": "planning",
        "team": "planning",
        "merge": "planning",
        "review": "qa",
        "recursive_qa": "qa",
        "release_signoff": "qa",
        "initialize": "develop",
        "develop": "develop",
    }


def _profile_defaults_as_dict() -> dict[str, dict[str, object]]:
    """Return profile defaults in raw form for YAML merge validation."""

    return {
        name: profile.model_dump(exclude_none=True)
        for name, profile in _default_codex_policy_profiles().items()
    }


class CodexPolicySettings(BaseModel):
    """Repo-owned policy for Codex model, reasoning, and Fast-mode posture."""

    model_config = ConfigDict(extra="forbid")

    forbid_fast_mode: bool = True
    profiles: dict[CodexPolicyProfileName, CodexPolicyProfile] = Field(
        default_factory=_default_codex_policy_profiles
    )
    workflow_profiles: dict[CodexWorkflowName, CodexPolicyProfileName] = Field(
        default_factory=_default_codex_workflow_profiles
    )

    @field_validator("forbid_fast_mode")
    @classmethod
    def _require_fast_mode_forbidden(cls, value: bool) -> bool:
        """Keep Fast mode disallowed as a non-overridable project invariant."""

        if value is not True:
            raise ValueError("codex_policy.forbid_fast_mode must remain true.")
        return value

    @field_validator("profiles", mode="before")
    @classmethod
    def _merge_profile_defaults(cls, value: object) -> object:
        """Allow project YAML to override only the profile keys it needs."""

        defaults = _profile_defaults_as_dict()
        if value is None:
            return defaults
        if not isinstance(value, dict):
            return value
        merged: dict[str, object] = {
            key: dict(default) for key, default in defaults.items()
        }
        raw_profiles = cast(dict[object, object], value)
        for raw_key, raw_profile in raw_profiles.items():
            key = str(raw_key)
            if key in defaults and isinstance(raw_profile, dict):
                profile_data = dict(defaults[key])
                profile_data.update(
                    {
                        str(profile_key): profile_value
                        for profile_key, profile_value in cast(
                            dict[object, object],
                            raw_profile,
                        ).items()
                    }
                )
                merged[key] = profile_data
                continue
            merged[key] = raw_profile
        return merged

    @field_validator("workflow_profiles", mode="before")
    @classmethod
    def _merge_workflow_defaults(cls, value: object) -> object:
        """Allow project YAML to override only selected workflow mappings."""

        defaults = _default_codex_workflow_profiles()
        if value is None:
            return defaults
        if not isinstance(value, dict):
            return value
        merged: dict[str, object] = {
            str(workflow): profile for workflow, profile in defaults.items()
        }
        for raw_key, raw_profile_name in cast(dict[object, object], value).items():
            merged[str(raw_key)] = raw_profile_name
        return merged

    @model_validator(mode="after")
    def _require_default_entries(self) -> CodexPolicySettings:
        """Keep every shipped workflow and profile resolvable."""

        missing_profiles = [
            name for name in _default_codex_policy_profiles() if name not in self.profiles
        ]
        if missing_profiles:
            message = "codex_policy.profiles is missing required profiles: "
            raise ValueError(message + ", ".join(missing_profiles))
        missing_workflows = [
            name
            for name in _default_codex_workflow_profiles()
            if name not in self.workflow_profiles
        ]
        if missing_workflows:
            message = "codex_policy.workflow_profiles is missing required workflows: "
            raise ValueError(message + ", ".join(missing_workflows))
        missing_targets = [
            f"{workflow}->{profile}"
            for workflow, profile in self.workflow_profiles.items()
            if profile not in self.profiles
        ]
        if missing_targets:
            message = "codex_policy.workflow_profiles references unknown profiles: "
            raise ValueError(message + ", ".join(missing_targets))
        return self


class OperatorSettings(BaseModel):
    """Typed operator settings loaded from environment plus optional YAML."""

    model_config = ConfigDict(extra="ignore")

    compatibility_bridge_mode: BridgeMode = "off"
    launch_default_command: list[str] = Field(default_factory=lambda: ["status"])
    logging_profile: Literal["dev", "prod"] = "dev"
    codex_policy: CodexPolicySettings = Field(default_factory=CodexPolicySettings)


@dataclass(frozen=True)
class LoadedOperatorSettings:
    """Resolved settings plus project-local metadata."""

    project_root: Path
    config_path: Path
    config_exists: bool
    settings: OperatorSettings


def load_operator_settings(
    start: Path | None = None,
    *,
    allow_uninitialized: bool = False,
) -> LoadedOperatorSettings:
    """Resolve the active project root and load operator settings for it."""

    project_root = find_project_root(start, allow_uninitialized=allow_uninitialized)
    config_path = project_root / "config" / "pydex.yaml"
    merged_settings = _load_yaml_settings(config_path)
    merged_settings.update(_environment_overrides())
    settings = OperatorSettings.model_validate(merged_settings)

    return LoadedOperatorSettings(
        project_root=project_root,
        config_path=config_path,
        config_exists=config_path.is_file(),
        settings=settings,
    )


def _load_yaml_settings(config_path: Path) -> dict[str, Any]:
    """Load the optional project-local operator YAML file."""

    if not config_path.is_file():
        return {}
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        message = f"Operator config at {config_path} is not valid YAML."
        raise ValueError(message) from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        message = f"Operator config at {config_path} must deserialize to a mapping."
        raise ValueError(message)
    resolved: dict[str, Any] = {}
    loaded_mapping = cast(dict[object, Any], loaded)
    for key, value in loaded_mapping.items():
        if not isinstance(key, str):
            message = f"Operator config at {config_path} must use string keys."
            raise ValueError(message)
        if key == "compatibility_bridge_mode" and value is False:
            resolved[key] = "off"
            continue
        resolved[key] = value
    return resolved


def _environment_overrides() -> dict[str, Any]:
    """Return explicit `PYDEX_` environment overrides for operator settings."""

    overrides: dict[str, Any] = {}
    field_env_names = {
        "compatibility_bridge_mode": "PYDEX_COMPATIBILITY_BRIDGE_MODE",
        "launch_default_command": "PYDEX_LAUNCH_DEFAULT_COMMAND",
        "logging_profile": "PYDEX_LOGGING_PROFILE",
    }
    for field_name, env_name in field_env_names.items():
        raw_value = os.getenv(env_name)
        if raw_value is None:
            continue
        if field_name == "launch_default_command":
            overrides[field_name] = _parse_launch_default_command(raw_value)
            continue
        overrides[field_name] = raw_value
    return overrides


def _parse_launch_default_command(raw_value: str) -> list[str]:
    """Parse the launch default command from JSON or shell-style tokens."""

    stripped = raw_value.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            loaded = cast(object, json.loads(stripped))
        except json.JSONDecodeError as exc:
            message = (
                "PYDEX_LAUNCH_DEFAULT_COMMAND must be valid JSON when it uses the JSON list form."
            )
            raise ValueError(message) from exc
        if not isinstance(loaded, list):
            message = "PYDEX_LAUNCH_DEFAULT_COMMAND JSON must be a list of strings."
            raise ValueError(message)
        parsed: list[str] = []
        loaded_items = cast(list[object], loaded)
        for item in loaded_items:
            if not isinstance(item, str):
                message = "PYDEX_LAUNCH_DEFAULT_COMMAND JSON must be a list of strings."
                raise ValueError(message)
            parsed.append(item)
        return parsed
    return _split_shell_command(stripped)


def _split_shell_command(command: str) -> list[str]:
    """Split one command string into argv with platform-aware quoting rules."""

    if os.name != "nt":
        return shlex.split(command)

    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    argc = ctypes.c_int()
    argv_pointer = shell32.CommandLineToArgvW(
        command,
        ctypes.byref(argc),
    )
    if not argv_pointer:
        raise ValueError("Could not parse PYDEX_LAUNCH_DEFAULT_COMMAND.")
    try:
        return [argv_pointer[index] for index in range(argc.value)]
    finally:
        kernel32.LocalFree(argv_pointer)
