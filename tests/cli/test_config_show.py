"""Operator config surface tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app


def test_config_show_reads_project_yaml(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`config show` should resolve project-local YAML settings."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "compatibility_bridge_mode: import",
                "launch_default_command:",
                "  - doctor",
                "logging_profile: prod",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(project_repo / "missing-codex-config.toml"),
    )

    result = CliRunner().invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["config_exists"] is True
    assert payload["compatibility_bridge_mode"] == "import"
    assert payload["launch_default_command"] == ["doctor"]
    assert payload["logging_profile"] == "prod"
    assert payload["codex_policy_status"] == "ready"
    assert payload["codex_policy"]["profiles"]["planning"]["model_reasoning_effort"] == "xhigh"
    assert payload["codex_policy"]["profiles"]["qa"]["model_reasoning_effort"] == "xhigh"
    assert payload["codex_policy"]["profiles"]["develop"]["model_reasoning_effort"] == "medium"
    assert "default_scope" not in payload
    assert "user_scope_enabled" not in payload


def test_config_show_prefers_environment_over_yaml(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Environment variables should override project YAML settings."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "logging_profile: dev\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(project_repo / "missing-codex-config.toml"),
    )
    monkeypatch.setenv("PYDEX_LOGGING_PROFILE", "prod")

    result = CliRunner().invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["logging_profile"] == "prod"


def test_config_show_reports_malformed_yaml_cleanly(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed operator YAML should fail through the normal CLI error path."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "logging_profile: [\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(project_repo / "missing-codex-config.toml"),
    )

    result = CliRunner().invoke(app, ["config", "show", "--json"])

    assert result.exit_code == 2
    assert "Operator config" in result.stderr
    assert "not valid YAML" in result.stderr
