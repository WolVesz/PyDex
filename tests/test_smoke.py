"""Smoke tests for the initialized project baseline."""

import logging
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    import tomli as tomllib  # type: ignore[import-not-found]

from pydex.logging_config import JsonFormatter

PROJECT_ROOT = Path(__file__).resolve().parents[1]

def test_pyproject_contains_core_validation_sections() -> None:
    """Require Ruff, Pyright, and pytest configuration in the initialized repo."""
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:
        data = tomllib.load(handle)
    tool = data.get("tool", {})
    assert "ruff" in tool
    assert "pyright" in tool
    assert "pytest" in tool

def test_runtime_config_files_exist() -> None:
    """Require the shared logging and operator config files."""
    assert (PROJECT_ROOT / "config" / "logging.yaml").exists()
    assert (PROJECT_ROOT / "config" / "pydex.yaml").exists()

def test_logging_helpers_cover_dev_and_exception_paths() -> None:
    """Exercise the generated logging helper so the scaffold passes coverage."""
    formatter = JsonFormatter()
    record = logging.LogRecord(
        "pydex", logging.INFO, __file__, 10, "ready", (), None
    )
    record.correlation_id = "corr-123"
    rendered = formatter.format(record)
    assert '"correlation_id": "corr-123"' in rendered
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        exc_info = sys.exc_info()
    exc_record = logging.LogRecord(
        "pydex", logging.ERROR, __file__, 20, "boom", (), exc_info
    )
    assert '"exception":' in formatter.format(exc_record)
