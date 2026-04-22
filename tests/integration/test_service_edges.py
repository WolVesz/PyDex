"""Focused edge tests for PyDex merge supervision."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from pydex.integration.models import IntegrationLedgerRecord
from pydex.integration.service import IntegrationService, _priority_rank
from pydex.models.state import WorktreeRecord
from pydex.state.ledger import read_worktree_ledger
from pydex.state.service import RuntimeStateService
from tests.integration.conftest import seed_integration_runtime
from tests.orchestration.conftest import seed_team_runtime


def test_plan_reports_no_candidates_when_no_worktrees_exist(
    integration_repo: Path,
) -> None:
    """The plan should stay readable when no worktree-backed packets exist yet."""

    seed_team_runtime(integration_repo)

    report = IntegrationService(integration_repo).plan_current_integration()

    assert report.status == "blocked"
    assert report.candidates == []
    assert report.blocked_reasons == [
        "No worktree-backed packets currently require merge supervision."
    ]


def test_record_blocks_unknown_candidate(
    integration_repo: Path,
) -> None:
    """Recording should fail closed when no durable worktree provenance exists."""

    seed_team_runtime(integration_repo)

    report = IntegrationService(integration_repo).record_integration(
        work_id="work-missing",
        outcome="merged",
        summary="No candidate.",
        provenance=["commit missing"],
        conflict_paths=[],
    )

    assert report.status == "blocked"
    assert (
        "work-missing does not have a worktree-backed integration candidate"
        in report.blocked_reasons[0]
    )


def test_record_blocks_duplicate_merged_outcome_and_merged_conflict_paths(
    integration_repo: Path,
) -> None:
    """Terminal merged outcomes should not be recorded twice or with conflict paths."""

    seed_integration_runtime(integration_repo)
    service = IntegrationService(integration_repo)

    first = service.record_integration(
        work_id="work-100-alpha",
        outcome="merged",
        summary="Merged alpha.",
        provenance=["commit alpha123"],
        conflict_paths=[],
    )
    duplicate = service.record_integration(
        work_id="work-100-alpha",
        outcome="merged",
        summary="Merged alpha again.",
        provenance=["commit alpha456"],
        conflict_paths=["src/pkg_a/__init__.py"],
    )

    assert first.status == "recorded"
    assert duplicate.status == "blocked"
    assert any("already recorded" in reason for reason in duplicate.blocked_reasons)
    assert any("cannot carry conflict paths" in reason for reason in duplicate.blocked_reasons)

    report = service.plan_current_integration()
    candidate = next(entry for entry in report.candidates if entry.work_id == "work-100-alpha")
    assert candidate.status == "merged"


def test_plan_blocks_when_assignment_observation_fails(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Observation failures should become blocked plan reports."""

    seed_integration_runtime(integration_repo)
    service = IntegrationService(integration_repo)
    for error in (
        ValueError("cannot inspect worktrees"),
        FileNotFoundError("git missing"),
        PermissionError("git access denied"),
    ):
        def _raise_observation_error(
            *,
            entries: object,
            captured_error: Exception = error,
        ) -> list[object]:
            _ = entries
            raise captured_error

        monkeypatch.setattr(service.worktrees, "observe_assignments", _raise_observation_error)
        report = service.plan_current_integration()

        assert report.status == "blocked"
        assert report.blocked_reasons == [str(error)]


def test_candidate_model_blocks_missing_strategy_priority_and_branches(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Candidate derivation should fail closed on missing packet metadata and branches."""

    seed_integration_runtime(integration_repo)
    service = IntegrationService(integration_repo)
    context = service._build_context()
    baseline = context.candidates[0]
    packet = baseline.packet.model_copy(
        update={"integration_strategy": None, "merge_priority": None}
    )

    def _branch_missing(branch: str) -> bool:
        _ = branch
        return False

    monkeypatch.setattr(service, "_branch_exists", _branch_missing)

    candidate = service._candidate_model(
        packet=packet,
        worktree_entry=baseline.worktree_entry,
        assignment=baseline.assignment,
        latest_record=None,
        branch_exists_cache={},
        dirty_cache={},
    )

    assert candidate.status == "blocked"
    assert any("unsupported" in reason.lower() for reason in candidate.blocked_reasons)
    assert any("merge priority" in reason.lower() for reason in candidate.blocked_reasons)
    assert any("no longer exists" in reason.lower() for reason in candidate.blocked_reasons)


def test_branch_exists_and_dirty_checks_wrap_failures(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git startup failures should surface as value errors for helper probes."""

    service = IntegrationService(integration_repo)

    def raise_oserror(*_args: object, **_kwargs: object) -> SimpleNamespace:
        raise OSError("git missing")

    monkeypatch.setattr("pydex.integration.service.subprocess.run", raise_oserror)

    with pytest.raises(ValueError, match="Could not inspect git branch"):
        service._branch_exists("main")
    with pytest.raises(ValueError, match="Could not inspect worktree dirtiness"):
        service._has_merge_relevant_changes(integration_repo)


def test_dirty_helper_ignores_system_managed_runtime_paths(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """System-managed runtime artifacts should not count as merge-relevant dirtiness."""

    service = IntegrationService(integration_repo)

    def _system_only_status(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=0,
            stdout=b"?? .pydex/shared-root.txt\0?? .codex/pydex/runtime.md\0",
        )

    monkeypatch.setattr("pydex.integration.service.subprocess.run", _system_only_status)

    assert service._has_merge_relevant_changes(integration_repo) is False
    assert _priority_rank(None) > _priority_rank("normal")


def test_plan_keeps_candidate_ready_when_only_managed_asset_paths_are_dirty(
    integration_repo: Path,
) -> None:
    """Managed `.codex/pydex` asset changes should not block merge supervision."""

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
    active_path = Path(active_entry.path)
    managed_path = active_path / ".codex" / "pydex"
    managed_path.mkdir(parents=True, exist_ok=True)
    (managed_path / "runtime.md").write_text("managed asset refresh\n", encoding="utf-8")

    report = IntegrationService(integration_repo).plan_current_integration()

    candidate = next(entry for entry in report.candidates if entry.work_id == "work-100-alpha")
    assert candidate.status == "ready"
    assert candidate.dirty is False


def test_history_reads_canonical_integration_ledger(
    integration_repo: Path,
) -> None:
    """History should replay the canonical integration ledger in reverse chronological order."""

    seed_integration_runtime(integration_repo)
    runtime = RuntimeStateService(integration_repo)
    integration_path = runtime.layout.ledger_path("integration-ledger")
    records = [
        IntegrationLedgerRecord(
            timestamp=datetime.now(tz=UTC),
            integration_id="int-1",
            work_id="work-100-alpha",
            outcome="conflicted",
            summary="Alpha conflicted.",
            branch="pydex/work-100-alpha",
            base_branch="main",
            merge_priority="normal",
            integration_strategy="merge",
            provenance=["manual merge dry run"],
            conflict_paths=["src/pkg_a/__init__.py"],
        ),
        IntegrationLedgerRecord(
            timestamp=datetime.now(tz=UTC),
            integration_id="int-2",
            work_id="work-110-beta",
            outcome="merged",
            summary="Merged beta.",
            branch="pydex/work-110-beta",
            base_branch="main",
            merge_priority="normal",
            integration_strategy="merge",
            provenance=["commit beta123"],
        ),
    ]
    integration_path.write_text(
        "\n".join(record.model_dump_json() for record in records) + "\n",
        encoding="utf-8",
    )

    history = IntegrationService(integration_repo).integration_history(limit=10)

    assert [entry.work_id for entry in history.entries] == ["work-110-beta", "work-100-alpha"]
