"""Workflow-level tests for PyDex merge supervision."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pydex.integration import IntegrationService
from pydex.integration.models import (
    IntegrationCandidate,
    IntegrationHistoryReport,
    IntegrationLedgerRecord,
    IntegrationPlanReport,
)
from pydex.models.state import WorkPacketRecord, WorktreeRecord
from pydex.state.ledger import read_model_ledger, read_session_ledger, read_worktree_ledger
from pydex.state.service import RuntimeStateService
from pydex.worktrees import ProvisionedWorktree
from tests.integration.conftest import seed_integration_runtime


def test_plan_current_integration_orders_ready_candidates(
    integration_repo: Path,
) -> None:
    """Planning should surface ready candidates in deterministic packet order."""

    seed_integration_runtime(integration_repo)

    report = IntegrationService(integration_repo).plan_current_integration()

    assert isinstance(report, IntegrationPlanReport)
    assert report.status == "ready"
    assert report.next_integration_work_id == "work-100-alpha"
    assert [entry.work_id for entry in report.candidates[:2]] == [
        "work-100-alpha",
        "work-110-beta",
    ]
    assert [entry.status for entry in report.candidates[:2]] == ["ready", "ready"]
    assert (integration_repo / ".pydex" / "integration" / "current-plan.json").exists()


def test_inspect_current_integration_does_not_persist_current_plan(
    integration_repo: Path,
) -> None:
    """Inspect should report current integration posture without mutating owner artifacts."""

    seed_integration_runtime(integration_repo)

    report = IntegrationService(integration_repo).inspect_current_integration()

    assert report.status == "ready"
    assert not (integration_repo / ".pydex" / "integration" / "current-plan.json").exists()


def test_plan_current_integration_marks_dirty_active_worktree_blocked(
    integration_repo: Path,
) -> None:
    """Dirty active worktrees should not look ready for terminal integration records."""

    seed_integration_runtime(integration_repo)
    worktree_entries = [
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(integration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord)
        and entry.work_id == "work-100-alpha"
        and entry.status == "active"
    ]
    assert worktree_entries
    target_path = Path(worktree_entries[-1].path)
    (target_path / "pending.txt").write_text("dirty\n", encoding="utf-8")

    report = IntegrationService(integration_repo).plan_current_integration()

    candidate = next(entry for entry in report.candidates if entry.work_id == "work-100-alpha")
    assert candidate.status == "blocked"
    assert any("uncommitted" in reason.lower() for reason in candidate.blocked_reasons)


def test_plan_current_integration_blocks_when_no_candidate_is_actionable(
    integration_repo: Path,
) -> None:
    """Planning should fail closed when every candidate is individually blocked."""

    seed_integration_runtime(integration_repo)
    active_entries = [
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(integration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord) and entry.status == "active"
    ]
    for entry in active_entries:
        (Path(entry.path) / "pending.txt").write_text("dirty\n", encoding="utf-8")

    report = IntegrationService(integration_repo).plan_current_integration()

    assert report.status == "blocked"
    assert report.next_integration_work_id is None
    assert report.blocked_reasons == [
        "No integration candidate is actionable yet. Resolve the blocked or conflicted "
        "candidates before retrying integration planning."
    ]


def test_record_merged_requires_provenance(
    integration_repo: Path,
) -> None:
    """Merged outcomes should fail closed without explicit provenance."""

    seed_integration_runtime(integration_repo)

    report = IntegrationService(integration_repo).record_integration(
        work_id="work-100-alpha",
        outcome="merged",
        summary="Merged alpha.",
        provenance=[],
        conflict_paths=[],
    )

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Integration records require at least one provenance entry."
    ]


def test_record_blocks_when_packet_is_not_complete(
    integration_repo: Path,
) -> None:
    """Terminal merge records should require done work, not merely provisioned worktrees."""

    seed_integration_runtime(integration_repo, completed_work_ids=("work-100-alpha",))

    report = IntegrationService(integration_repo).record_integration(
        work_id="work-110-beta",
        outcome="merged",
        summary="Merged beta.",
        provenance=["commit beta123"],
        conflict_paths=[],
    )

    assert report.status == "blocked"
    assert any("not complete yet" in reason.lower() for reason in report.blocked_reasons)


def test_record_conflicted_requires_conflict_paths(
    integration_repo: Path,
) -> None:
    """Conflicted outcomes should require explicit conflicting paths."""

    seed_integration_runtime(integration_repo)

    report = IntegrationService(integration_repo).record_integration(
        work_id="work-100-alpha",
        outcome="conflicted",
        summary="Merge conflict.",
        provenance=["manual merge attempt"],
        conflict_paths=[],
    )

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Conflicted outcomes require one or more `--conflict-path` values."
    ]


def test_record_and_history_persist_durable_outcomes(
    integration_repo: Path,
) -> None:
    """Merged and conflicted records should persist in canonical history."""

    seed_integration_runtime(integration_repo, close_worktrees=True)
    service = IntegrationService(integration_repo)

    conflicted = service.record_integration(
        work_id="work-100-alpha",
        outcome="conflicted",
        summary="Alpha conflicted against main.",
        provenance=["manual merge dry run"],
        conflict_paths=["src/pkg_a/__init__.py"],
    )
    merged = service.record_integration(
        work_id="work-110-beta",
        outcome="merged",
        summary="Merged beta cleanly.",
        provenance=["commit beta456"],
        conflict_paths=[],
    )

    assert conflicted.status == "recorded"
    assert merged.status == "recorded"
    latest_record_path = integration_repo / ".pydex" / "integration" / "latest-record.json"
    assert latest_record_path.exists()
    latest_payload = json.loads(latest_record_path.read_text(encoding="utf-8"))
    assert latest_payload["work_id"] == "work-110-beta"
    ledger = read_model_ledger(
        RuntimeStateService(integration_repo).layout.ledger_path("integration-ledger"),
        IntegrationLedgerRecord,
    )
    assert [entry.outcome for entry in ledger] == ["conflicted", "merged"]
    history = service.integration_history(limit=10)
    assert isinstance(history, IntegrationHistoryReport)
    assert [entry.work_id for entry in history.entries] == ["work-110-beta", "work-100-alpha"]
    session_ledger = read_session_ledger(
        RuntimeStateService(integration_repo).layout.ledger_path("session-ledger")
    )
    assert [entry.event for entry in session_ledger[-2:]] == [
        "integration_record",
        "integration_record",
    ]


def test_plan_marks_latest_conflict_explicitly(
    integration_repo: Path,
) -> None:
    """Latest conflict records should surface as conflicted candidates, not clean ones."""

    seed_integration_runtime(integration_repo)
    service = IntegrationService(integration_repo)
    conflict_report = service.record_integration(
        work_id="work-100-alpha",
        outcome="conflicted",
        summary="Alpha conflicted.",
        provenance=["manual merge dry run"],
        conflict_paths=["src/pkg_a/__init__.py"],
    )
    assert conflict_report.status == "recorded"

    report = service.plan_current_integration()

    candidate = next(entry for entry in report.candidates if entry.work_id == "work-100-alpha")
    assert candidate.status == "conflicted"
    assert report.next_integration_work_id == "work-110-beta"


def test_plan_blocks_when_run_from_provisioned_worktree(
    integration_repo: Path,
) -> None:
    """Merge supervision should only run from the owner repo."""

    seed_integration_runtime(integration_repo)
    active_entry = next(
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(integration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord)
        and entry.work_id == "work-100-alpha"
        and entry.status == "active"
    )

    report = IntegrationService(Path(active_entry.path)).plan_current_integration()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Run merge supervision from the canonical owner repo, not from a provisioned worktree."
    ]


def test_owner_artifact_is_not_overwritten_by_blocked_worktree_plan(
    integration_repo: Path,
) -> None:
    """Blocked worktree-side planning must not overwrite the canonical owner artifact."""

    seed_integration_runtime(integration_repo)
    owner_service = IntegrationService(integration_repo)
    owner_report = owner_service.plan_current_integration()
    current_plan_path = integration_repo / ".pydex" / "integration" / "current-plan.json"
    baseline_payload = json.loads(current_plan_path.read_text(encoding="utf-8"))

    active_entry = next(
        entry
        for entry in read_worktree_ledger(
            RuntimeStateService(integration_repo).layout.ledger_path("worktree-ledger")
        )
        if isinstance(entry, WorktreeRecord)
        and entry.work_id == "work-100-alpha"
        and entry.status == "active"
    )

    blocked_plan = IntegrationService(Path(active_entry.path)).plan_current_integration()
    blocked_inspect = IntegrationService(Path(active_entry.path)).inspect_current_integration()

    assert owner_report.status == "ready"
    assert blocked_plan.status == "blocked"
    assert blocked_inspect.status == "blocked"
    assert json.loads(current_plan_path.read_text(encoding="utf-8")) == baseline_payload


def test_record_integration_builds_only_target_candidate(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recording one outcome should only materialize the requested candidate."""

    seed_integration_runtime(integration_repo)
    service = IntegrationService(integration_repo)
    work_ids: list[str] = []
    original = service._candidate_model

    def _capture_candidate(
        *,
        packet: WorkPacketRecord,
        worktree_entry: WorktreeRecord,
        assignment: ProvisionedWorktree | None,
        latest_record: IntegrationLedgerRecord | None,
        branch_exists_cache: dict[str, bool],
        dirty_cache: dict[Path, bool],
    ) -> IntegrationCandidate:
        work_ids.append(packet.work_id)
        return original(
            packet=packet,
            worktree_entry=worktree_entry,
            assignment=assignment,
            latest_record=latest_record,
            branch_exists_cache=branch_exists_cache,
            dirty_cache=dirty_cache,
        )

    monkeypatch.setattr(service, "_candidate_model", _capture_candidate)

    report = service.record_integration(
        work_id="work-100-alpha",
        outcome="merged",
        summary="Merged alpha.",
        provenance=["commit alpha123"],
        conflict_paths=[],
    )

    assert report.status == "recorded"
    assert work_ids == ["work-100-alpha"]
