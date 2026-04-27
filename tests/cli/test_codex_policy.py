"""CLI tests for the Codex policy surface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app


def test_codex_policy_inspect_json_reports_ready(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI should inspect policy read-only and return JSON."""

    codex_config = project_repo / "codex.toml"
    codex_config.write_text("[features]\nfast_mode = false\n", encoding="utf-8")
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))

    result = CliRunner().invoke(app, ["codex", "policy", "inspect", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["forbid_fast_mode"] is True
    assert payload["profiles"]["planning"]["model_reasoning_effort"] == "xhigh"
    assert payload["workflow_profiles"]["recursive_qa"] == "qa"


def test_codex_policy_inspect_exits_nonzero_when_fast_mode_is_enabled(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fast-mode settings should make inspect fail closed."""

    codex_config = project_repo / "codex.toml"
    codex_config.write_text("[features]\nfast_mode = true\n", encoding="utf-8")
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))

    result = CliRunner().invoke(app, ["codex", "policy", "inspect", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "Codex Fast mode is disallowed: features.fast_mode is true."
    ]


def test_codex_policy_render_outputs_safe_profile(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Render should emit a safe snippet for the requested profile."""

    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(project_repo / "missing-codex-config.toml"),
    )

    result = CliRunner().invoke(
        app,
        ["codex", "policy", "render", "--profile", "qa", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["profile_name"] == "qa"
    assert payload["profile"]["model_reasoning_effort"] == "xhigh"
    assert 'model = "gpt-5.5"' in payload["config_snippet"]
    assert "fast_mode = false" in payload["config_snippet"]
