"""Plain-text and error-path tests for the packaged operator CLI."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.state.ledger import StateValidationError


def test_doctor_setup_status_resume_and_config_plain_output(
    project_repo: Path,
    codex_memory_fixture: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The plain-text operator commands should emit human-readable status lines."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(project_repo / "missing-codex-config.toml"),
    )
    runner = CliRunner()

    doctor_result = runner.invoke(app, ["doctor"])
    assert doctor_result.exit_code == 0
    assert "project_root=" in doctor_result.stdout
    assert "codex_policy_status=ready" in doctor_result.stdout

    setup_result = runner.invoke(app, ["setup", "--compatibility-bridge", "import"])
    assert setup_result.exit_code == 0
    assert "action=bootstrapped_from_codex_memory" in setup_result.stdout

    status_result = runner.invoke(app, ["status"])
    assert status_result.exit_code == 0
    assert "next_ready_work_id=work-020-operator-cli" in status_result.stdout

    resume_result = runner.invoke(app, ["resume"])
    assert resume_result.exit_code == 0
    assert "handoff_target=$develop" in resume_result.stdout

    config_result = runner.invoke(app, ["config", "show"])
    assert config_result.exit_code == 0
    assert "compatibility_bridge_mode=off" in config_result.stdout
    assert "codex_policy_status=ready" in config_result.stdout


def test_status_and_resume_report_blockers_in_plain_text(
    project_repo: Path,
    codex_memory_fixture: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked canonical work should be surfaced in plain-text status and resume output."""

    codex_memory_fixture(project_repo, work_status="blocked")
    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    setup_result = runner.invoke(app, ["setup", "--compatibility-bridge", "import"])
    assert setup_result.exit_code == 0

    status_result = runner.invoke(app, ["status"])
    assert status_result.exit_code == 0
    assert "blocker=work-020-operator-cli: Fixture packet is blocked." in status_result.stdout

    resume_result = runner.invoke(app, ["resume"])
    assert resume_result.exit_code == 0
    assert (
        "No ready packet is available because the current plan is blocked."
        in resume_result.stdout
    )


def test_launch_plain_dry_run_and_export_mode(
    project_repo: Path,
    codex_memory_fixture: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch dry-run and setup export should exercise the remaining operator branches."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)
    runner = CliRunner()

    import_result = runner.invoke(app, ["setup", "--compatibility-bridge", "import"])
    assert import_result.exit_code == 0

    export_result = runner.invoke(app, ["setup", "--compatibility-bridge", "export", "--json"])
    assert export_result.exit_code == 0
    export_payload = json.loads(export_result.stdout)
    assert export_payload["action"] == "refreshed_current_views_and_exported_codex_memory_bridge"

    dry_run_result = runner.invoke(app, ["launch", "--dry-run", "doctor"])
    assert dry_run_result.exit_code == 0
    assert "python.exe -m pydex doctor" in dry_run_result.stdout.lower()


def test_operator_error_paths_fail_cleanly(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Command wrappers should convert internal errors into clean CLI failures."""

    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    cli_app_module = importlib.import_module("pydex.cli.app")

    monkeypatch.setattr(cli_app_module, "build_doctor_report", _raise_value_error)
    doctor_result = runner.invoke(app, ["doctor"])
    assert doctor_result.exit_code == 2
    assert "boom" in doctor_result.stderr

    monkeypatch.setattr(cli_app_module, "build_status_report", _raise_state_validation_error)
    status_result = runner.invoke(app, ["status"])
    assert status_result.exit_code == 2
    assert "broken state" in status_result.stderr

    monkeypatch.setattr(cli_app_module, "build_resume_report", _raise_value_error)
    resume_result = runner.invoke(app, ["resume"])
    assert resume_result.exit_code == 2
    assert "boom" in resume_result.stderr

    monkeypatch.setattr(cli_app_module, "build_config_report", _raise_file_not_found)
    config_result = runner.invoke(app, ["config", "show"])
    assert config_result.exit_code == 2
    assert "missing project" in config_result.stderr


def test_recursive_launch_is_rejected(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch should refuse to recursively invoke another launch command."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["launch", "--json", "launch"])

    assert result.exit_code == 2
    assert "Refusing recursive launch" in result.stderr


def test_logging_error_branches_are_covered(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Logging helpers should fail cleanly on invalid handler names and serialize exceptions."""

    import logging

    from pydex.logging_config import JsonFormatter

    monkeypatch.chdir(project_repo)
    formatter = JsonFormatter()
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = logging.getLogger("test").makeRecord(
            "test",
            logging.ERROR,
            __file__,
            1,
            "failed",
            (),
            sys.exc_info(),
        )
    rendered = formatter.format(record)
    assert "\"exception\"" in rendered

    logging_config_module = importlib.import_module("pydex.logging_config")
    apply_selected_handler = cast(Any, logging_config_module)._apply_selected_handler
    with pytest.raises(ValueError):
        apply_selected_handler({"handlers": {}, "root": {}, "loggers": {}}, "missing")


def test_packaged_main_fails_cleanly_on_invalid_logging_config(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The packaged entrypoint should convert logging bootstrap errors into clean exits."""

    import pydex.cli as packaged_cli

    monkeypatch.chdir(project_repo)

    def fake_configure_logging() -> None:
        raise ValueError("invalid logging handler")

    monkeypatch.setattr(packaged_cli, "configure_logging", fake_configure_logging)

    with pytest.raises(SystemExit) as exc_info:
        packaged_cli.main()

    assert exc_info.value.code == 2


def _raise_value_error() -> None:
    raise ValueError("boom")


def _raise_state_validation_error() -> None:
    raise StateValidationError("broken state")


def _raise_file_not_found() -> None:
    raise FileNotFoundError("missing project")
