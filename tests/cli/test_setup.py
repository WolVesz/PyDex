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
from pydex.toolchain import ToolchainCommandResult, UVBootstrapReport


def _isolate_unmarked_target_root(
    monkeypatch: pytest.MonkeyPatch,
    target_root: Path,
) -> None:
    """Ignore parent repo markers so a tmp child can model a raw external checkout."""

    resolved_target = target_root.resolve()

    def looks_like_project_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and (
            (candidate / "pyproject.toml").is_file()
            or (candidate / ".pydex" / "state").is_dir()
        )

    def looks_like_uninitialized_project_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and (candidate / ".git").exists()

    monkeypatch.setattr("pydex.paths._looks_like_project_root", looks_like_project_root)
    monkeypatch.setattr(
        "pydex.paths._looks_like_uninitialized_project_root",
        looks_like_uninitialized_project_root,
    )


def test_setup_initializes_canonical_runtime_state(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project-scope setup should create canonical runtime directories and views."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["scope"] == "project"
    assert payload["action"] == "refreshed_current_views"
    assert payload["toolchain_status"] == "ready"
    assert payload["uv_command"] == ["uv"]
    assert payload["toolchain_actions"] == []
    assert payload["blocked_reasons"] == []
    assert (project_repo / ".pydex" / "state").is_dir()
    assert (project_repo / ".pydex" / "current" / "current-work.json").is_file()


def test_setup_initializes_bare_directory_before_project_files_exist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should be the first PyDex command in an empty target directory."""

    _isolate_unmarked_target_root(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["project_root"] == str(tmp_path)
    assert payload["config_exists"] is False
    assert (tmp_path / ".pydex" / "state").is_dir()
    assert not (tmp_path / "pyproject.toml").exists()


def test_run_setup_initializes_bare_directory_before_project_files_exist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runtime helper should match the public setup bootstrap path."""

    _isolate_unmarked_target_root(monkeypatch, tmp_path)
    report = cli_runtime.run_setup(
        scope="project",
        compatibility_bridge_mode="off",
        start=tmp_path,
    )

    assert report.status == "ready"
    assert report.project_root == tmp_path
    assert report.config_exists is False
    assert (tmp_path / ".pydex" / "state").is_dir()
    assert not (tmp_path / "pyproject.toml").exists()


def test_setup_from_nested_directory_uses_existing_parent_project_root(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should not create a second runtime root below an existing project."""

    nested = project_repo / "src" / "pydex"
    nested.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(nested)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["project_root"] == str(project_repo)
    assert (project_repo / ".pydex" / "state").is_dir()
    assert not (nested / ".pydex").exists()


def test_setup_from_nested_directory_uses_existing_parent_git_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should reuse a bare Git parent instead of creating nested state."""

    (tmp_path / ".git").mkdir()
    nested = tmp_path / "src" / "sample"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["project_root"] == str(tmp_path)
    assert (tmp_path / ".pydex" / "state").is_dir()
    assert not (nested / ".pydex").exists()


def test_setup_passes_project_root_to_toolchain_bootstrap(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI setup integration should protect against repo-local PATH uv candidates."""

    captured: dict[str, Path | None] = {}

    def fake_bootstrap(
        *,
        cwd: Path | None = None,
        untrusted_root: Path | None = None,
    ) -> UVBootstrapReport:
        captured["cwd"] = cwd
        captured["untrusted_root"] = untrusted_root
        return UVBootstrapReport(
            status="ready",
            uv_command=("uv",),
            actions=(),
            blocked_reasons=(),
        )

    monkeypatch.setattr(
        "pydex.cli.runtime.bootstrap_uv_in_active_environment",
        fake_bootstrap,
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    assert captured == {
        "cwd": project_repo,
        "untrusted_root": project_repo,
    }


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
    assert payload["toolchain_status"] == "ready"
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


def test_setup_reports_installed_toolchain_status(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup JSON should expose uv install actions when setup bootstraps the active venv."""

    action = ToolchainCommandResult(
        name="install_uv",
        argv=("python", "-m", "pip", "install", "uv"),
        display="python -m pip install uv",
        returncode=0,
        stdout="installed",
        stderr="",
    )

    def fake_bootstrap(
        *,
        cwd: Path | None = None,
        untrusted_root: Path | None = None,
    ) -> UVBootstrapReport:
        del cwd
        del untrusted_root
        return UVBootstrapReport(
            status="installed",
            uv_command=("C:\\repo\\.venv\\Scripts\\uv.exe",),
            actions=(action,),
            blocked_reasons=(),
        )

    monkeypatch.setattr(
        "pydex.cli.runtime.bootstrap_uv_in_active_environment",
        fake_bootstrap,
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["toolchain_status"] == "installed"
    assert payload["uv_command"] == ["C:\\repo\\.venv\\Scripts\\uv.exe"]
    assert payload["toolchain_actions"][0]["name"] == "install_uv"
    assert payload["toolchain_actions"][0] == {
        "name": "install_uv",
        "display": "python -I -m pip --isolated install uv==0.11.7",
        "returncode": 0,
    }


def test_setup_blocks_when_toolchain_bootstrap_is_blocked(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should emit its report and exit non-zero when uv cannot be made ready."""

    def fake_bootstrap(
        *,
        cwd: Path | None = None,
        untrusted_root: Path | None = None,
    ) -> UVBootstrapReport:
        del cwd
        del untrusted_root
        return UVBootstrapReport(
            status="blocked",
            uv_command=None,
            actions=(),
            blocked_reasons=("activate a virtual environment first",),
        )

    monkeypatch.setattr(
        "pydex.cli.runtime.bootstrap_uv_in_active_environment",
        fake_bootstrap,
    )
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["action"] == "blocked_toolchain_bootstrap"
    assert payload["toolchain_status"] == "blocked"
    assert payload["uv_command"] is None
    assert payload["blocked_reasons"] == ["activate a virtual environment first"]


def test_setup_blocks_before_initializing_empty_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked toolchain setup should not leave a raw directory initialized."""

    def fake_bootstrap(
        *,
        cwd: Path | None = None,
        untrusted_root: Path | None = None,
    ) -> UVBootstrapReport:
        del cwd
        del untrusted_root
        return UVBootstrapReport(
            status="blocked",
            uv_command=None,
            actions=(),
            blocked_reasons=("activate a virtual environment first",),
        )

    _isolate_unmarked_target_root(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "pydex.cli.runtime.bootstrap_uv_in_active_environment",
        fake_bootstrap,
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["setup", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["action"] == "blocked_toolchain_bootstrap"
    assert payload["project_root"] == str(tmp_path)
    assert payload["plan_revision"] is None
    assert payload["next_ready_work_id"] is None
    assert not (tmp_path / ".pydex").exists()


def test_setup_plain_text_includes_toolchain_status(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plain setup output should include status, action, toolchain, and blockers."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["setup"])

    assert result.exit_code == 0
    assert "status=ready" in result.stdout
    assert "action=refreshed_current_views" in result.stdout
    assert "toolchain_status=ready" in result.stdout
    assert "uv_command=uv" in result.stdout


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
