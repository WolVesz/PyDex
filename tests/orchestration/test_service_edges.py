"""Edge-case tests for team-orchestration planning and lifecycle behavior."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.models.state import (
    CurrentPacketView,
    WorkPacketRecord,
    WorktreeRecord,
)
from pydex.orchestration.service import (
    PacketSelection,
    TeamOrchestrationService,
    TeamPlanningContext,
    _allowed_scope_roots,
    _roots_overlap,
    _scope_root,
)
from pydex.state.ledger import (
    read_progress_ledger,
    read_session_ledger,
    read_worktree_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService
from pydex.worktrees import ProvisionedWorktree
from tests.orchestration.conftest import seed_team_runtime


def test_plan_current_wave_blocks_invalid_max_workers(orchestration_repo: Path) -> None:
    """Planning should fail closed when the worker limit is invalid."""

    seed_team_runtime(orchestration_repo)

    report = TeamOrchestrationService(orchestration_repo).plan_current_wave(max_workers=0)

    assert report.status == "blocked"
    assert report.blocked_reasons == ["--max-workers must be at least 1 when provided."]


def test_plan_current_wave_blocks_requested_missing_and_rejected_packets(
    orchestration_repo: Path,
) -> None:
    """Requested packets should block if they are missing or not safe for team mode."""

    seed_team_runtime(orchestration_repo)

    report = TeamOrchestrationService(orchestration_repo).plan_current_wave(
        requested_work_ids=["work-missing", "work-130-serial"]
    )

    assert report.status == "blocked"
    assert any("work-missing" in reason for reason in report.blocked_reasons)
    assert any("work-130-serial" in reason for reason in report.blocked_reasons)


def test_plan_current_wave_blocks_when_an_active_lane_exists(orchestration_repo: Path) -> None:
    """Planning should stop when an active packet already owns the execution lane."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    provision = service.provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    report = service.plan_current_wave(max_workers=1)

    assert report.status == "blocked"
    assert any("active packet already exists" in reason for reason in report.blocked_reasons)
    service.close_worktree(work_id="work-100-alpha", force=True)


def test_plan_current_wave_surfaces_branch_resolution_errors(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A selected wave should fail closed if the owner repo has no concrete base branch."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)

    def _raise_branch_error() -> str:
        raise ValueError("base branch unavailable")

    monkeypatch.setattr(service.worktrees, "current_branch", _raise_branch_error)

    report = service.plan_current_wave(max_workers=1)

    assert report.status == "blocked"
    assert report.blocked_reasons == ["base branch unavailable"]


def test_plan_current_wave_blocks_when_git_startup_fails(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git startup failures should become blocked reports rather than uncaught exceptions."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)

    def _raise_branch_error() -> str:
        raise FileNotFoundError("git missing")

    monkeypatch.setattr(service.worktrees, "current_branch", _raise_branch_error)

    report = service.plan_current_wave(max_workers=1)

    assert report.status == "blocked"
    assert report.blocked_reasons == ["git missing"]


def test_provision_current_wave_returns_non_ready_plan_without_mutation(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provision should pass through a non-ready plan report unchanged."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    snapshot = service.runtime.derive_current_views()

    def _plan_context(
        *,
        requested_work_ids: list[str],
        max_workers: int | None,
    ) -> TeamPlanningContext:
        _ = (requested_work_ids, max_workers)
        return TeamPlanningContext(
            snapshot=snapshot,
            selected=[],
            rejected=[],
            blocked_reasons=[],
            notes=["serial fallback"],
            base_branch="main",
        )

    monkeypatch.setattr(service, "_plan_context", _plan_context)

    report = service.provision_current_wave(max_workers=1)

    assert report.status == "serial_fallback"
    assert report.serial_fallback_work_id == "work-100-alpha"


def test_provision_current_wave_blocks_when_context_cannot_provision(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provision should fail closed when the second context pass loses the base branch."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    snapshot = service.runtime.derive_current_views()
    selection_packet = _packet("work-100-alpha")
    context = TeamPlanningContext(
        snapshot=snapshot,
        selected=[
            PacketSelection(
                packet=selection_packet,
                packet_status="ready",
                allowed_scope_roots=["src/pkg_a"],
                selection_reasons=[],
            )
        ],
        rejected=[],
        blocked_reasons=[],
        notes=["context lost branch"],
        base_branch=None,
    )
    def _plan_context(
        *,
        requested_work_ids: list[str],
        max_workers: int | None,
    ) -> TeamPlanningContext:
        _ = (requested_work_ids, max_workers)
        return context

    monkeypatch.setattr(service, "_plan_context", _plan_context)

    report = service.provision_current_wave(max_workers=1)

    assert report.status == "blocked"
    assert report.base_branch is None
    assert report.blocked_reasons == []


def test_provision_current_wave_reports_partial_cleanup_failures(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Partial provisioning failures should record cleanup trouble instead of crashing."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    packet = _packet("work-100-alpha")
    created_record = WorktreeRecord(
        timestamp=_now(),
        worktree_id="wt-1",
        work_id=packet.work_id,
        event="provision",
        status="active",
        branch="pydex/work-100-alpha",
        base_branch="main",
        path=str(orchestration_repo.parent / ".pydex-worktrees" / orchestration_repo.name / "lane"),
        wave_id="wave-1",
        summary="created",
    )
    created_assignment = ProvisionedWorktree(
        worktree_id="wt-1",
        work_id=packet.work_id,
        branch="pydex/work-100-alpha",
        base_branch="main",
        path=Path(created_record.path),
        status="active",
        wave_id="wave-1",
    )
    call_count = {"value": 0}

    def _provision(
        *,
        packet: WorkPacketRecord,
        wave_id: str,
    ) -> tuple[WorktreeRecord, ProvisionedWorktree]:
        _ = (packet, wave_id)
        call_count["value"] += 1
        if call_count["value"] == 1:
            return created_record, created_assignment
        raise ValueError("boom")

    def _close(
        *,
        active_entry: WorktreeRecord,
        force: bool,
    ) -> tuple[WorktreeRecord, ProvisionedWorktree]:
        _ = (active_entry, force)
        raise ValueError("cleanup failed")

    monkeypatch.setattr(service.worktrees, "provision", _provision)
    monkeypatch.setattr(service.worktrees, "close", _close)

    report = service.provision_current_wave(max_workers=2)

    assert report.status == "blocked"
    assert any("boom" in reason for reason in report.blocked_reasons)
    assert any("cleanup failed" in reason for reason in report.blocked_reasons)
    assert any("partial creation" in note.lower() for note in report.notes)
    runtime = RuntimeStateService(orchestration_repo)
    snapshot = runtime.derive_current_views()
    assert "work-100-alpha" in snapshot.work.blocked_work_ids
    worktree_ledger = read_worktree_ledger(runtime.layout.ledger_path("worktree-ledger"))
    assert any(
        isinstance(entry, WorktreeRecord)
        and entry.work_id == "work-100-alpha"
        and entry.event == "provision"
        for entry in worktree_ledger
    )
    session_ledger = read_session_ledger(runtime.layout.ledger_path("session-ledger"))
    assert any(entry.event == "team_provision_failed" for entry in session_ledger)


def test_worktree_status_surfaces_observation_errors(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should stay readable even when worktree observation fails."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    monkeypatch.setattr(
        service,
        "_latest_worktree_entries",
        lambda: [_active_worktree("work-100-alpha")],
    )

    def _raise_observe(*, entries: list[WorktreeRecord]) -> list[ProvisionedWorktree]:
        _ = entries
        raise ValueError("cannot inspect worktree")

    monkeypatch.setattr(service.worktrees, "observe_assignments", _raise_observe)

    report = service.worktree_status()

    assert report.status == "blocked"
    assert report.entries == []
    assert report.blocked_reasons == ["cannot inspect worktree"]
    assert report.notes == []


def test_close_worktree_blocks_when_no_active_entry(orchestration_repo: Path) -> None:
    """Close should fail closed when no active worktree is recorded."""

    seed_team_runtime(orchestration_repo)

    report = TeamOrchestrationService(orchestration_repo).close_worktree(work_id="work-100-alpha")

    assert report.status == "blocked"
    assert report.blocked_reasons == ["No active worktree is recorded for work-100-alpha."]


def test_close_worktree_blocks_when_underlying_close_fails(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Close should surface underlying worktree-close failures as blocked reports."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    provision = service.provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    def _raise_close(
        *,
        active_entry: WorktreeRecord,
        force: bool,
    ) -> tuple[WorktreeRecord, ProvisionedWorktree]:
        _ = (active_entry, force)
        raise ValueError("close failed")

    monkeypatch.setattr(service.worktrees, "close", _raise_close)

    report = service.close_worktree(work_id="work-100-alpha", force=True)

    assert report.status == "blocked"
    assert report.blocked_reasons == ["close failed"]


def test_orchestration_helpers_cover_scope_and_revision_edges(tmp_path: Path) -> None:
    """Helper utilities should handle ignored paths, absolute paths, overlap, and revisions."""

    project_root = tmp_path.resolve()
    packet = _packet(
        "work-helpers",
        allowed_write_paths=[
            "src/pkg_a/**",
            "src/pkg_a/**",
            ".pydex/**",
            str(project_root / "docs" / "**"),
            "*",
        ],
    )
    roots = _allowed_scope_roots(packet, project_root=project_root)

    assert roots == ["src/pkg_a", "docs"]
    assert _scope_root("*", project_root=project_root) is None
    assert (
        _scope_root(
            str((project_root / "src" / "pkg_b" / "**").resolve()),
            project_root=project_root,
        )
        == "src/pkg_b"
    )
    assert (
        _scope_root(
            str((project_root.parent / "other" / "**").resolve()),
            project_root=project_root,
        )
        is None
    )
    assert _scope_root("../outside/**", project_root=project_root) is None
    assert _scope_root("docs/../src/pkg/**", project_root=project_root) == "src/pkg"
    assert _roots_overlap(["."], ["docs"]) is True
    assert _roots_overlap(["src/pkg"], ["src/pkg"]) is True
    assert _roots_overlap(["src"], ["src/pkg"]) is True
    assert _roots_overlap(["src/pkg_a"], ["docs"]) is False


def test_current_packets_and_update_filtering_replay_append_only_updates(
    orchestration_repo: Path,
) -> None:
    """Packet replay should ignore out-of-revision updates and missing packet-order ids."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    snapshot = service.runtime.derive_current_views()
    snapshot = snapshot.model_copy(
        update={
            "plan": snapshot.plan.model_copy(
                update={
                    "packet_order": ["work-100-alpha", "work-missing"],
                    "packets": [
                        CurrentPacketView(
                            work_id="work-100-alpha",
                            title="alpha",
                            status="ready",
                        )
                    ],
                }
            )
        }
    )
    runtime = RuntimeStateService(orchestration_repo)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        _packet("work-100-alpha").model_copy(
            update={
                "authoritative_packet": False,
                "title": "Ignored non-authoritative alpha",
            }
        )
    )
    write_model_ledgers_atomically([(progress_path, progress)])

    packets = materialize_current_packets(snapshot, read_progress_ledger(progress_path))

    assert len(packets) == 1
    assert packets[0].title == "Implement alpha"
    assert service._active_worktree_entry("work-100-alpha") is None


def test_plan_current_wave_rejects_relative_scope_escape(orchestration_repo: Path) -> None:
    """Relative parent traversal should fail closed before team selection."""

    seed_team_runtime(orchestration_repo)
    _append_packet(
        orchestration_repo,
        _packet("work-200-escape", allowed_write_paths=["../outside/**"]),
    )

    report = TeamOrchestrationService(orchestration_repo).plan_current_wave(
        requested_work_ids=["work-200-escape"]
    )

    assert report.status == "blocked"
    assert any(
        "no concrete allowed write-scope roots" in reason.lower()
        for reason in report.blocked_reasons
    )


def test_plan_current_wave_rejects_disguised_system_scope_alias(orchestration_repo: Path) -> None:
    """System-managed paths should still be rejected after relative normalization."""

    seed_team_runtime(orchestration_repo)
    _append_packet(
        orchestration_repo,
        _packet(
            "work-210-system-alias",
            allowed_write_paths=["docs/../.pydex/state/**", "docs/../.codex-memory/**"],
        ),
    )

    report = TeamOrchestrationService(orchestration_repo).plan_current_wave(
        requested_work_ids=["work-210-system-alias"]
    )

    assert report.status == "blocked"
    assert any(
        "no concrete allowed write-scope roots" in reason.lower()
        for reason in report.blocked_reasons
    )


def test_worktree_status_ignores_closed_history(orchestration_repo: Path) -> None:
    """Current worktree status should only report active lanes, not historical close rows."""

    seed_team_runtime(orchestration_repo)
    service = TeamOrchestrationService(orchestration_repo)
    provision = service.provision_current_wave(max_workers=1)
    assert provision.status == "provisioned"

    close_report = service.close_worktree(work_id="work-100-alpha", force=True)
    assert close_report.status == "closed"

    status_report = service.worktree_status()

    assert status_report.status == "ready"
    assert status_report.entries == []
    assert status_report.notes == ["No provisioned worktrees are currently recorded."]


def _packet(
    work_id: str,
    *,
    allowed_write_paths: list[str] | None = None,
    parallel_safe: bool = True,
    handoff_target: str = "pydex develop",
    worker_count_limit: int | None = 1,
    worktree_policy: str | None = "required",
    branch_policy: str | None = "always isolate",
    merge_priority: str | None = "normal",
    integration_strategy: str | None = "merge",
    dependencies: list[str] | None = None,
) -> WorkPacketRecord:
    """Build a minimal work packet for orchestration unit tests."""

    return WorkPacketRecord(
        timestamp=_now(),
        record_type="work_packet",
        work_id=work_id,
        status="queued",
        title=f"Title for {work_id}",
        objective=f"Objective for {work_id}",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=dependencies or [],
        handoff_target=handoff_target,
        why_now="Needed now",
        deliverables=["deliverable"],
        acceptance_criteria=["acceptance"],
        allowed_write_paths=allowed_write_paths or ["src/pkg/**"],
        forbidden_write_paths=[".pydex/**"],
        validation_commands=["uv run pytest -q"],
        branch_policy=branch_policy,
        worktree_policy=worktree_policy,
        parallel_safe=parallel_safe,
        parallelization_rationale="Disjoint scope",
        worker_count_limit=worker_count_limit,
        merge_priority=merge_priority,
        integration_strategy=integration_strategy,
        stop_conditions=["stop"],
        escalation_questions=[],
        supported_imperatives=["safety"],
        intent_refs=["intent-1"],
        done_evidence=["evidence"],
    )


def _append_packet(project_root: Path, packet: WorkPacketRecord) -> None:
    """Append one packet to the canonical progress ledger and refresh current views."""

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(packet)
    write_model_ledgers_atomically([(progress_path, progress)])
    runtime.write_current_views()


def _active_worktree(work_id: str) -> WorktreeRecord:
    """Return one active worktree record for observation tests."""

    return WorktreeRecord(
        timestamp=_now(),
        worktree_id="wt-1",
        work_id=work_id,
        event="provision",
        status="active",
        branch=f"pydex/{work_id}",
        base_branch="main",
        path="C:/repo/.pydex-worktrees/sample/lane",
        summary="active",
    )


def _now() -> datetime:
    """Return a stable UTC timestamp for tests."""

    return datetime.now(tz=UTC)
