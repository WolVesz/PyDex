"""Project-local MCP installation and read-mostly state tooling for PyDex."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import TypedDict

from pydantic import ValidationError

from pydex.codex_policy import CodexPolicyService
from pydex.evidence import ValidationEvidenceService
from pydex.mcp.models import (
    MCPInspectReport,
    MCPInstalledServer,
    MCPInstallManifest,
    MCPManagedFile,
    MCPOperationReport,
    MCPResourceDescriptor,
    MCPServerDescriptor,
    MCPToolDescriptor,
)
from pydex.models.state import RepoMapRecord, StateSnapshot, WorkPacketRecord
from pydex.paths import project_runtime_root, require_auxiliary_operator_python
from pydex.state.layout import build_runtime_layout
from pydex.state.ledger import read_progress_ledger, read_repo_map, write_text_documents_atomically
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService


@dataclass(frozen=True)
class MCPLayout:
    """Resolved filesystem layout for project-local PyDex MCP tooling."""

    project_root: Path
    runtime_root: Path
    mcp_state_root: Path
    manifest_path: Path
    project_mcp_root: Path
    servers_json_path: Path


@dataclass(frozen=True)
class RenderedMCPFile:
    """One managed MCP file ready for materialization."""

    relative_path: str
    target_path: Path
    content: str


class ServerCommand(TypedDict):
    """Typed project-local server command payload for generated servers.json."""

    transport: str
    command: str
    args: list[str]
    cwd: str
    description: str


@dataclass(frozen=True)
class MCPServerCatalogEntry:
    """Static metadata for one project-local MCP surface."""

    server_id: str
    name: str
    inspect_description: str
    command_description: str
    resources: tuple[MCPResourceDescriptor, ...]
    tools: tuple[MCPToolDescriptor, ...]


MCP_SERVER_CATALOG: tuple[MCPServerCatalogEntry, ...] = (
    MCPServerCatalogEntry(
        server_id="memory-state",
        name="PyDex Memory State",
        inspect_description=(
            "Read-only views over canonical current intent, plan, work, blockers, "
            "and materialized work packets."
        ),
        command_description="Read-only current-state MCP surface for PyDex.",
        resources=(
            MCPResourceDescriptor(
                uri="pydex://memory/current-intent",
                name="Current Intent",
                description="The current accepted intent contract for the active revision.",
            ),
            MCPResourceDescriptor(
                uri="pydex://memory/current-plan",
                name="Current Plan",
                description="The current executable packet order for the active revision.",
            ),
            MCPResourceDescriptor(
                uri="pydex://memory/current-work",
                name="Current Work",
                description="The derived active, ready, blocked, and done work queues.",
            ),
            MCPResourceDescriptor(
                uri="pydex://memory/current-blockers",
                name="Current Blockers",
                description="The currently derived blockers from canonical runtime state.",
            ),
            MCPResourceDescriptor(
                uri="pydex://memory/current-snapshot",
                name="Current Snapshot",
                description="A combined snapshot of the current canonical views.",
            ),
        ),
        tools=(
            MCPToolDescriptor(
                name="snapshot",
                description="Return the full current canonical state snapshot.",
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            ),
            MCPToolDescriptor(
                name="work_packet",
                description="Return one materialized current work packet by work_id.",
                input_schema={
                    "type": "object",
                    "properties": {"work_id": {"type": "string"}},
                    "required": ["work_id"],
                    "additionalProperties": False,
                },
            ),
        ),
    ),
    MCPServerCatalogEntry(
        server_id="repo-intel",
        name="PyDex Repo Intel",
        inspect_description=(
            "Read-only repo-map, runtime-layout, and harness-summary views for the "
            "active project."
        ),
        command_description="Read-only repo-intel MCP surface for PyDex.",
        resources=(
            MCPResourceDescriptor(
                uri="pydex://repo/project",
                name="Project Info",
                description="Project-root, runtime-root, and current next-step metadata.",
            ),
            MCPResourceDescriptor(
                uri="pydex://repo/entities",
                name="Repo Entities",
                description="Latest repo-map entities for the active project.",
            ),
            MCPResourceDescriptor(
                uri="pydex://repo/harness-summary",
                name="Harness Summary",
                description="Deduplicated harness commands aggregated from the repo map.",
            ),
            MCPResourceDescriptor(
                uri="pydex://repo/runtime-layout",
                name="Runtime Layout",
                description="Resolved project, runtime, current-view, and compatibility paths.",
            ),
        ),
        tools=(
            MCPToolDescriptor(
                name="repo_entities",
                description="Filter latest repo-map entities by id, kind, status, or path prefix.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "entity_id": {"type": "string"},
                        "kind": {"type": "string"},
                        "status": {"type": "string"},
                        "path_prefix": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            ),
            MCPToolDescriptor(
                name="harness_summary",
                description="Return the deduplicated harness summary for the current repo map.",
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            ),
        ),
    ),
)

MCP_SERVER_IDS = tuple(entry.server_id for entry in MCP_SERVER_CATALOG)
_MCP_MANAGED_PATHS = frozenset({"servers.json"})


class MCPService:
    """Install, inspect, remove, and serve read-mostly project-local MCP tooling."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        runtime_root = project_runtime_root(self.runtime.layout.project_root)
        self.layout = MCPLayout(
            project_root=self.runtime.layout.project_root,
            runtime_root=runtime_root,
            mcp_state_root=runtime_root / "mcp",
            manifest_path=runtime_root / "mcp" / "install-state.json",
            project_mcp_root=self.runtime.layout.project_root / ".codex" / "pydex" / "mcp",
            servers_json_path=(
                self.runtime.layout.project_root / ".codex" / "pydex" / "mcp" / "servers.json"
            ),
        )

    def install(self, *, force: bool = False) -> MCPOperationReport:
        """Install project-local MCP server definitions for the active repo."""

        manifest_error, existing_manifest = self._load_manifest_error()
        if manifest_error is not None:
            return self._blocked_operation(
                action="install",
                blocked_reasons=[manifest_error],
                notes=[
                    "Repair or remove the malformed install-state manifest before reinstalling."
                ],
            )

        rendered_files = self._render_files()
        preflight_blockers = self._preflight_materialization(
            existing_manifest=existing_manifest,
            rendered_files=rendered_files,
            force=force,
        )
        if preflight_blockers:
            return self._blocked_operation(action="install", blocked_reasons=preflight_blockers)

        self.layout.mcp_state_root.mkdir(parents=True, exist_ok=True)
        manifest = self._build_manifest(
            installed_at=(
                existing_manifest.installed_at if existing_manifest is not None else _utc_now()
            ),
            rendered_files=rendered_files,
        )
        writes = [(file.target_path, file.content) for file in rendered_files]
        writes.append(
            (
                self.layout.manifest_path,
                manifest.model_dump_json(indent=2, exclude_defaults=True, exclude_none=True)
                + "\n",
            )
        )
        write_text_documents_atomically(writes)
        return MCPOperationReport(
            action="install",
            status="installed",
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            manifest_path=str(self.layout.manifest_path),
            servers_json_path=str(self.layout.servers_json_path),
            installed_server_ids=[entry.server_id for entry in manifest.installed_servers],
            managed_files=[entry.relative_path for entry in manifest.managed_files],
            blocked_reasons=[],
            notes=[
                "MCP install is explicit, project-local, and reversible.",
                (
                    "The installed servers are read-mostly and derive their answers from "
                    "canonical state."
                ),
            ],
        )

    def remove(self, *, force: bool = False) -> MCPOperationReport:
        """Remove project-local MCP server definitions when ownership is intact."""

        manifest_error, manifest = self._load_manifest_error()
        if manifest_error is not None:
            return self._blocked_operation(
                action="remove",
                blocked_reasons=[manifest_error],
                notes=["PyDex will not remove files when install ownership cannot be trusted."],
            )
        if manifest is None:
            if self.layout.servers_json_path.exists():
                return self._blocked_operation(
                    action="remove",
                    blocked_reasons=[
                        "A project-local servers.json exists but no PyDex MCP manifest owns it."
                    ],
                    notes=[
                        "PyDex refuses to remove unmanaged project-local MCP config implicitly."
                    ],
                )
            return MCPOperationReport(
                action="remove",
                status="absent",
                project_root=str(self.layout.project_root),
                runtime_root=str(self.layout.runtime_root),
                project_mcp_root=str(self.layout.project_mcp_root),
                manifest_path=str(self.layout.manifest_path),
                servers_json_path=str(self.layout.servers_json_path),
                installed_server_ids=[],
                managed_files=[],
                blocked_reasons=[],
                notes=["No installed project-local PyDex MCP definitions were found."],
            )

        blocked_reasons = self._manifest_ownership_blockers(manifest)
        managed_paths: list[Path] = []
        managed_files: list[str] = []
        for entry in manifest.managed_files:
            target_path = _resolve_managed_path(self.layout.project_mcp_root, entry.relative_path)
            managed_files.append(entry.relative_path)
            if not target_path.exists():
                continue
            if _digest_path(target_path) != entry.sha256 and not force:
                blocked_reasons.append(
                    f"Refusing to remove locally modified PyDex-owned MCP file: "
                    f"{entry.relative_path}."
                )
                continue
            managed_paths.append(target_path)

        if blocked_reasons:
            return self._blocked_operation(
                action="remove",
                blocked_reasons=blocked_reasons,
                notes=["PyDex refuses to remove MCP files when manifest ownership is incomplete."],
                installed_server_ids=[entry.server_id for entry in manifest.installed_servers],
                managed_files=managed_files,
            )

        for target_path in managed_paths:
            if target_path.exists():
                target_path.unlink()
        if self.layout.manifest_path.exists():
            self.layout.manifest_path.unlink()
        _prune_empty_directories(self.layout.project_mcp_root, stop_at=self.layout.project_root)
        _prune_empty_directories(self.layout.mcp_state_root, stop_at=self.layout.runtime_root)
        return MCPOperationReport(
            action="remove",
            status="removed",
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            manifest_path=str(self.layout.manifest_path),
            servers_json_path=str(self.layout.servers_json_path),
            installed_server_ids=[entry.server_id for entry in manifest.installed_servers],
            managed_files=managed_files,
            blocked_reasons=[],
            notes=["Project-local MCP definitions were removed without mutating canonical state."],
        )

    def status(self) -> MCPOperationReport:
        """Inspect project-local MCP installation ownership for the active repo."""

        manifest_error, manifest = self._load_manifest_error()
        if manifest_error is not None:
            return self._blocked_operation(
                action="status",
                blocked_reasons=[manifest_error],
                notes=["PyDex treats malformed install-state as blocked instead of guessing."],
            )

        if manifest is None:
            if self.layout.servers_json_path.exists():
                return self._blocked_operation(
                    action="status",
                    blocked_reasons=[
                        "A project-local servers.json exists but no PyDex MCP manifest owns it."
                    ],
                )
            return MCPOperationReport(
                action="status",
                status="absent",
                project_root=str(self.layout.project_root),
                runtime_root=str(self.layout.runtime_root),
                project_mcp_root=str(self.layout.project_mcp_root),
                manifest_path=str(self.layout.manifest_path),
                servers_json_path=str(self.layout.servers_json_path),
                installed_server_ids=[],
                managed_files=[],
                blocked_reasons=[],
                notes=["No project-local PyDex MCP installation is currently present."],
            )

        blocked_reasons = self._manifest_ownership_blockers(manifest)
        managed_files: list[str] = []
        for entry in manifest.managed_files:
            target_path = _resolve_managed_path(self.layout.project_mcp_root, entry.relative_path)
            managed_files.append(entry.relative_path)
            if not target_path.exists():
                blocked_reasons.append(f"Managed MCP file is missing: {entry.relative_path}.")
                continue
            if _digest_path(target_path) != entry.sha256:
                blocked_reasons.append(
                    f"Managed MCP file was modified outside PyDex: {entry.relative_path}."
                )

        try:
            operator_python = require_auxiliary_operator_python(self.layout.project_root)
            expected_files = self._render_files(operator_python)
        except FileNotFoundError as exc:
            blocked_reasons.append(str(exc))
        else:
            expected_by_path = {
                file.relative_path: _digest_rendered_text(file.content)
                for file in expected_files
            }
            for entry in manifest.managed_files:
                expected_digest = expected_by_path.get(entry.relative_path)
                if expected_digest is None:
                    blocked_reasons.append(
                        "Installed MCP manifest contains an unexpected managed file: "
                        f"{entry.relative_path}."
                    )
                    continue
                target_path = _resolve_managed_path(
                    self.layout.project_mcp_root,
                    entry.relative_path,
                )
                if target_path.exists() and _digest_path(target_path) != expected_digest:
                    blocked_reasons.append(
                        "Installed MCP file no longer matches the current checkout-local "
                        f"operator runtime for this checkout: {entry.relative_path}."
                    )

        return MCPOperationReport(
            action="status",
            status="blocked" if blocked_reasons else "present",
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            manifest_path=str(self.layout.manifest_path),
            servers_json_path=str(self.layout.servers_json_path),
            installed_server_ids=[entry.server_id for entry in manifest.installed_servers],
            managed_files=managed_files,
            blocked_reasons=blocked_reasons,
            notes=[
                "Installed MCP servers are read-mostly and derive data from canonical state.",
                f"Configured servers file: {self.layout.servers_json_path}",
            ],
        )

    def inspect(self, server_id: str | None = None) -> MCPInspectReport:
        """Inspect the available project-local MCP surfaces without mutating state."""

        if server_id is not None and server_id not in MCP_SERVER_IDS:
            return MCPInspectReport(
                status="blocked",
                project_root=str(self.layout.project_root),
                runtime_root=str(self.layout.runtime_root),
                project_mcp_root=str(self.layout.project_mcp_root),
                manifest_path=str(self.layout.manifest_path),
                servers_json_path=str(self.layout.servers_json_path),
                selected_server_id=server_id,
                installed=False,
                server_descriptors=[],
                blocked_reasons=[f"Unknown MCP server: {server_id!r}."],
                notes=[],
            )

        manifest_error, manifest = self._load_manifest_error()
        blocked_reasons = [manifest_error] if manifest_error is not None else []
        installed_server_ids: set[str] = set()
        if manifest is not None:
            installed_server_ids = {str(entry.server_id) for entry in manifest.installed_servers}
        descriptors = self.server_descriptors(installed_server_ids=installed_server_ids)
        if server_id is not None:
            descriptors = [entry for entry in descriptors if entry.server_id == server_id]
        return MCPInspectReport(
            status="blocked" if blocked_reasons else "ready",
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            manifest_path=str(self.layout.manifest_path),
            servers_json_path=str(self.layout.servers_json_path),
            selected_server_id=server_id,
            installed=manifest is not None,
            server_descriptors=descriptors,
            blocked_reasons=blocked_reasons,
            notes=[
                "These surfaces are read-mostly and recompute answers from canonical state.",
                (
                    "Install creates only project-local server definitions; serving itself "
                    "writes nothing."
                ),
            ],
        )

    def server_descriptors(
        self,
        *,
        installed_server_ids: set[str] | None = None,
    ) -> list[MCPServerDescriptor]:
        """Return the available MCP server descriptors for this project."""

        installed = installed_server_ids or set()
        return [
            MCPServerDescriptor(
                server_id=entry.server_id,  # type: ignore[arg-type]
                name=entry.name,
                description=entry.inspect_description,
                installed=entry.server_id in installed,
                resources=list(entry.resources),
                tools=list(entry.tools),
            )
            for entry in MCP_SERVER_CATALOG
        ]

    def read_resource(self, server_id: str, uri: str) -> dict[str, object]:
        """Return one resource payload for the requested server and URI."""

        if server_id == "memory-state":
            return self._read_memory_resource(uri, self.runtime.derive_current_views_read_only())
        if server_id == "repo-intel":
            return self._read_repo_resource(uri)
        raise ValueError(f"Unknown MCP server: {server_id!r}.")

    def call_tool(
        self,
        server_id: str,
        name: str,
        arguments: dict[str, object],
    ) -> dict[str, object]:
        """Return one read-only tool payload for the requested server."""

        if server_id == "memory-state":
            return self._call_memory_tool(
                name,
                arguments,
                self.runtime.derive_current_views_read_only(),
            )
        if server_id == "repo-intel":
            return self._call_repo_tool(name, arguments)
        raise ValueError(f"Unknown MCP server: {server_id!r}.")

    def _read_memory_resource(self, uri: str, snapshot: StateSnapshot) -> dict[str, object]:
        if uri == "pydex://memory/current-intent":
            return snapshot.intent.model_dump(mode="json")
        if uri == "pydex://memory/current-plan":
            return snapshot.plan.model_dump(mode="json")
        if uri == "pydex://memory/current-work":
            return snapshot.work.model_dump(mode="json")
        if uri == "pydex://memory/current-blockers":
            return snapshot.blockers.model_dump(mode="json")
        if uri == "pydex://memory/current-snapshot":
            return snapshot.model_dump(mode="json")
        raise ValueError(f"Unknown resource for memory-state: {uri}.")

    def _read_repo_resource(self, uri: str) -> dict[str, object]:
        snapshot = self.runtime.derive_current_views_read_only()
        if uri == "pydex://repo/project":
            codex_policy_report = CodexPolicyService(self.layout.project_root).inspect()
            evidence = ValidationEvidenceService(
                self.layout.project_root
            ).posture_for_packets(
                _current_evidence_packets(snapshot, self.runtime.layout.project_root)
            )
            return {
                "project_root": str(self.layout.project_root),
                "runtime_root": str(self.layout.runtime_root),
                "compatibility_root": str(self.runtime.layout.compatibility_root),
                "plan_revision": snapshot.plan.plan_revision,
                "next_ready_work_id": snapshot.work.next_ready_work_id,
                "codex_policy_status": codex_policy_report.status,
                "codex_policy_blocked_reasons": list(codex_policy_report.blocked_reasons),
                "codex_policy_workflow_profiles": dict(codex_policy_report.workflow_profiles),
                "evidence_ready": evidence.evidence_ready,
                "missing_evidence": evidence.missing_evidence,
                "stale_evidence": evidence.stale_evidence,
                "reusable_evidence": evidence.reusable_evidence,
            }
        if uri == "pydex://repo/entities":
            return {
                "entities": [
                    entry.model_dump(mode="json") for entry in self._latest_repo_entities()
                ]
            }
        if uri == "pydex://repo/harness-summary":
            return self._harness_summary()
        if uri == "pydex://repo/runtime-layout":
            return {
                "project_root": str(self.layout.project_root),
                "runtime_root": str(self.layout.runtime_root),
                "current_root": str(self.runtime.layout.current_root),
                "state_root": str(self.runtime.layout.state_root),
                "compatibility_root": str(self.runtime.layout.compatibility_root),
            }
        raise ValueError(f"Unknown resource for repo-intel: {uri}.")

    def _call_memory_tool(
        self,
        name: str,
        arguments: dict[str, object],
        snapshot: StateSnapshot,
    ) -> dict[str, object]:
        if name == "snapshot":
            return snapshot.model_dump(mode="json")
        if name == "work_packet":
            raw_work_id = arguments.get("work_id")
            if not isinstance(raw_work_id, str) or not raw_work_id.strip():
                raise ValueError("`work_packet` requires a non-empty string `work_id`.")
            for packet in self._materialized_packets(snapshot):
                if packet.work_id == raw_work_id:
                    return packet.model_dump(mode="json")
            raise ValueError(f"No current work packet matches {raw_work_id!r}.")
        raise ValueError(f"Unknown tool for memory-state: {name}.")

    def _call_repo_tool(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
        self.runtime.derive_current_views_read_only()
        if name == "repo_entities":
            entities = self._latest_repo_entities()
            entity_id = arguments.get("entity_id")
            kind = arguments.get("kind")
            status = arguments.get("status")
            path_prefix = arguments.get("path_prefix")
            if entity_id is not None and not isinstance(entity_id, str):
                raise ValueError("`entity_id` must be a string when provided.")
            if kind is not None and not isinstance(kind, str):
                raise ValueError("`kind` must be a string when provided.")
            if status is not None and not isinstance(status, str):
                raise ValueError("`status` must be a string when provided.")
            if path_prefix is not None and not isinstance(path_prefix, str):
                raise ValueError("`path_prefix` must be a string when provided.")
            filtered = [
                entry
                for entry in entities
                if (entity_id is None or entry.entity_id == entity_id)
                and (kind is None or entry.kind == kind)
                and (status is None or entry.status == status)
                and (path_prefix is None or _path_matches_prefix(entry.path, path_prefix))
            ]
            return {"entities": [entry.model_dump(mode="json") for entry in filtered]}
        if name == "harness_summary":
            return self._harness_summary()
        raise ValueError(f"Unknown tool for repo-intel: {name}.")

    def _materialized_packets(self, snapshot: StateSnapshot) -> list[WorkPacketRecord]:
        progress = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        return materialize_current_packets(snapshot, progress)

    def _latest_repo_entities(self) -> list[RepoMapRecord]:
        repo_map_path = self.runtime.layout.ledger_path("repo-map")
        if not repo_map_path.is_file():
            raise ValueError(
                "Canonical repo-map state is incomplete. Repair `.pydex/state/repo-map.jsonl` "
                "before serving repo-intel reads."
            )
        records = read_repo_map(repo_map_path)
        latest_by_id: dict[str, RepoMapRecord] = {}
        for record in records:
            latest_by_id[record.entity_id] = record
        return sorted(
            latest_by_id.values(),
            key=lambda entry: (entry.path.replace("\\", "/"), entry.entity_id),
        )

    def _harness_summary(self) -> dict[str, object]:
        commands: list[str] = []
        entities: list[dict[str, object]] = []
        for record in self._latest_repo_entities():
            if record.harness:
                entities.append(
                    {
                        "entity_id": record.entity_id,
                        "path": record.path,
                        "harness": list(record.harness),
                    }
                )
            for command in record.harness:
                if command and command not in commands:
                    commands.append(command)
        return {"commands": commands, "entity_count": len(entities), "entities": entities}

    def _render_files(
        self,
        operator_python: Path | None = None,
    ) -> list[RenderedMCPFile]:
        document = self._servers_document(operator_python)
        return [
            RenderedMCPFile(
                relative_path="servers.json",
                target_path=self.layout.servers_json_path,
                content=json.dumps(document, indent=2, sort_keys=True) + "\n",
            )
        ]

    def _servers_document(
        self,
        operator_python: Path | None = None,
    ) -> dict[str, object]:
        return {
            "mcpServers": self._server_commands(operator_python),
            "notes": [
                "Project-local MCP config generated by PyDex.",
                "These servers are read-mostly and derive from canonical state.",
            ],
        }

    def _server_commands(
        self,
        operator_python: Path | None = None,
    ) -> dict[str, ServerCommand]:
        python_executable = operator_python or require_auxiliary_operator_python(
            self.layout.project_root
        )
        project_root = str(self.layout.project_root)
        return {
            entry.server_id: {
                "transport": "stdio",
                "command": str(python_executable),
                "args": [
                    "-m",
                    "pydex.mcp",
                    "serve",
                    "--server",
                    entry.server_id,
                    "--project-root",
                    project_root,
                ],
                "cwd": project_root,
                "description": entry.command_description,
            }
            for entry in MCP_SERVER_CATALOG
        }

    def _build_manifest(
        self,
        *,
        installed_at: datetime,
        rendered_files: list[RenderedMCPFile],
    ) -> MCPInstallManifest:
        return MCPInstallManifest(
            installed_at=installed_at,
            updated_at=_utc_now(),
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            servers_json_path=str(self.layout.servers_json_path),
            managed_files=[
                MCPManagedFile(
                    relative_path=file.relative_path,
                    sha256=_digest_rendered_text(file.content),
                    size_bytes=len(_rendered_text_bytes(file.content)),
                )
                for file in rendered_files
            ],
            installed_servers=[
                MCPInstalledServer(
                    server_id=entry.server_id,  # type: ignore[arg-type]
                    name=entry.name,
                )
                for entry in MCP_SERVER_CATALOG
            ],
        )

    def _load_manifest_error(self) -> tuple[str | None, MCPInstallManifest | None]:
        if not self.layout.manifest_path.is_file():
            return None, None
        try:
            return None, MCPInstallManifest.model_validate_json(
                self.layout.manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError, ValidationError) as exc:
            message = (
                "The PyDex MCP install-state manifest is malformed and cannot be trusted. "
                f"Inspect {self.layout.manifest_path}: {exc}"
            )
            return message, None

    def _preflight_materialization(
        self,
        *,
        existing_manifest: MCPInstallManifest | None,
        rendered_files: list[RenderedMCPFile],
        force: bool,
    ) -> list[str]:
        blockers: list[str] = []
        manifest_by_path = (
            {entry.relative_path: entry for entry in existing_manifest.managed_files}
            if existing_manifest is not None
            else {}
        )
        if existing_manifest is not None:
            blockers.extend(self._manifest_ownership_blockers(existing_manifest))
        for file in rendered_files:
            desired_digest = _digest_rendered_text(file.content)
            existing_record = manifest_by_path.get(file.relative_path)
            if existing_record is None and file.target_path.exists():
                blockers.append(
                    f"Refusing to overwrite unmanaged project-local MCP file at {file.target_path}."
                )
                continue
            if existing_record is None or not file.target_path.exists():
                continue
            current_digest = _digest_path(file.target_path)
            if current_digest != existing_record.sha256 and not force:
                blockers.append(
                    f"Refusing to overwrite locally modified PyDex-owned MCP file: "
                    f"{file.relative_path}."
                )
                continue
            if current_digest == desired_digest:
                continue
        return blockers

    def _manifest_ownership_blockers(self, manifest: MCPInstallManifest) -> list[str]:
        managed_paths = {entry.relative_path for entry in manifest.managed_files}
        missing_paths = sorted(_MCP_MANAGED_PATHS.difference(managed_paths))
        unexpected_paths = sorted(managed_paths.difference(_MCP_MANAGED_PATHS))
        blockers: list[str] = []
        if missing_paths:
            blockers.append(
                "The PyDex MCP install-state manifest is incomplete and no longer owns "
                f"required managed files: {', '.join(missing_paths)}."
            )
        if unexpected_paths:
            blockers.append(
                "The PyDex MCP install-state manifest contains unexpected managed files: "
                f"{', '.join(unexpected_paths)}."
            )
        return blockers

    def _blocked_operation(
        self,
        *,
        action: str,
        blocked_reasons: list[str],
        notes: list[str] | None = None,
        installed_server_ids: list[str] | None = None,
        managed_files: list[str] | None = None,
    ) -> MCPOperationReport:
        return MCPOperationReport(
            action=action,  # type: ignore[arg-type]
            status="blocked",
            project_root=str(self.layout.project_root),
            runtime_root=str(self.layout.runtime_root),
            project_mcp_root=str(self.layout.project_mcp_root),
            manifest_path=str(self.layout.manifest_path),
            servers_json_path=str(self.layout.servers_json_path),
            installed_server_ids=installed_server_ids or [],
            managed_files=managed_files or [],
            blocked_reasons=blocked_reasons,
            notes=notes or [],
        )


def _resolve_managed_path(project_mcp_root: Path, relative_path: str) -> Path:
    """Resolve a managed relative path and ensure it stays within the MCP asset root."""

    candidate = (project_mcp_root / relative_path).resolve(strict=False)
    root = project_mcp_root.resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"Managed MCP path escapes the project MCP root: {relative_path}."
        ) from exc
    return candidate


def _path_matches_prefix(candidate_path: str, path_prefix: str) -> bool:
    """Return whether a repo-map path is contained under the requested prefix."""

    candidate_parts = _normalized_path_parts(candidate_path)
    prefix_parts = _normalized_path_parts(path_prefix)
    if not prefix_parts:
        return True
    if len(prefix_parts) > len(candidate_parts):
        return False
    return candidate_parts[: len(prefix_parts)] == prefix_parts


def _normalized_path_parts(value: str) -> tuple[str, ...]:
    """Return normalized comparable path segments for repo-intel filtering."""

    normalized = PurePosixPath(value.replace("\\", "/"))
    return tuple(part for part in normalized.parts if part not in {"", "."})


def _current_evidence_packets(
    snapshot: StateSnapshot,
    project_root: Path,
) -> list[WorkPacketRecord]:
    """Return active and next-ready packets for scoped evidence posture."""

    layout = build_runtime_layout(project_root)
    progress = read_progress_ledger(layout.ledger_path("progress-ledger"))
    packets = materialize_current_packets(snapshot, progress)
    target_work_ids = [*snapshot.work.active_work_ids, *snapshot.work.blocked_work_ids]
    if snapshot.work.next_ready_work_id is not None:
        target_work_ids.append(snapshot.work.next_ready_work_id)
    target_set = set(target_work_ids)
    return [packet for packet in packets if packet.work_id in target_set]


def _digest_rendered_text(payload: str) -> str:
    """Return the SHA-256 digest for text as written by the current platform."""

    return hashlib.sha256(_rendered_text_bytes(payload)).hexdigest()


def _rendered_text_bytes(payload: str) -> bytes:
    """Return the bytes written by the shared text writer on the current platform."""

    normalized = payload.replace("\r\n", "\n").replace("\r", "\n")
    if os.linesep != "\n":
        normalized = normalized.replace("\n", os.linesep)
    return normalized.encode("utf-8")


def _digest_path(path: Path) -> str:
    """Return the SHA-256 digest for an on-disk file."""

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _prune_empty_directories(path: Path, *, stop_at: Path) -> None:
    """Remove empty directories from ``path`` upward until ``stop_at``."""

    current = path
    stop = stop_at.resolve(strict=False)
    while True:
        resolved = current.resolve(strict=False)
        if resolved == stop:
            return
        try:
            current.rmdir()
        except OSError:
            return
        parent = current.parent
        if parent == current:
            return
        current = parent


def _utc_now() -> datetime:
    """Return the current UTC time."""

    return datetime.now(tz=UTC)
