"""Repository-integrity tests for repo-carried runtime artifacts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from pydex.assets.service import AssetInstallService
from pydex.hooks.service import HookService
from pydex.integration.service import IntegrationService
from pydex.mcp.service import MCPService
from pydex.state.service import RuntimeStateService

_REVIEW_HANDOFFS = {"$recursive-review-qa", "pydex review"}


def test_repo_carried_current_views_match_canonical_runtime_state() -> None:
    """Repo-carried `.pydex/current` views should match canonical replay from live ledgers."""

    repo_root = _repo_root()
    if not (repo_root / ".pydex" / "state").is_dir():
        pytest.skip("Repo-carried runtime artifacts are not available in this test environment.")

    snapshot = RuntimeStateService(repo_root).derive_current_views_read_only()
    current_root = repo_root / ".pydex" / "current"
    current_intent = json.loads((current_root / "current-intent.json").read_text(encoding="utf-8"))
    current_plan = json.loads((current_root / "current-plan.json").read_text(encoding="utf-8"))
    current_work = json.loads((current_root / "current-work.json").read_text(encoding="utf-8"))
    current_blockers = json.loads(
        (current_root / "current-blockers.json").read_text(encoding="utf-8")
    )

    assert _without_generated_at(current_intent) == _without_generated_at(
        snapshot.intent.model_dump(mode="json")
    )
    assert _without_generated_at(current_plan) == _without_generated_at(
        snapshot.plan.model_dump(mode="json")
    )
    assert _without_generated_at(current_work) == _without_generated_at(
        snapshot.work.model_dump(mode="json")
    )
    assert _without_generated_at(current_blockers) == _without_generated_at(
        snapshot.blockers.model_dump(mode="json")
    )


def test_repo_carried_review_signoff_artifacts_match_terminal_release_scope() -> None:
    """Repo-level release signoff should cover the completed authoritative packet set."""

    repo_root = _repo_root()
    review_root = repo_root / ".pydex" / "review"
    current_root = repo_root / ".pydex" / "current"
    if not review_root.is_dir() or not current_root.is_dir():
        pytest.skip("Repo-carried review artifacts are not available in this test environment.")

    current_work = json.loads((current_root / "current-work.json").read_text(encoding="utf-8"))
    current_plan = json.loads((current_root / "current-plan.json").read_text(encoding="utf-8"))
    latest_pass = json.loads((review_root / "latest-pass.json").read_text(encoding="utf-8"))
    latest_release = json.loads(
        (review_root / "latest-release-pass.json").read_text(encoding="utf-8")
    )
    history_entries = [
        json.loads(line)
        for line in (review_root / "pass-history.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    terminal_review_work_id = next(
        packet["work_id"]
        for packet in reversed(current_plan["packets"])
        if packet["handoff_target"] in _REVIEW_HANDOFFS
    )

    assert current_work["next_ready_work_id"] is None
    assert current_work["active_work_ids"] == []
    assert current_work["ready_work_ids"] == []
    assert current_work["blocked_work_ids"] == []
    assert latest_pass["status"] == "clean"
    assert latest_release["status"] == "clean"
    assert latest_release["work_id"] == terminal_review_work_id
    assert latest_release["out_of_scope_findings"] == []
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in latest_release["notes"]
    )
    for work_id in current_work["done_work_ids"]:
        assert f"scope_packet={work_id}" in latest_release["notes"]
    assert latest_pass["latest_pass_path"].endswith(".pydex/review/latest-pass.json")
    assert history_entries[-1]["status"] == "clean"
    assert history_entries[-1]["work_id"] == terminal_review_work_id
    assert history_entries[-1]["latest_pass_path"].endswith(".pydex/review/latest-pass.json")


def test_repo_carried_workflow_artifacts_match_live_services() -> None:
    """Repo-carried workflow artifacts should stay coherent with live services."""

    repo_root = _repo_root()
    runtime_root = repo_root / ".pydex"
    required_paths = (
        runtime_root / "integration" / "current-plan.json",
        runtime_root / "assets" / "ownership-manifest.json",
        runtime_root / "hooks" / "install-state.json",
        repo_root / ".codex" / "pydex" / "hooks" / "hooks.json",
        runtime_root / "mcp" / "install-state.json",
        repo_root / ".codex" / "pydex" / "mcp" / "servers.json",
        runtime_root / "notifications" / "latest-event.json",
        runtime_root / "notifications" / "latest-scan.json",
        runtime_root / "notifications" / "history.jsonl",
    )
    if not runtime_root.is_dir() or any(not path.is_file() for path in required_paths):
        pytest.skip("Repo-carried runtime artifacts are not available in this test environment.")

    integration_payload = json.loads(
        (runtime_root / "integration" / "current-plan.json").read_text(encoding="utf-8")
    )
    integration_report = IntegrationService(repo_root).inspect_current_integration()
    assert integration_payload == integration_report.model_dump(mode="json")

    asset_manifest_path = runtime_root / "assets" / "ownership-manifest.json"
    asset_manifest = json.loads(asset_manifest_path.read_text(encoding="utf-8"))
    asset_report = AssetInstallService(repo_root).status()
    assert asset_report.installed is True
    assert asset_manifest["project_asset_root"] == str(asset_report.project_asset_root)
    for entry in asset_manifest["owned_files"]:
        target_path = asset_report.project_asset_root / Path(entry["relative_target_path"])
        assert target_path.is_file()
        assert entry["sha256"] == _sha256_path(target_path)

    hook_manifest_path = runtime_root / "hooks" / "install-state.json"
    hook_manifest = json.loads(hook_manifest_path.read_text(encoding="utf-8"))
    hooks_json_path = repo_root / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_payload = json.loads(hooks_json_path.read_text(encoding="utf-8"))
    hook_report = HookService(repo_root).status()
    assert hook_report.status == "present"
    assert hook_manifest["managed_files"][0]["relative_path"] == "hooks.json"
    assert hook_manifest["managed_files"][0]["sha256"] == _sha256_path(hooks_json_path)
    assert (
        hook_manifest["command"]
        == hooks_payload["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    )

    mcp_manifest_path = runtime_root / "mcp" / "install-state.json"
    mcp_manifest = json.loads(mcp_manifest_path.read_text(encoding="utf-8"))
    servers_json_path = repo_root / ".codex" / "pydex" / "mcp" / "servers.json"
    servers_payload = json.loads(servers_json_path.read_text(encoding="utf-8"))
    mcp_report = MCPService(repo_root).status()
    assert mcp_report.status == "present"
    assert [entry["server_id"] for entry in mcp_manifest["installed_servers"]] == list(
        servers_payload["mcpServers"]
    )
    assert mcp_manifest["managed_files"][0]["relative_path"] == "servers.json"
    assert mcp_manifest["managed_files"][0]["sha256"] == _sha256_path(servers_json_path)

    latest_event = json.loads(
        (runtime_root / "notifications" / "latest-event.json").read_text(encoding="utf-8")
    )
    latest_scan = json.loads(
        (runtime_root / "notifications" / "latest-scan.json").read_text(encoding="utf-8")
    )
    history_entries = [
        json.loads(line)
        for line in (runtime_root / "notifications" / "history.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert history_entries
    assert latest_event["notification_id"] == history_entries[-1]["notification_id"]
    assert latest_scan["reports"][-1]["notification_id"] == latest_event["notification_id"]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _sha256_path(path: Path) -> str:
    """Return the SHA-256 digest for one repo-carried runtime artifact."""

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _without_generated_at(payload: dict[str, Any]) -> dict[str, Any]:
    """Remove generated-at fields from derived view comparisons."""

    return {key: value for key, value in payload.items() if key != "generated_at"}
