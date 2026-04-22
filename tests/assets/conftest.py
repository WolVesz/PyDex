"""Shared fixtures for asset-install tests."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def asset_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for asset tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path
