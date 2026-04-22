"""Entrypoint tests for the standalone PyDex MCP surface."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import importlib
import runpy

import pytest

import pydex.mcp as mcp_package
from pydex.mcp import MCPService
from pydex.mcp.app import _emit_report


def test_mcp_package_and_module_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The MCP package should expose the service and run the module entrypoint."""

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    mcp_app_module = importlib.import_module("pydex.mcp.app")
    monkeypatch.setattr(mcp_app_module, "main", fake_main)

    assert mcp_package.MCPService is MCPService
    runpy.run_module("pydex.mcp.__main__", run_name="__main__")

    assert captured["called"] is True


def test_mcp_emit_report_rejects_non_renderable_payload() -> None:
    """The CLI emitter should enforce the renderable report contract."""

    with pytest.raises(AttributeError):
        _emit_report(object(), json_output=False)  # type: ignore[arg-type]
