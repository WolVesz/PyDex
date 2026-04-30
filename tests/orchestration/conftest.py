"""Shared fixtures for team-orchestration tests."""

from __future__ import annotations

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from pydex.models.state import DecisionRecord, PlanRevisionRecord, WorkPacketRecord
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService


@pytest.fixture()
def orchestration_repo(tmp_path: Path) -> Path:
    """Create a minimal git-backed PyDex repo for orchestration tests."""

    if shutil.which("git") is None:
        pytest.skip("git is required for orchestration tests")

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-team'\n", encoding="utf-8")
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
    (tmp_path / "README.md").write_text("# Sample Team Repo\n", encoding="utf-8")
    _run_git(tmp_path, ["init"])
    _run_git(tmp_path, ["config", "user.email", "pydex@example.com"])
    _run_git(tmp_path, ["config", "user.name", "PyDex Tests"])
    _run_git(tmp_path, ["add", "."])
    _run_git(tmp_path, ["commit", "-m", "Initial fixture"])
    return tmp_path


def seed_team_runtime(
    project_root: Path,
    *,
    parallel_candidates: bool = True,
) -> None:
    """Seed canonical state with ready work packets for orchestration tests."""

    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
    progress_rows: list[Any] = [
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="plan-r1",
            status="accepted",
            summary="Accepted orchestration plan.",
            authoritative_projection="pydex plan show",
        )
    ]
    progress_rows.extend(
        [
            _packet(
                timestamp=timestamp,
                work_id="work-100-alpha",
                title="Implement alpha",
                allowed_write_paths=["src/pkg_a/**"],
                parallel_safe=parallel_candidates,
            ),
            _packet(
                timestamp=timestamp,
                work_id="work-110-beta",
                title="Implement beta",
                allowed_write_paths=["src/pkg_b/**"],
                parallel_safe=parallel_candidates,
            ),
            _packet(
                timestamp=timestamp,
                work_id="work-120-overlap",
                title="Implement overlapping packet",
                allowed_write_paths=["src/pkg_a/sub/**"],
                parallel_safe=parallel_candidates,
            ),
            _packet(
                timestamp=timestamp,
                work_id="work-130-serial",
                title="Keep serial packet",
                allowed_write_paths=["docs/**"],
                parallel_safe=False,
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("decision-log"),
                [
                    DecisionRecord(
                        timestamp=timestamp,
                        decision_id="dec-intent",
                        status="accepted",
                        kind="intent_contract",
                        plan_revision="plan-r1",
                        intent_id="intent-team",
                        problem_statement="Exercise conservative orchestration.",
                        target_outcome="Provision safe worktree lanes.",
                        desired_final_output="A safe worker-wave plan and lifecycle controls.",
                        purpose="Verify that PyDex can fan out packet-safe work.",
                        user_goal="Provision worker worktrees safely.",
                        solution_philosophy=["Prefer safe serial fallback over fake parallelism."],
                        imperatives=["Keep canonical runtime state authoritative."],
                        anti_goals=["Do not invent unsafe worker waves."],
                        success_criteria=["Safe waves are selected or rejected deterministically."],
                        quality_bar="High",
                        target_users=["PyDex operators"],
                        primary_workflows=[
                            "An operator provisions isolated worktree lanes for ready packets."
                        ],
                        failure_modes=[
                            "Unsafe or ambiguous worker waves fall back to serial execution."
                        ],
                        validation_expectations=[
                            "Orchestration tests prove selection, provision, status, and close."
                        ],
                        architecture_assumptions=[
                            "Keep team orchestration state in append-only PyDex ledgers."
                        ],
                        autonomy_boundaries=[
                            "Ask before widening write scopes or changing worktree policy."
                        ],
                        acceptable_tradeoffs=["Prefer conservative blocking."],
                        unacceptable_tradeoffs=["Do not overlap write scopes."],
                        scope_constraints=["Stay within the managed repo root."],
                        explicit_out_of_scope=["Hooks and MCP."],
                        qa_scope_input=(
                            "Safe orchestration only for explicitly parallel-safe packets."
                        ),
                        accepted_defaults=["Use uv with a local .venv."],
                        open_questions=[],
                        material_open_questions=[],
                        readiness_posture="ready",
                        confidence=0.93,
                    )
                ],
            ),
            (runtime.layout.ledger_path("progress-ledger"), progress_rows),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def _packet(
    *,
    timestamp: datetime,
    work_id: str,
    title: str,
    allowed_write_paths: list[str],
    parallel_safe: bool,
) -> WorkPacketRecord:
    """Return one ready develop packet for orchestration tests."""

    return WorkPacketRecord(
        timestamp=timestamp,
        record_type="work_packet",
        work_id=work_id,
        status="queued",
        title=title,
        objective=f"Deliver {title.lower()}.",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=[],
        handoff_target="pydex develop",
        why_now="These packets are ready for orchestration tests.",
        deliverables=[title],
        acceptance_criteria=["Packet stays within its allowed write scope."],
        allowed_write_paths=allowed_write_paths,
        forbidden_write_paths=[".pydex/**", ".codex-memory/**"],
        validation_commands=["uv run pytest tests/orchestration -q --no-cov"],
        branch_policy="always isolate this packet on its own branch",
        worktree_policy="required",
        parallel_safe=parallel_safe,
        parallelization_rationale=(
            "The packet touches a disjoint source subtree and can be isolated in a worktree."
            if parallel_safe
            else "This packet should remain serial."
        ),
        worker_count_limit=1,
        merge_priority="normal",
        integration_strategy="merge",
        stop_conditions=["Stop on overlapping write scopes."],
        escalation_questions=[],
        supported_imperatives=["Safe worktree isolation"],
        intent_refs=["intent-team"],
        done_evidence=["Provisioning records the worktree durably."],
    )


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
