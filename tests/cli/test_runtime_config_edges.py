"""Direct edge-case tests for operator config and runtime helpers."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

from pathlib import Path

import pytest

from pydex.cli.runtime import build_launch_report, run_setup
from pydex.config import settings as settings_module
from pydex.config.settings import load_operator_settings


def test_config_loader_rejects_non_mapping_yaml(
    project_repo: Path,
) -> None:
    """Project config YAML must deserialize to a mapping."""

    (project_repo / "config" / "pydex.yaml").write_text("- invalid\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_operator_settings(project_repo)


def test_config_loader_rejects_non_string_yaml_keys(
    project_repo: Path,
) -> None:
    """Project config YAML keys must be strings."""

    (project_repo / "config" / "pydex.yaml").write_text("1: invalid\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_operator_settings(project_repo)


def test_config_loader_parses_launch_default_command_env_json(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The JSON env form for `PYDEX_LAUNCH_DEFAULT_COMMAND` should parse cleanly."""

    monkeypatch.chdir(project_repo)
    monkeypatch.setenv("PYDEX_LAUNCH_DEFAULT_COMMAND", "[\"doctor\", \"--json\"]")

    loaded = load_operator_settings(project_repo)

    assert loaded.settings.launch_default_command == ["doctor", "--json"]


def test_config_loader_normalizes_legacy_false_bridge_mode(
    project_repo: Path,
) -> None:
    """Legacy bare `off` YAML should still load as the supported bridge literal."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: off\n",
        encoding="utf-8",
    )

    loaded = load_operator_settings(project_repo)

    assert loaded.settings.compatibility_bridge_mode == "off"


def test_config_loader_merges_codex_policy_overrides(
    project_repo: Path,
) -> None:
    """Project YAML may override selected Codex policy profile values."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "codex_policy:",
                "  profiles:",
                "    develop:",
                "      model_reasoning_effort: high",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    loaded = load_operator_settings(project_repo)

    assert loaded.settings.codex_policy.profiles["planning"].model == "gpt-5.5"
    assert loaded.settings.codex_policy.profiles["planning"].model_reasoning_effort == "xhigh"
    assert loaded.settings.codex_policy.profiles["develop"].model_reasoning_effort == "high"
    assert loaded.settings.codex_policy.workflow_profiles["plan"] == "planning"
    assert loaded.settings.codex_policy.workflow_profiles["release_signoff"] == "qa"


def test_config_loader_rejects_invalid_codex_policy_profile(
    project_repo: Path,
) -> None:
    """Unknown Codex policy profiles should fail config validation."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "codex_policy:",
                "  workflow_profiles:",
                "    plan: missing",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match=r"planning.*qa.*develop"):
        load_operator_settings(project_repo)


def test_config_loader_rejects_invalid_reasoning_effort(
    project_repo: Path,
) -> None:
    """Codex reasoning effort values should stay within the supported literals."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "codex_policy:",
                "  profiles:",
                "    qa:",
                "      model_reasoning_effort: fastest",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="model_reasoning_effort"):
        load_operator_settings(project_repo)


def test_config_loader_rejects_fast_mode_policy_override(
    project_repo: Path,
) -> None:
    """Fast mode must remain forbidden by project policy."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "codex_policy:",
                "  forbid_fast_mode: false",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="forbid_fast_mode"):
        load_operator_settings(project_repo)


def test_config_loader_rejects_invalid_launch_default_command_env_json(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The JSON env form for launch defaults must be a list of strings."""

    monkeypatch.chdir(project_repo)
    monkeypatch.setenv("PYDEX_LAUNCH_DEFAULT_COMMAND", "[1]")

    with pytest.raises(ValueError):
        load_operator_settings(project_repo)


def test_config_loader_wraps_malformed_launch_default_command_json(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed JSON env input should surface a consistent ValueError contract."""

    monkeypatch.chdir(project_repo)
    monkeypatch.setenv("PYDEX_LAUNCH_DEFAULT_COMMAND", "[")

    with pytest.raises(ValueError, match="must be valid JSON"):
        load_operator_settings(project_repo)


def test_launch_default_command_parser_covers_blank_and_posix_shell_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The low-level launch parser should cover blank and POSIX shell-split branches."""

    assert settings_module._parse_launch_default_command("   ") == []
    monkeypatch.setattr(settings_module.os, "name", "posix")
    assert settings_module._split_shell_command('doctor --message "ready now"') == [
        "doctor",
        "--message",
        "ready now",
    ]


def test_config_loader_parses_quoted_launch_default_command_env_string(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Quoted env-var commands should preserve spaced arguments in shell form."""

    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_LAUNCH_DEFAULT_COMMAND",
        'doctor --message "ready for signoff"',
    )

    loaded = load_operator_settings(project_repo)

    assert loaded.settings.launch_default_command == [
        "doctor",
        "--message",
        "ready for signoff",
    ]


def test_runtime_helpers_fail_closed_on_user_scope(
    project_repo: Path,
) -> None:
    """Setup and launch helpers should reject user scope even when called directly."""

    with pytest.raises(ValueError):
        run_setup(scope="user", compatibility_bridge_mode="off", start=project_repo)

    with pytest.raises(ValueError):
        build_launch_report(forwarded_args=["status"], scope="user", start=project_repo)
