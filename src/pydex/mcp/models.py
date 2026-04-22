"""Typed models for PyDex MCP installation and read-mostly server surfaces."""

from __future__ import annotations

from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _empty_string_list() -> list[str]:
    """Return an empty list of strings with a concrete type."""

    return []


def _empty_managed_files() -> list[MCPManagedFile]:
    """Return an empty managed-file list with a concrete type."""

    return []


def _empty_servers() -> list[MCPInstalledServer]:
    """Return an empty installed-server list with a concrete type."""

    return []


def _empty_resources() -> list[MCPResourceDescriptor]:
    """Return an empty resource list with a concrete type."""

    return []


def _empty_tools() -> list[MCPToolDescriptor]:
    """Return an empty tool list with a concrete type."""

    return []


def _empty_server_descriptors() -> list[MCPServerDescriptor]:
    """Return an empty server-descriptor list with a concrete type."""

    return []


class MCPManagedFile(BaseModel):
    """One project-local file managed by the PyDex MCP installer."""

    model_config = ConfigDict(extra="forbid")

    relative_path: str
    sha256: str
    size_bytes: int

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        """Require a non-empty relative path contained under the managed root."""

        if not value.strip():
            raise ValueError("Managed MCP paths must not be empty.")
        posix_path = PurePosixPath(value.replace("\\", "/"))
        windows_path = PureWindowsPath(value)
        if posix_path.is_absolute() or windows_path.is_absolute():
            raise ValueError("Managed MCP paths must be relative.")
        if any(part in {"", ".", ".."} for part in posix_path.parts):
            raise ValueError("Managed MCP paths must stay within the MCP root.")
        return value


class MCPInstalledServer(BaseModel):
    """One installed project-local MCP server definition."""

    model_config = ConfigDict(extra="forbid")

    server_id: Literal["memory-state", "repo-intel"]
    name: str
    transport: Literal["stdio"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=_empty_string_list)


class MCPInstallManifest(BaseModel):
    """Durable install-state manifest for project-local PyDex MCP services."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    installed_at: datetime
    updated_at: datetime
    project_root: str
    runtime_root: str
    project_mcp_root: str
    servers_json_path: str
    managed_files: list[MCPManagedFile] = Field(default_factory=_empty_managed_files)
    installed_servers: list[MCPInstalledServer] = Field(default_factory=_empty_servers)


class MCPOperationReport(BaseModel):
    """Operator-facing report for install, remove, and status actions."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["install", "remove", "status"]
    status: Literal["installed", "removed", "present", "absent", "blocked"]
    project_root: str
    runtime_root: str
    project_mcp_root: str
    manifest_path: str
    servers_json_path: str
    installed_server_ids: list[str] = Field(default_factory=_empty_string_list)
    managed_files: list[str] = Field(default_factory=_empty_string_list)
    blocked_reasons: list[str] = Field(default_factory=_empty_string_list)
    notes: list[str] = Field(default_factory=_empty_string_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"action={self.action}",
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_root={self.runtime_root}",
            f"project_mcp_root={self.project_mcp_root}",
            f"manifest_path={self.manifest_path}",
            f"servers_json_path={self.servers_json_path}",
        ]
        lines.extend(f"server={entry}" for entry in self.installed_server_ids)
        lines.extend(f"managed_file={entry}" for entry in self.managed_files)
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines


class MCPResourceDescriptor(BaseModel):
    """One read-only MCP resource exposed by PyDex."""

    model_config = ConfigDict(extra="forbid")

    uri: str
    name: str
    description: str
    mime_type: Literal["application/json"] = "application/json"

    def as_resource(self) -> dict[str, object]:
        """Return the MCP wire representation for this resource."""

        return {
            "uri": self.uri,
            "name": self.name,
            "description": self.description,
            "mimeType": self.mime_type,
        }


class MCPToolDescriptor(BaseModel):
    """One read-mostly MCP tool exposed by PyDex."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)

    def as_tool(self) -> dict[str, object]:
        """Return the MCP wire representation for this tool."""

        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class MCPServerDescriptor(BaseModel):
    """One discoverable PyDex MCP server surface."""

    model_config = ConfigDict(extra="forbid")

    server_id: Literal["memory-state", "repo-intel"]
    name: str
    description: str
    installed: bool
    resources: list[MCPResourceDescriptor] = Field(default_factory=_empty_resources)
    tools: list[MCPToolDescriptor] = Field(default_factory=_empty_tools)


class MCPInspectReport(BaseModel):
    """Operator-facing inspection report for the available MCP surfaces."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "blocked"]
    project_root: str
    runtime_root: str
    project_mcp_root: str
    manifest_path: str
    servers_json_path: str
    selected_server_id: str | None = None
    installed: bool
    server_descriptors: list[MCPServerDescriptor] = Field(default_factory=_empty_server_descriptors)
    blocked_reasons: list[str] = Field(default_factory=_empty_string_list)
    notes: list[str] = Field(default_factory=_empty_string_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"runtime_root={self.runtime_root}",
            f"project_mcp_root={self.project_mcp_root}",
            f"selected_server_id={self.selected_server_id}",
            f"installed={self.installed}",
        ]
        for descriptor in self.server_descriptors:
            lines.append(
                f"server={descriptor.server_id} installed={descriptor.installed} "
                f"resources={len(descriptor.resources)} tools={len(descriptor.tools)}"
            )
        lines.extend(f"blocked={entry}" for entry in self.blocked_reasons)
        lines.extend(f"note={entry}" for entry in self.notes)
        return lines
