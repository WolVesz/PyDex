"""CLI behavior tests for the PyDex package foundation."""

from __future__ import annotations

import runpy
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pydex.cli as cli_module
from pydex.cli import app, build_doctor_report


def test_build_doctor_report_uses_project_layout(tmp_path: Path) -> None:
    """The doctor report should resolve project-owned paths from the repo root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")

    report = build_doctor_report(tmp_path / "src")

    assert report.project_root == tmp_path
    assert report.logging_config == tmp_path / "config" / "logging.yaml"
    assert report.runtime_state_root == tmp_path / ".pydex"


def test_doctor_command_reports_foundation_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The doctor command should print the key package-foundation paths."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "project_root=" in result.stdout
    assert "logging_config=" in result.stdout
    assert "runtime_state_root=" in result.stdout


def test_main_invokes_typer_application(monkeypatch: pytest.MonkeyPatch) -> None:
    """The module-level main function should configure logging and delegate to Typer."""

    configured = False
    called = False

    def fake_configure_logging() -> None:
        nonlocal configured
        configured = True

    def fake_app() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_module, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(cli_module, "app", fake_app)

    cli_module.main()

    assert configured is True
    assert called is True


def test_main_ignores_missing_logging_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """The module-level main function should continue when logging config is absent."""

    called = False

    def fake_configure_logging() -> None:
        raise FileNotFoundError("missing logging config")

    def fake_app() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_module, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(cli_module, "app", fake_app)

    cli_module.main()

    assert called is True


def test_main_exits_cleanly_for_invalid_logging_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The module-level main function should surface invalid logging YAML cleanly."""

    called = False

    def fake_configure_logging() -> None:
        raise ValueError("Logging config at config/logging.yaml is not valid YAML.")

    def fake_app() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_module, "configure_logging", fake_configure_logging)
    monkeypatch.setattr(cli_module, "app", fake_app)

    with pytest.raises(SystemExit) as exc:
        cli_module.main()

    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert called is False
    assert "not valid YAML" in captured.err


def test_python_m_entrypoint_calls_cli_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """The package should support ``python -m pydex``."""

    called = False

    def fake_main() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(cli_module, "main", fake_main)

    runpy.run_module("pydex.__main__", run_name="__main__")

    assert called is True


def test_version_option_prints_package_version() -> None:
    """The version option should short-circuit normal command execution."""

    runner = CliRunner()
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert "0.1.0a0" in result.stdout
