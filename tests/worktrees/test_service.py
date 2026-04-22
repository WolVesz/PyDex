"""Focused tests for worktree-service edge behavior."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pydex.models.state import WorkPacketRecord
from pydex.state.ledger import read_progress_ledger
from pydex.worktrees.service import GitWorktreeSnapshot, WorktreeService
from tests.orchestration.conftest import seed_team_runtime


def test_current_branch_rejects_detached_head(orchestration_repo: Path) -> None:
    """Detached HEAD state should fail closed before worktree creation."""

    seed_team_runtime(orchestration_repo)
    subprocess.run(
        ["git", "checkout", "--detach", "HEAD"],
        cwd=orchestration_repo,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )

    service = WorktreeService(orchestration_repo)

    with pytest.raises(ValueError, match="detached"):
        service.current_branch()


def test_current_branch_rejects_unborn_repo_with_explicit_message(tmp_path: Path) -> None:
    """An owner repo without an initial commit should fail with a concrete operator message."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-team'\n", encoding="utf-8")
    subprocess.run(
        ["git", "init"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )

    service = WorktreeService(tmp_path)

    with pytest.raises(ValueError, match="initial commit"):
        service.current_branch()


def test_provision_rejects_registered_path_conflict(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provisioning should fail when the target path is already registered."""

    seed_team_runtime(orchestration_repo)
    service = WorktreeService(orchestration_repo)
    packet = _work_packet(orchestration_repo, "work-100-alpha")
    target_path = (service.derive_worktree_root() / "work-100-alpha").resolve()
    monkeypatch.setattr(
        service,
        "list_registered_worktrees",
        lambda: [
            GitWorktreeSnapshot(
                path=target_path,
                branch="pydex/other",
                head="abc123",
                bare=False,
                detached=False,
            )
        ],
    )

    with pytest.raises(ValueError, match="already registered for another lane"):
        service.provision(packet=packet, wave_id="wave-1")


def test_provision_rejects_registered_branch_conflict(
    orchestration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provisioning should fail when the deterministic branch is already attached."""

    seed_team_runtime(orchestration_repo)
    service = WorktreeService(orchestration_repo)
    packet = _work_packet(orchestration_repo, "work-100-alpha")
    monkeypatch.setattr(
        service,
        "list_registered_worktrees",
        lambda: [
            GitWorktreeSnapshot(
                path=(service.derive_worktree_root() / "other-lane").resolve(),
                branch="pydex/work-100-alpha",
                head="abc123",
                bare=False,
                detached=False,
            )
        ],
    )

    with pytest.raises(ValueError, match="already attached to another worktree"):
        service.provision(packet=packet, wave_id="wave-1")


def test_provision_rejects_existing_unmanaged_target_path(orchestration_repo: Path) -> None:
    """Provisioning should fail when the target path already exists outside git management."""

    seed_team_runtime(orchestration_repo)
    service = WorktreeService(orchestration_repo)
    packet = _work_packet(orchestration_repo, "work-100-alpha")
    target_path = service.derive_worktree_root() / "work-100-alpha"
    target_path.mkdir(parents=True, exist_ok=True)

    with pytest.raises(ValueError, match="already exists and is not managed by PyDex"):
        service.provision(packet=packet, wave_id="wave-1")


def test_provision_uses_existing_branch_and_close_rejects_dirty_worktree(
    orchestration_repo: Path,
) -> None:
    """Provisioning should reuse an existing branch and fail closed on dirty close."""

    seed_team_runtime(orchestration_repo)
    subprocess.run(
        ["git", "branch", "pydex/work-100-alpha"],
        cwd=orchestration_repo,
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )
    service = WorktreeService(orchestration_repo)
    packet = _work_packet(orchestration_repo, "work-100-alpha")

    record, assignment = service.provision(packet=packet, wave_id="wave-1")

    assert assignment.branch == "pydex/work-100-alpha"
    dirty_file = assignment.path / "notes.txt"
    dirty_file.write_text("pending changes\n", encoding="utf-8")
    with pytest.raises(ValueError, match="has uncommitted changes"):
        service.close(active_entry=record)

    close_record, close_assignment = service.close(active_entry=record, force=True)
    assert close_record.status == "closed"
    assert close_assignment.git_registered is False


def test_service_rejects_running_from_a_provisioned_worktree(orchestration_repo: Path) -> None:
    """Team control-plane operations should run from the owner repo only."""

    seed_team_runtime(orchestration_repo)
    owner_service = WorktreeService(orchestration_repo)
    packet = _work_packet(orchestration_repo, "work-100-alpha")
    _record, assignment = owner_service.provision(packet=packet, wave_id="wave-1")

    worktree_service = WorktreeService(assignment.path)

    with pytest.raises(ValueError, match="canonical owner repo"):
        worktree_service.current_branch()

    owner_service.close(active_entry=_record, force=True)


def test_assert_under_worktree_root_rejects_escaped_paths(orchestration_repo: Path) -> None:
    """Path validation should reject worktree paths outside the managed root."""

    seed_team_runtime(orchestration_repo)
    service = WorktreeService(orchestration_repo)

    with pytest.raises(ValueError, match="escapes the PyDex-managed worktree root"):
        service._assert_under_worktree_root(orchestration_repo.parent.resolve())


def test_run_git_wraps_subprocess_failures(orchestration_repo: Path) -> None:
    """Git wrapper failures should surface as structured value errors."""

    seed_team_runtime(orchestration_repo)
    service = WorktreeService(orchestration_repo)

    with pytest.raises(ValueError, match="unknown-command"):
        service._run_git(["unknown-command"], cwd=orchestration_repo)


def _work_packet(project_root: Path, work_id: str) -> WorkPacketRecord:
    """Return one seeded packet from the progress ledger."""

    progress = read_progress_ledger(project_root / ".pydex" / "state" / "progress-ledger.jsonl")
    for record in progress:
        if isinstance(record, WorkPacketRecord) and record.work_id == work_id:
            return record
    raise AssertionError(f"Could not find seeded packet {work_id}.")
