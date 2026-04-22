"""Setup command tests for the operator CLI."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from typer.testing import CliRunner

import pydex.cli.runtime as cli_runtime
from pydex.cli import app
from pydex.config import OperatorScope


def test_setup_initializes_canonical_runtime_state(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project-scope setup should create canonical runtime directories and views."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["scope"] == "project"
    assert payload["action"] == "refreshed_current_views"
    assert (project_repo / ".pydex" / "state").is_dir()
    assert (project_repo / ".pydex" / "current" / "current-work.json").is_file()


def test_setup_can_import_explicit_compatibility_bridge(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project-scope setup should import `.codex-memory` only when explicitly asked."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(
        app,
        ["setup", "--compatibility-bridge", "import", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["action"] == "bootstrapped_from_codex_memory"
    assert payload["plan_revision"] == "plan-r1"
    assert payload["next_ready_work_id"] == "work-020-operator-cli"


def test_setup_rejects_unsupported_scope_value(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The root CLI should not advertise or accept an unsupported user scope."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--scope", "user"])

    assert result.exit_code == 2
    assert "Invalid value for '--scope'" in result.stderr


def test_setup_help_exposes_project_scope_only() -> None:
    """The setup help text should describe project scope as the only shipped root-CLI mode."""

    result = CliRunner().invoke(app, ["setup", "--help"])

    assert result.exit_code == 0
    assert "--scope" in result.stdout
    assert "[project]" in result.stdout
    assert "Resolve the operation in" in result.stdout
    assert "project scope." in result.stdout
    assert "explicit user scope" not in result.stdout


def test_setup_ignores_legacy_user_scope_keys_in_project_config(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy user-scope config keys should not create a hidden user-scope mode."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "default_scope: user\nuser_scope_enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["scope"] == "project"


def test_run_setup_fails_closed_for_nonproject_scope(project_repo: Path) -> None:
    """The runtime helper should reject unsupported scopes even outside the Typer surface."""

    with pytest.raises(
        ValueError,
        match="supports only project scope for `pydex setup`",
    ):
        cli_runtime.run_setup(
            scope=cast(OperatorScope, "user"),
            compatibility_bridge_mode="off",
            start=project_repo,
        )
