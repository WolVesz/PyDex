"""Compatibility tests for the legacy flat CLI module."""

from __future__ import annotations

import importlib.util
import runpy
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest
from typer.testing import CliRunner


def test_legacy_flat_cli_module_still_reports_foundation_paths(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shadowed flat CLI module should remain importable for compatibility."""

    module = cast(Any, _load_legacy_cli_module())
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(module.app, ["doctor"])

    assert result.exit_code == 0
    assert "project_root=" in result.stdout
    assert "runtime_state_root=" in result.stdout


def test_legacy_flat_cli_main_handles_missing_logging_config() -> None:
    """The legacy module-level main should still ignore missing logging config."""

    module = cast(Any, _load_legacy_cli_module())
    called = False

    def fake_configure_logging() -> None:
        raise FileNotFoundError("missing logging config")

    def fake_app() -> None:
        nonlocal called
        called = True

    module.configure_logging = fake_configure_logging
    module.app = fake_app

    module.main()

    assert called is True


def test_legacy_flat_cli_supports_version_and_python_m_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The flat compatibility module should still expose the historic entry surface."""

    module = cast(Any, _load_legacy_cli_module())
    result = CliRunner().invoke(module.app, ["--version"])

    assert result.exit_code == 0
    assert "0.1.0a0" in result.stdout

    called = False

    def fake_main() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(sys.modules["pydex.cli"], "main", fake_main)
    runpy.run_module("pydex.__main__", run_name="__main__")
    assert called is True


def test_cli_package_supports_python_m_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The packaged CLI should support `python -m pydex.cli`."""

    called = False

    def fake_main() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(sys.modules["pydex.cli"], "main", fake_main)
    runpy.run_module("pydex.cli", run_name="__main__")

    assert called is True


def _load_legacy_cli_module() -> ModuleType:
    module_path = Path(__file__).resolve().parents[2] / "src" / "pydex" / "cli.py"
    spec = importlib.util.spec_from_file_location("pydex_flat_cli_compat", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
