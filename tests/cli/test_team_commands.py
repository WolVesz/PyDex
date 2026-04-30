"""CLI tests for the PyDex team command surface."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.models.state import WorkPacketRecord
from pydex.state.ledger import read_progress_ledger, write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService
from pydex.worktrees import WorktreeService
from tests.orchestration.conftest import seed_team_runtime


def test_team_plan_reports_selected_wave_json(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI plan surface should report the selected worker wave."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)

    result = CliRunner().invoke(app, ["team", "plan", "--max-workers", "2", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert [entry["work_id"] for entry in payload["selected_packets"]] == [
        "work-100-alpha",
        "work-110-beta",
    ]
    assert [entry["packet_status"] for entry in payload["selected_packets"]] == ["ready", "ready"]


def test_team_plan_blocks_fast_mode_policy(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team workflow commands should not proceed when Codex Fast mode is configured."""

    seed_team_runtime(orchestration_repo)
    codex_config = orchestration_repo / "codex-config.toml"
    codex_config.write_text('service_tier = "fast"\n', encoding="utf-8")
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))
    monkeypatch.chdir(orchestration_repo)

    result = CliRunner().invoke(app, ["team", "plan", "--json"])

    assert result.exit_code == 2
    assert "Codex policy blocks this workflow" in result.stderr
    assert "service_tier selects fast" in result.stderr


def test_team_provision_and_status_report_worktrees(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provisioning through the CLI should create durable worktree state."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()

    provision_result = runner.invoke(
        app,
        ["team", "provision", "--max-workers", "2", "--json"],
    )

    assert provision_result.exit_code == 0
    provision_payload = json.loads(provision_result.stdout)
    assert provision_payload["status"] == "provisioned"
    assert len(provision_payload["provisioned_worktrees"]) == 2

    status_result = runner.invoke(app, ["team", "status", "--json"])

    assert status_result.exit_code == 0
    status_payload = json.loads(status_result.stdout)
    assert {entry["work_id"] for entry in status_payload["entries"]} == {
        "work-100-alpha",
        "work-110-beta",
    }


def test_team_close_force_returns_closed_json(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The close surface should return a structured closed report when forced."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()
    provision_result = runner.invoke(
        app,
        ["team", "provision", "--max-workers", "1", "--json"],
    )
    assert provision_result.exit_code == 0

    close_result = runner.invoke(
        app,
        ["team", "close", "--work-id", "work-100-alpha", "--force", "--json"],
    )

    assert close_result.exit_code == 0
    payload = json.loads(close_result.stdout)
    assert payload["status"] == "closed"
    assert payload["closed_worktree"]["work_id"] == "work-100-alpha"
    snapshot = RuntimeStateService(orchestration_repo).derive_current_views()
    assert "work-100-alpha" in snapshot.work.blocked_work_ids

    status_result = runner.invoke(app, ["team", "status", "--json"])

    assert status_result.exit_code == 0
    status_payload = json.loads(status_result.stdout)
    assert status_payload["entries"] == []
    assert status_payload["status"] == "ready"


def test_team_inspect_and_plan_return_serial_fallback_without_error(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serial fallback should remain a successful operator result."""

    seed_team_runtime(orchestration_repo, parallel_candidates=False)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()

    inspect_result = runner.invoke(app, ["team", "inspect", "--json"])
    plan_result = runner.invoke(app, ["team", "plan", "--json"])

    assert inspect_result.exit_code == 0
    assert plan_result.exit_code == 0
    assert json.loads(inspect_result.stdout)["status"] == "serial_fallback"
    assert json.loads(plan_result.stdout)["status"] == "serial_fallback"


def test_team_inspect_blocks_when_an_active_lane_exists(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should fail closed when orchestration already has an active lane."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()
    provision_result = runner.invoke(app, ["team", "provision", "--max-workers", "1", "--json"])
    assert provision_result.exit_code == 0

    inspect_result = runner.invoke(app, ["team", "inspect", "--json"])

    assert inspect_result.exit_code == 1
    payload = json.loads(inspect_result.stdout)
    assert payload["status"] == "blocked"
    assert any("active packet already exists" in reason for reason in payload["blocked_reasons"])


def test_team_close_blocks_without_force_when_lane_is_active(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close should fail closed when the lane is still active and force is absent."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()
    provision_result = runner.invoke(app, ["team", "provision", "--max-workers", "1", "--json"])
    assert provision_result.exit_code == 0

    close_result = runner.invoke(app, ["team", "close", "--work-id", "work-100-alpha", "--json"])

    assert close_result.exit_code == 1
    payload = json.loads(close_result.stdout)
    assert payload["status"] == "blocked"
    assert "still active" in payload["blocked_reasons"][0]


def test_team_status_blocks_when_a_recorded_worktree_disappears(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when an active recorded worktree is missing on disk."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)
    runner = CliRunner()
    provision_result = runner.invoke(app, ["team", "provision", "--max-workers", "1", "--json"])
    assert provision_result.exit_code == 0
    provision_payload = json.loads(provision_result.stdout)
    worktree_path = Path(provision_payload["provisioned_worktrees"][0]["path"])
    shutil.rmtree(worktree_path)

    status_result = runner.invoke(app, ["team", "status", "--json"])

    assert status_result.exit_code == 1
    payload = json.loads(status_result.stdout)
    assert payload["status"] == "blocked"
    assert "no longer exists" in payload["blocked_reasons"][0]


def test_team_plan_rejects_relative_scope_escape(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI planning should fail closed on relative scope traversal outside the repo."""

    seed_team_runtime(orchestration_repo)
    _append_packet(
        orchestration_repo,
        _packet("work-200-escape", allowed_write_paths=["../outside/**"]),
    )
    monkeypatch.chdir(orchestration_repo)

    result = CliRunner().invoke(
        app,
        ["team", "plan", "--work-id", "work-200-escape", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert any(
        "no concrete allowed write-scope roots" in reason.lower()
        for reason in payload["blocked_reasons"]
    )


def test_team_plan_rejects_disguised_system_scope_alias(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI planning should reject canonical runtime paths hidden behind relative aliases."""

    seed_team_runtime(orchestration_repo)
    _append_packet(
        orchestration_repo,
        _packet(
            "work-210-system-alias",
            allowed_write_paths=["docs/../.pydex/state/**", "docs/../.codex-memory/**"],
        ),
    )
    monkeypatch.chdir(orchestration_repo)

    result = CliRunner().invoke(
        app,
        ["team", "plan", "--work-id", "work-210-system-alias", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert any(
        "no concrete allowed write-scope roots" in reason.lower()
        for reason in payload["blocked_reasons"]
    )


def test_team_plan_blocks_when_git_startup_fails(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI planning should fail closed when git is unavailable at branch resolution time."""

    seed_team_runtime(orchestration_repo)
    monkeypatch.chdir(orchestration_repo)

    def _raise_branch_error(self: WorktreeService) -> str:
        _ = self
        raise FileNotFoundError("git missing")

    monkeypatch.setattr(WorktreeService, "current_branch", _raise_branch_error)

    result = CliRunner().invoke(app, ["team", "plan", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == ["git missing"]


def _append_packet(project_root: Path, packet: WorkPacketRecord) -> None:
    """Append one packet to the canonical progress ledger and refresh current views."""

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(packet)
    write_model_ledgers_atomically([(progress_path, progress)])
    runtime.write_current_views()


def _packet(
    work_id: str,
    *,
    allowed_write_paths: list[str],
) -> WorkPacketRecord:
    """Build a ready packet for CLI orchestration tests."""

    return WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id=work_id,
        status="queued",
        title=f"Title for {work_id}",
        objective=f"Objective for {work_id}",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=[],
        handoff_target="pydex develop",
        why_now="Needed now",
        deliverables=["deliverable"],
        acceptance_criteria=["acceptance"],
        allowed_write_paths=allowed_write_paths,
        forbidden_write_paths=[".pydex/**"],
        validation_commands=["uv run pytest -q"],
        branch_policy="always isolate",
        worktree_policy="required",
        parallel_safe=True,
        parallelization_rationale="Disjoint scope",
        worker_count_limit=1,
        merge_priority="normal",
        integration_strategy="merge",
        stop_conditions=["stop"],
        escalation_questions=[],
        supported_imperatives=["safety"],
        intent_refs=["intent-1"],
        done_evidence=["evidence"],
    )
