"""Entrypoint and text-path tests for the asset installer."""

from __future__ import annotations

import importlib
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.assets import app

asset_app_module = importlib.import_module("pydex.assets.app")


def test_refresh_command_renders_text_output(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refresh should succeed on unchanged owned assets with plain-text output."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0

    result = runner.invoke(app, ["refresh"])

    assert result.exit_code == 0
    assert "action=refresh" in result.stdout


def test_status_command_renders_text_output(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should render plain-text output for installed assets."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0

    result = runner.invoke(app, ["status"])

    assert result.exit_code == 0
    assert "action=status" in result.stdout


def test_asset_app_main_invokes_typer_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The asset app main entrypoint should call the Typer app object."""

    called = {"value": False}

    def fake_app() -> None:
        called["value"] = True

    monkeypatch.setattr(asset_app_module, "app", fake_app)

    asset_app_module.main()

    assert called["value"] is True


def test_asset_module_entrypoint_invokes_main(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Running `python -m pydex.assets` should delegate to the asset main entrypoint."""

    called = {"value": False}

    def fake_main() -> None:
        called["value"] = True

    monkeypatch.setattr(asset_app_module, "main", fake_main)

    runpy.run_module("pydex.assets", run_name="__main__")

    assert called["value"] is True


def test_python_m_entrypoint_executes_real_asset_commands(
    asset_repo: Path,
) -> None:
    """The documented `python -m pydex.assets` surface should work end to end."""

    install_result = subprocess.run(
        [sys.executable, "-m", "pydex.assets", "install", "--json"],
        cwd=asset_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert install_result.returncode == 0
    install_payload = json.loads(install_result.stdout)
    assert install_payload["action"] == "install"

    status_result = subprocess.run(
        [sys.executable, "-m", "pydex.assets", "status", "--json"],
        cwd=asset_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert status_result.returncode == 0
    status_payload = json.loads(status_result.stdout)
    assert status_payload["installed"] is True

    refresh_result = subprocess.run(
        [sys.executable, "-m", "pydex.assets", "refresh", "--json"],
        cwd=asset_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert refresh_result.returncode == 0
    refresh_payload = json.loads(refresh_result.stdout)
    assert refresh_payload["action"] == "refresh"

    remove_result = subprocess.run(
        [sys.executable, "-m", "pydex.assets", "remove", "--json"],
        cwd=asset_repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert remove_result.returncode == 0
    remove_payload = json.loads(remove_result.stdout)
    assert remove_payload["installed"] is False
