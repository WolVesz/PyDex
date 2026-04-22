"""Launch command tests for the operator CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from typer.testing import CliRunner

import pydex.cli.runtime as cli_runtime
import pydex.paths as paths_module
from pydex.cli import app
from pydex.config import OperatorScope


def _supports_pydex_module(
    _candidate: Path,
    *,
    project_root: Path,
) -> bool:
    """Return a runnable-module probe result for a repo-local interpreter."""

    _ = project_root
    return True


def _does_not_support_pydex_module(
    _candidate: Path,
    *,
    project_root: Path,
) -> bool:
    """Return a failing-module probe result for a repo-local interpreter."""

    _ = project_root
    return False


def test_launch_uses_current_python_and_default_command(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch should execute a child `python -m pydex` command without shell wrapping."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "launch_default_command:",
                "  - doctor",
                "logging_profile: prod",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (project_repo / ".venv" / "Scripts").mkdir(parents=True)
    (project_repo / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        paths_module,
        "_interpreter_supports_pydex_module",
        _supports_pydex_module,
    )
    monkeypatch.chdir(project_repo)
    observed: dict[str, Any] = {}

    def fake_run(
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        check: bool,
        shell: bool,
    ) -> subprocess.CompletedProcess[str]:
        observed["argv"] = argv
        observed["cwd"] = cwd
        observed["env"] = env
        observed["check"] = check
        observed["shell"] = shell
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["launch"])

    assert result.exit_code == 0
    assert Path(observed["argv"][0]) == project_repo / ".venv" / "Scripts" / "python.exe"
    assert observed["argv"][1:3] == ["-m", "pydex"]
    assert observed["argv"][3:] == ["doctor"]
    assert observed["cwd"] == project_repo
    assert observed["shell"] is False
    assert observed["env"]["PYDEX_LOGGING_PROFILE"] == "prod"


def test_launch_falls_back_to_current_python_when_repo_local_venv_is_not_runnable(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch should not emit a dead `.venv` command when PyDex is not importable there."""

    (project_repo / ".venv" / "Scripts").mkdir(parents=True)
    (project_repo / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        paths_module,
        "_interpreter_supports_pydex_module",
        _does_not_support_pydex_module,
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["launch", "--dry-run", "--json", "status"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert Path(payload["argv"][0]).resolve() == Path(sys.executable).resolve()
    assert payload["argv"][1:4] == ["-m", "pydex", "status"]


def test_launch_prefers_project_local_operator_when_present(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch should use the packaged project-local operator when it exists."""

    (project_repo / ".pydex" / "operator" / "Scripts").mkdir(parents=True)
    (project_repo / ".pydex" / "operator" / "Scripts" / "pydex.exe").write_text(
        "",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)
    observed: dict[str, Any] = {}

    def fake_run(
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        check: bool,
        shell: bool,
    ) -> subprocess.CompletedProcess[str]:
        observed["argv"] = argv
        observed["cwd"] = cwd
        observed["env"] = env
        observed["check"] = check
        observed["shell"] = shell
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["launch", "status"])

    assert result.exit_code == 0
    assert Path(observed["argv"][0]) == (
        project_repo / ".pydex" / "operator" / "Scripts" / "pydex.exe"
    )
    assert observed["argv"][1:] == ["status"]
    assert observed["cwd"] == project_repo
    assert observed["shell"] is False


def test_launch_dry_run_emits_json_plan(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dry-run launch should print the resolved child command instead of executing it."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["launch", "--dry-run", "--json", "status"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["argv"][1:4] == ["-m", "pydex", "status"]


def test_launch_json_is_plan_only_and_does_not_execute(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JSON launch mode should emit a plan and return without executing a child process."""

    monkeypatch.chdir(project_repo)
    called = False

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal called
        called = True
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["launch", "--json", "status"])

    assert result.exit_code == 0
    assert called is False
    payload = json.loads(result.stdout)
    assert payload["argv"][1:4] == ["-m", "pydex", "status"]


def test_launch_rejects_unsupported_scope_value(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The root CLI should not accept an unsupported user scope for launch."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["launch", "--scope", "user"])

    assert result.exit_code == 2
    assert "Invalid value for '--scope'" in result.stderr


def test_launch_help_exposes_project_scope_only() -> None:
    """The launch help text should describe project scope as the only shipped root-CLI mode."""

    result = CliRunner().invoke(app, ["launch", "--help"])

    assert result.exit_code == 0
    assert "--scope" in result.stdout
    assert "[project]" in result.stdout
    assert "Resolve the operation in" in result.stdout
    assert "project scope." in result.stdout
    assert "explicit user scope" not in result.stdout


def test_launch_ignores_legacy_user_scope_keys_in_project_config(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy user-scope config keys should not create a hidden launch mode."""

    (project_repo / "config" / "pydex.yaml").write_text(
        "default_scope: user\nuser_scope_enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["launch", "--dry-run", "--json", "status"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["scope"] == "project"


def test_launch_propagates_child_exit_code(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch should return the child command's exit code unchanged."""

    monkeypatch.chdir(project_repo)

    def fake_run(
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        check: bool,
        shell: bool,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr(cli_runtime.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["launch", "status"])

    assert result.exit_code == 7


def test_build_launch_report_fails_closed_for_nonproject_scope(project_repo: Path) -> None:
    """The launch helper should reject unsupported scopes outside the root CLI parser."""

    with pytest.raises(
        ValueError,
        match="supports only project scope for `pydex launch`",
    ):
        cli_runtime.build_launch_report(
            forwarded_args=["status"],
            scope=cast(OperatorScope, "user"),
            start=project_repo,
        )
