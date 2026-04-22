"""Service tests for conservative team orchestration."""

from __future__ import annotations

from pathlib import Path

import pytest

from pydex.models.state import WorkPacketRecord, WorktreeRecord
from pydex.orchestration.service import TeamOrchestrationService
from pydex.state.ledger import read_progress_ledger, read_session_ledger, read_worktree_ledger
from pydex.state.service import RuntimeStateService
from pydex.workflows.develop.service import DevelopWorkflowService, ValidationExecution

from .conftest import seed_team_runtime


def test_plan_current_wave_selects_only_disjoint_parallel_packets(
    orchestration_repo: Path,
) -> None:
    """The orchestration plan should keep only safe disjoint parallel packets."""

    seed_team_runtime(orchestration_repo)

    report = TeamOrchestrationService(orchestration_repo).plan_current_wave(max_workers=3)

    assert report.status == "ready"
    assert [entry.work_id for entry in report.selected_packets] == [
        "work-100-alpha",
        "work-110-beta",
    ]
    rejected = {entry.work_id: entry.selection_reasons for entry in report.rejected_packets}
    assert "work-120-overlap" in rejected
    assert any("overlap" in reason.lower() for reason in rejected["work-120-overlap"])
    assert rejected["work-130-serial"] == ["Packet is not marked parallel-safe."]


def test_plan_current_wave_falls_back_to_serial_when_no_parallel_candidates(
    orchestration_repo: Path,
) -> None:
    """The planner should recommend serial execution when no safe wave exists."""

    seed_team_runtime(orchestration_repo, parallel_candidates=False)

    report = TeamOrchestrationService(orchestration_repo).inspect_current_wave()

    assert report.status == "serial_fallback"
    assert report.serial_fallback_work_id == "work-100-alpha"
    assert report.selected_packets == []


def test_inspect_and_plan_do_not_mutate_durable_ledgers(orchestration_repo: Path) -> None:
    """Read-only orchestration commands should not append runtime state."""

    seed_team_runtime(orchestration_repo)
    runtime = RuntimeStateService(orchestration_repo)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    session_path = runtime.layout.ledger_path("session-ledger")
    worktree_path = runtime.layout.ledger_path("worktree-ledger")
    before_progress = len(read_progress_ledger(progress_path))
    before_sessions = len(read_session_ledger(session_path))
    before_worktrees = len(read_worktree_ledger(worktree_path))

    service = TeamOrchestrationService(orchestration_repo)
    inspect_report = service.inspect_current_wave(max_workers=1)
    plan_report = service.plan_current_wave(max_workers=1)

    assert inspect_report.status == "ready"
    assert plan_report.status == "ready"
    assert len(read_progress_ledger(progress_path)) == before_progress
    assert len(read_session_ledger(session_path)) == before_sessions
    assert len(read_worktree_ledger(worktree_path)) == before_worktrees


def test_provision_current_wave_creates_worktrees_and_shared_runtime_pointer(
    orchestration_repo: Path,
) -> None:
    """Provisioning should create worktrees and point them at shared canonical state."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)

    report = service.provision_current_wave(max_workers=2)

    assert report.status == "provisioned"
    assert [entry.work_id for entry in report.provisioned_worktrees] == [
        "work-100-alpha",
        "work-110-beta",
    ]
    pointer_path = Path(report.provisioned_worktrees[0].path) / ".pydex" / "shared-root.txt"
    assert pointer_path.read_text(encoding="utf-8").strip() == str(orchestration_repo)
    worktree_runtime = RuntimeStateService(Path(report.provisioned_worktrees[0].path))
    assert worktree_runtime.layout.runtime_root == orchestration_repo / ".pydex"
    assert worktree_runtime.layout.project_root == Path(report.provisioned_worktrees[0].path)

    snapshot = RuntimeStateService(orchestration_repo).derive_current_views()
    assert snapshot.work.active_work_ids == ["work-100-alpha", "work-110-beta"]
    worktree_ledger = [
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(orchestration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord)
    ]
    assert [entry.work_id for entry in worktree_ledger] == ["work-100-alpha", "work-110-beta"]


def test_close_worktree_blocks_active_packet_without_force(orchestration_repo: Path) -> None:
    """Closing an active lane should fail closed unless the operator forces it."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    provision = service.provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    close_report = service.close_worktree(work_id="work-100-alpha")

    assert close_report.status == "blocked"
    assert "still active" in close_report.blocked_reasons[0]


def test_force_close_worktree_blocks_packet_and_removes_registration(
    orchestration_repo: Path,
) -> None:
    """Force-close should remove the worktree and append durable close provenance."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    provision = service.provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"
    provisioned_path = Path(provision.provisioned_worktrees[0].path)

    close_report = service.close_worktree(work_id="work-100-alpha", force=True)

    assert close_report.status == "closed"
    assert close_report.closed_worktree is not None
    assert close_report.closed_worktree.git_registered is False
    assert not provisioned_path.exists()

    snapshot = RuntimeStateService(orchestration_repo).derive_current_views()
    assert "work-100-alpha" in snapshot.work.blocked_work_ids
    worktree_ledger = [
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(orchestration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord)
    ]
    assert any(
        entry.work_id == "work-100-alpha" and entry.event == "close"
        for entry in worktree_ledger
    )
    session_ledger = read_session_ledger(
        RuntimeStateService(orchestration_repo).layout.ledger_path("session-ledger")
    )
    assert any(
        entry.event == "team_close" and entry.summary == "Closed worktree for work-100-alpha."
        for entry in session_ledger
    )


def test_owner_repo_cannot_complete_a_worktree_backed_active_packet(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutating develop actions must run from the packet's provisioned checkout."""

    seed_team_runtime(orchestration_repo)
    provision = TeamOrchestrationService(orchestration_repo).provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    def _no_changed_paths(_service: DevelopWorkflowService) -> tuple[list[str], list[str]]:
        return [], []

    def _passing_validation(
        _service: DevelopWorkflowService,
        _packet: WorkPacketRecord,
    ) -> tuple[list[ValidationExecution], list[str]]:
        return (
            [
                ValidationExecution(
                    name="tests",
                    display="uv run pytest tests/orchestration -q --no-cov",
                    argv=["uv", "run", "pytest", "tests/orchestration", "-q", "--no-cov"],
                    returncode=0,
                    stdout="ok",
                    stderr="",
                )
            ],
            [],
        )

    monkeypatch.setattr(
        DevelopWorkflowService,
        "_collect_changed_paths",
        _no_changed_paths,
    )
    monkeypatch.setattr(
        DevelopWorkflowService,
        "_run_validation_commands",
        _passing_validation,
    )

    report = DevelopWorkflowService(orchestration_repo).complete_current_work(
        work_id="work-100-alpha",
        summary="Completed alpha from the owner repo.",
    )

    assert report.status == "blocked"
    assert "active worktree" in report.blocked_reasons[0]
    snapshot = RuntimeStateService(orchestration_repo).derive_current_views()
    assert "work-100-alpha" in snapshot.work.active_work_ids


def test_owner_repo_cannot_block_a_worktree_backed_active_packet(
    orchestration_repo: Path,
) -> None:
    """Owner-root blocking must fail when the packet is owned by an active worktree."""

    seed_team_runtime(orchestration_repo)
    provision = TeamOrchestrationService(orchestration_repo).provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    report = DevelopWorkflowService(orchestration_repo).block_current_work(
        work_id="work-100-alpha",
        summary="Blocked alpha from the owner repo.",
        reasons=["Wrong checkout."],
    )

    assert report.status == "blocked"
    assert "active worktree" in report.blocked_reasons[0]
    snapshot = RuntimeStateService(orchestration_repo).derive_current_views()
    assert "work-100-alpha" in snapshot.work.active_work_ids
