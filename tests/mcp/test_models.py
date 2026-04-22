"""Model tests for the standalone PyDex MCP surface."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from pydex.mcp.models import (
    MCPInspectReport,
    MCPManagedFile,
    MCPOperationReport,
    MCPResourceDescriptor,
    MCPServerDescriptor,
    MCPToolDescriptor,
)


def _as_dict(payload: object) -> dict[str, Any]:
    """Return a dictionary cast for typed test assertions."""

    return cast(dict[str, Any], payload)


def test_managed_file_rejects_empty_absolute_and_escape_paths() -> None:
    """Managed file paths should stay relative to the project-local MCP root."""

    with pytest.raises(ValueError):
        MCPManagedFile(relative_path="", sha256="a", size_bytes=1)
    with pytest.raises(ValueError):
        MCPManagedFile(relative_path="../escape", sha256="a", size_bytes=1)
    with pytest.raises(ValueError):
        MCPManagedFile(relative_path=str(Path("C:/absolute")), sha256="a", size_bytes=1)


def test_report_and_descriptor_render_helpers() -> None:
    """Operator reports and descriptor helpers should serialize cleanly."""

    resource = MCPResourceDescriptor(
        uri="pydex://memory/current-work",
        name="Current Work",
        description="Derived work queues.",
    )
    tool = MCPToolDescriptor(
        name="snapshot",
        description="Return a canonical snapshot.",
        input_schema={"type": "object"},
    )
    operation = MCPOperationReport(
        action="status",
        status="present",
        project_root="C:/repo",
        runtime_root="C:/repo/.pydex",
        project_mcp_root="C:/repo/.codex/pydex/mcp",
        manifest_path="C:/repo/.pydex/mcp/install-state.json",
        servers_json_path="C:/repo/.codex/pydex/mcp/servers.json",
        installed_server_ids=["memory-state"],
        managed_files=["servers.json"],
    )
    inspect = MCPInspectReport(
        status="ready",
        project_root="C:/repo",
        runtime_root="C:/repo/.pydex",
        project_mcp_root="C:/repo/.codex/pydex/mcp",
        manifest_path="C:/repo/.pydex/mcp/install-state.json",
        servers_json_path="C:/repo/.codex/pydex/mcp/servers.json",
        installed=True,
        server_descriptors=[
            MCPServerDescriptor(
                server_id="memory-state",
                name="PyDex Memory State",
                description="Read-only current-state surface.",
                installed=True,
                resources=[resource],
                tools=[tool],
            )
        ],
    )

    assert resource.as_resource()["mimeType"] == "application/json"
    assert _as_dict(tool.as_tool()["inputSchema"])["type"] == "object"
    assert _as_dict(operation.as_dict())["status"] == "present"
    assert "server=memory-state" in operation.as_lines()
    inspect_lines = inspect.as_lines()
    assert any("server=memory-state" in line for line in inspect_lines)
    assert inspect.as_dict()["installed"] is True
