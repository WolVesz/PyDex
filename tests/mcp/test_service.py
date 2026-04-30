"""Service tests for project-local PyDex MCP tooling."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from pydex.mcp.service import MCPService
from pydex.models.state import RepoMapRecord, WorkStatusRecord
from pydex.state.ledger import read_progress_ledger, read_repo_map, write_model_ledgers_atomically
from tests.mcp.conftest import seed_mcp_runtime, write_minimal_mcp_project


def _as_dict(payload: object) -> dict[str, Any]:
    """Return a dictionary cast for typed test assertions."""

    return cast(dict[str, Any], payload)


def test_install_status_remove_roundtrip(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project-local MCP install should be explicit, inspectable, and reversible."""

    monkeypatch.chdir(mcp_repo)
    operator_python = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.parent.mkdir(parents=True, exist_ok=True)
    operator_python.write_text("", encoding="utf-8")
    service = MCPService()

    install_report = service.install()
    assert install_report.status == "installed"
    assert install_report.installed_server_ids == ["memory-state", "repo-intel"]
    assert (mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json").is_file()
    assert (mcp_repo / ".pydex" / "mcp" / "install-state.json").is_file()
    assert not (mcp_repo / ".pydex" / "assets").exists()
    managed_files = sorted(
        path.relative_to(mcp_repo / ".codex" / "pydex").as_posix()
        for path in (mcp_repo / ".codex" / "pydex").rglob("*")
        if path.is_file()
    )
    assert managed_files == ["mcp/servers.json"]

    status_report = service.status()
    assert status_report.status == "present"

    remove_report = service.remove()
    assert remove_report.status == "removed"
    assert not (mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json").exists()
    assert not (mcp_repo / ".codex" / "pydex").exists()
    assert not (mcp_repo / ".pydex" / "mcp").exists()


def test_install_keeps_catalog_surfaces_in_sync(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install, inspect, and servers.json should all derive from the same server catalog."""

    monkeypatch.chdir(mcp_repo)
    operator_python = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.parent.mkdir(parents=True, exist_ok=True)
    operator_python.write_text("", encoding="utf-8")
    service = MCPService()

    assert service.install().status == "installed"
    inspect_report = service.inspect()
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    servers = json.loads(servers_path.read_text(encoding="utf-8"))["mcpServers"]

    descriptor_ids = [entry.server_id for entry in inspect_report.server_descriptors]
    manifest_ids = [entry["server_id"] for entry in manifest["installed_servers"]]

    assert descriptor_ids == ["memory-state", "repo-intel"]
    assert descriptor_ids == manifest_ids
    assert list(servers) == descriptor_ids
    assert set(manifest["installed_servers"][0]) == {"server_id", "name"}
    assert ".pydex" in servers["memory-state"]["command"]
    assert "operator" in servers["memory-state"]["command"]


def test_install_and_status_allow_repo_local_venv_fallback(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP install should accept a repo-local `.venv` when packaged operator is absent."""

    monkeypatch.chdir(mcp_repo)
    operator_python = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()
    venv_python = mcp_repo / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True, exist_ok=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_true(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr("pydex.paths._interpreter_supports_pydex_module", probe_true)

    service = MCPService()
    install_report = service.install()
    status_report = service.status()
    servers = json.loads(
        (mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json").read_text(encoding="utf-8")
    )["mcpServers"]

    assert install_report.status == "installed"
    assert status_report.status == "present"
    assert ".venv" in servers["memory-state"]["command"]


def test_install_fails_closed_without_any_local_auxiliary_interpreter(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should refuse to generate MCP commands without any local auxiliary interpreter."""

    monkeypatch.chdir(mcp_repo)
    operator_python = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()
    venv_python = mcp_repo / ".venv" / "Scripts" / "python.exe"
    if venv_python.exists():
        venv_python.unlink()

    with pytest.raises(FileNotFoundError, match="checkout-local auxiliary interpreter"):
        MCPService().install()


def test_status_blocks_when_local_operator_runtime_is_missing(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed if no auxiliary interpreter remains for the installed config."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"
    operator_python = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()

    report = service.status()

    assert report.status == "blocked"
    assert any(
        "checkout-local auxiliary interpreter" in reason for reason in report.blocked_reasons
    )


def test_install_blocks_incomplete_manifest_ownership(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should fail closed when the MCP manifest omits servers.json ownership."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.install()

    assert report.status == "blocked"
    assert any("manifest is incomplete" in reason for reason in report.blocked_reasons)


def test_status_blocks_incomplete_manifest_ownership(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when the MCP manifest omits servers.json ownership."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.status()

    assert report.status == "blocked"
    assert any("manifest is incomplete" in reason for reason in report.blocked_reasons)


def test_remove_blocks_incomplete_manifest_ownership(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail closed when the MCP manifest omits servers.json ownership."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.remove()

    assert report.status == "blocked"
    assert any("manifest is incomplete" in reason for reason in report.blocked_reasons)
    assert (mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json").is_file()


def test_status_blocks_unmanaged_servers_file(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project-local servers file without a manifest should fail closed."""

    monkeypatch.chdir(mcp_repo)
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    servers_path.parent.mkdir(parents=True, exist_ok=True)
    servers_path.write_text("{}", encoding="utf-8")

    report = MCPService().status()
    remove_report = MCPService().remove()

    assert report.status == "blocked"
    assert report.blocked_reasons
    assert remove_report.status == "blocked"


def test_install_blocks_malformed_manifest(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A malformed install-state manifest should block rather than be overwritten silently."""

    monkeypatch.chdir(mcp_repo)
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{not json}\n", encoding="utf-8")

    report = MCPService().install()

    assert report.status == "blocked"
    assert "malformed" in report.blocked_reasons[0]


def test_manifest_decode_failures_block_all_operations(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Undecodable manifest bytes should fail closed through the structured blocked path."""

    monkeypatch.chdir(mcp_repo)
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_bytes(b"\xff\xfe\x00")

    service = MCPService()

    assert service.install().status == "blocked"
    assert service.status().status == "blocked"
    assert service.inspect().status == "blocked"
    assert service.remove().status == "blocked"


def test_inspect_returns_available_server_descriptors(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should describe both read-mostly servers without requiring installation."""

    monkeypatch.chdir(mcp_repo)

    report = MCPService().inspect()

    assert report.status == "ready"
    assert [entry.server_id for entry in report.server_descriptors] == [
        "memory-state",
        "repo-intel",
    ]
    assert report.server_descriptors[0].tools[0].name == "snapshot"


def test_memory_state_views_recompute_from_canonical_state(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Memory-state should derive fresh answers from canonical ledgers, not cached files."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()

    before = _as_dict(service.call_tool("memory-state", "snapshot", {}))
    assert before["work"]["next_ready_work_id"] == "work-080-mcp-state-tooling"

    progress_path = mcp_repo / ".pydex" / "state" / "progress-ledger.jsonl"
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkStatusRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_status",
            work_id="work-080-mcp-state-tooling",
            status="blocked",
            summary="Blocked for testing.",
            plan_revision="plan-r1",
            validation_state="blocked",
            actor="pytest",
        )
    )
    write_model_ledgers_atomically([(progress_path, progress)])

    after = _as_dict(service.call_tool("memory-state", "snapshot", {}))
    assert after["work"]["next_ready_work_id"] is None
    blockers = _as_dict(service.read_resource("memory-state", "pydex://memory/current-blockers"))
    assert blockers["blockers"][0]["work_id"] == "work-080-mcp-state-tooling"


def test_memory_state_reads_fail_closed_without_bootstrapping_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read-only MCP requests should not create runtime state implicitly."""

    write_minimal_mcp_project(tmp_path)
    monkeypatch.chdir(tmp_path)

    service = MCPService()

    with pytest.raises(ValueError):
        service.read_resource("memory-state", "pydex://memory/current-snapshot")

    assert not (tmp_path / ".pydex").exists()


def test_repo_intel_reads_fail_closed_without_bootstrapping_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repo-intel reads should also fail closed instead of fabricating empty state."""

    write_minimal_mcp_project(tmp_path)
    monkeypatch.chdir(tmp_path)

    service = MCPService()

    with pytest.raises(ValueError):
        service.read_resource("repo-intel", "pydex://repo/entities")
    with pytest.raises(ValueError):
        service.read_resource("repo-intel", "pydex://repo/runtime-layout")
    with pytest.raises(ValueError):
        service.call_tool("repo-intel", "harness_summary", {})

    assert not (tmp_path / ".pydex").exists()


def test_memory_state_work_packet_returns_materialized_packet(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The work-packet tool should expose the full current packet payload."""

    monkeypatch.chdir(mcp_repo)

    payload = _as_dict(
        MCPService().call_tool(
            "memory-state",
            "work_packet",
            {"work_id": "work-080-mcp-state-tooling"},
        )
    )

    assert payload["title"] == "Implement MCP state tooling"
    assert payload["validation_commands"] == ["uv run pytest tests/mcp -q --no-cov"]


def test_repo_intel_filters_entities_and_harness_summary(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repo-intel should filter latest repo-map entities and summarize harnesses."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()

    entities = _as_dict(
        service.call_tool(
            "repo-intel",
            "repo_entities",
            {"kind": "module", "path_prefix": "src/pydex/mcp"},
        )
    )
    summary = _as_dict(service.call_tool("repo-intel", "harness_summary", {}))

    assert len(entities["entities"]) == 1
    assert entities["entities"][0]["entity_id"] == "mcp-service"
    assert "uv run pytest tests/mcp -q --no-cov" in summary["commands"]


def test_repo_intel_path_prefix_excludes_sibling_paths(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Path-prefix filtering should compare normalized path segments, not raw strings."""

    monkeypatch.chdir(mcp_repo)
    repo_map_path = mcp_repo / ".pydex" / "state" / "repo-map.jsonl"

    records = read_repo_map(repo_map_path)
    records.append(
        RepoMapRecord(
            timestamp=datetime.now(tz=UTC),
            entity_id="mcpx-service",
            kind="module",
            status="planned",
            path="src/pydex/mcpx/service.py",
            summary="Sibling module that should not match the MCP prefix.",
        )
    )
    write_model_ledgers_atomically([(repo_map_path, records)])

    payload = _as_dict(
        MCPService().call_tool(
            "repo-intel",
            "repo_entities",
            {"kind": "module", "path_prefix": "src/pydex/mcp"},
        )
    )

    assert [entry["entity_id"] for entry in payload["entities"]] == ["mcp-service"]


def test_remove_blocks_modified_servers_file(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail closed when the owned servers file is edited manually."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"

    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    payload = json.loads(servers_path.read_text(encoding="utf-8"))
    payload["notes"].append("manual edit")
    servers_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.remove()

    assert report.status == "blocked"
    assert report.blocked_reasons


def test_remove_absent_and_status_block_on_malformed_manifest(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should report absent state, and malformed manifests should fail closed."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.remove().status == "absent"

    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("{not json}\n", encoding="utf-8")

    assert service.status().status == "blocked"
    assert service.inspect().status == "blocked"
    assert service.remove().status == "blocked"


def test_install_blocks_stale_managed_manifest_entries(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should fail closed when the manifest owns stale files outside the bundle."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()
    assert service.install().status == "installed"

    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["managed_files"].append(
        {
            "relative_path": "extra.json",
            "sha256": "abc",
            "size_bytes": 3,
        }
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    report = service.install()

    assert report.status == "blocked"
    assert "unexpected managed files" in report.blocked_reasons[0]


def test_resource_and_tool_errors_fail_cleanly(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown server ids and invalid tool arguments should fail closed."""

    monkeypatch.chdir(mcp_repo)
    service = MCPService()

    with pytest.raises(ValueError):
        service.read_resource("missing", "pydex://repo/project")
    with pytest.raises(ValueError):
        service.call_tool("missing", "snapshot", {})
    with pytest.raises(ValueError):
        service.call_tool("memory-state", "work_packet", {})
    with pytest.raises(ValueError):
        service.call_tool("repo-intel", "repo_entities", {"kind": 3})
    with pytest.raises(ValueError):
        service.call_tool("repo-intel", "missing", {})


def test_install_uses_checkout_local_operator_when_runtime_state_is_shared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worktree-local MCP installs should point at the active checkout operator path."""

    owner_root = tmp_path / "owner"
    mcp_repo = owner_root / "worktrees" / "lane-a"
    owner_root.mkdir(parents=True)
    mcp_repo.mkdir(parents=True)
    (owner_root / "pyproject.toml").write_text("[project]\nname='owner'\n", encoding="utf-8")
    write_minimal_mcp_project(mcp_repo)
    pointer_path = mcp_repo / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")
    seed_mcp_runtime(mcp_repo)
    monkeypatch.chdir(mcp_repo)
    local_operator = mcp_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_operator = owner_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_operator.parent.mkdir(parents=True, exist_ok=True)
    owner_operator.write_text("", encoding="utf-8")
    local_operator.write_text("", encoding="utf-8")

    report = MCPService().install()

    assert report.status == "installed"
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    servers = json.loads(servers_path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["memory-state"]["command"] == str(local_operator)
    assert servers["memory-state"]["command"] != str(owner_operator)


def test_repo_resources_cover_project_and_runtime_layout(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repo resources should expose project metadata and runtime layout details."""

    monkeypatch.chdir(mcp_repo)
    monkeypatch.setenv(
        "PYDEX_CODEX_CONFIG_PATH",
        str(mcp_repo / "missing-codex-config.toml"),
    )
    service = MCPService()

    project_payload = _as_dict(service.read_resource("repo-intel", "pydex://repo/project"))
    layout_payload = _as_dict(service.read_resource("repo-intel", "pydex://repo/runtime-layout"))

    assert project_payload["next_ready_work_id"] == "work-080-mcp-state-tooling"
    assert project_payload["codex_policy_status"] == "ready"
    assert project_payload["codex_policy_workflow_profiles"]["review"] == "qa"
    assert {
        "evidence_ready",
        "missing_evidence",
        "stale_evidence",
        "reusable_evidence",
    } <= project_payload.keys()
    assert project_payload["evidence_ready"] is False
    assert project_payload["missing_evidence"] > 0
    assert layout_payload["current_root"].endswith(".pydex\\current")
