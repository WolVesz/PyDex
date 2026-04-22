"""Shared fixtures for merge-supervision tests."""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.models.state import WorkStatusRecord
from pydex.orchestration import TeamOrchestrationService
from pydex.state.ledger import read_progress_ledger, write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService
from tests.orchestration.conftest import seed_team_runtime


@pytest.fixture()
def integration_repo(tmp_path: Path) -> Path:
    """Create a minimal git-backed repo for integration tests."""

    if shutil.which("git") is None:
        pytest.skip("git is required for integration tests")

    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='sample-integration'\n",
        encoding="utf-8",
    )
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (tmp_path / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: 'off'\nlogging_profile: dev\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "pkg_a").mkdir(parents=True)
    (tmp_path / "src" / "pkg_b").mkdir(parents=True)
    (tmp_path / "src" / "pkg_a" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "pkg_b" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text("# Sample Integration Repo\n", encoding="utf-8")
    _run_git(tmp_path, ["init"])
    _run_git(tmp_path, ["config", "user.email", "pydex@example.com"])
    _run_git(tmp_path, ["config", "user.name", "PyDex Tests"])
    _run_git(tmp_path, ["add", "."])
    _run_git(tmp_path, ["commit", "-m", "Initial fixture"])
    return tmp_path


def seed_integration_runtime(
    project_root: Path,
    *,
    completed_work_ids: tuple[str, ...] = ("work-100-alpha", "work-110-beta"),
    close_worktrees: bool = False,
) -> None:
    """Seed canonical state with provisioned worktrees and completed work packets."""

    seed_team_runtime(project_root)
    team_service = TeamOrchestrationService(project_root)
    provision = team_service.provision_current_wave(max_workers=2)
    assert provision.status == "provisioned"

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    for work_id in completed_work_ids:
        progress.append(
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id=work_id,
                status="done",
                summary=f"Completed {work_id}.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
                done_evidence=[f"Completed {work_id} for integration tests."],
            )
        )
    write_model_ledgers_atomically([(progress_path, progress)])
    runtime.write_current_views()

    if close_worktrees:
        for work_id in completed_work_ids:
            close_report = team_service.close_worktree(work_id=work_id, force=True)
            assert close_report.status == "closed"


def _run_git(project_root: Path, argv: list[str]) -> None:
    completed = subprocess.run(
        ["git", *argv],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
        shell=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        stdout = completed.stdout.strip()
        details = stderr or stdout or "unknown git failure"
        raise RuntimeError(f"`git {' '.join(argv)}` failed in {project_root}: {details}")
