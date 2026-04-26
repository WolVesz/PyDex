"""Workflow-level tests for the PyDex initialize engine."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.initialize.service import CommandExecution, InitializeCommand
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService
from pydex.workflows import initialize as initialize_workflow
from pydex.workflows.initialize.models import (
    InitializeCommandReport,
    InitializeInspectReport,
    InitializeRunReport,
)
from pydex.workflows.initialize.service import InitializeWorkflowService


def _uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("uv",)


def _seed_initialize_runtime(project_root: Path) -> None:
    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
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
                        intent_id="intent-current",
                        problem_statement="Build a Python CLI.",
                        target_outcome="Build a Python CLI.",
                        desired_final_output="A packaged Python CLI.",
                        purpose="Operators need a repeatable command surface.",
                        user_goal="Ship the CLI.",
                        solution_philosophy=["Optimize for accurate code first."],
                        imperatives=["Keep the implementation Python-first."],
                        anti_goals=["Do not widen scope."],
                        success_criteria=["The harness passes."],
                        quality_bar="High",
                        acceptable_tradeoffs=["Prefer explicit code."],
                        unacceptable_tradeoffs=["Do not sacrifice correctness."],
                        scope_constraints=["Keep the repo project-scoped."],
                        explicit_out_of_scope=["Non-Python runtime dependencies."],
                        qa_scope_input="Ship the CLI.",
                        accepted_defaults=["Use uv."],
                        open_questions=[],
                        confidence=0.9,
                    )
                ],
            ),
            (
                runtime.layout.ledger_path("progress-ledger"),
                [
                    PlanRevisionRecord(
                        timestamp=timestamp,
                        record_type="plan_revision",
                        plan_revision="plan-r1",
                        status="accepted",
                        summary="Accepted plan.",
                        authoritative_projection="pydex plan show",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-010-initialize-project",
                        status="queued",
                        title="Initialize the Python project baseline",
                        objective="Turn the approved plan into a runnable Python baseline.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="pydex initialize",
                        allowed_write_paths=["src/**", "tests/**", "docs/**"],
                        forbidden_write_paths=[".pydex/state/**"],
                        validation_commands=["uv run pytest"],
                        worktree_policy="recommended",
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def test_workflow_package_exports_service_lazily() -> None:
    """The initialize workflow package should expose the service lazily."""

    assert initialize_workflow.InitializeWorkflowService is InitializeWorkflowService


def test_workflow_reports_render_text_output() -> None:
    """Workflow reports should render readable plain-text output."""

    inspect_report = InitializeInspectReport(
        status="ready",
        project_root="C:/tmp/project",
        project_name="sample-app",
        module_name="sample_app",
        profile="cli",
        python_version="3.14",
        python_version_source="preferred Python baseline",
        requires_python=">=3.12",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        worktree_policy="recommended",
        pydantic_heavy=False,
        missing_paths=["config/pydex.yaml"],
        blocked_reasons=[],
        notes=["inspection note"],
        validation_commands=[
            InitializeCommandReport(
                name="tests",
                display="uv run pytest",
                argv=["uv", "run", "pytest"],
            )
        ],
    )
    run_report = InitializeRunReport(
        status="initialized",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        created_files=["config/pydex.yaml"],
        updated_files=["pyproject.toml"],
        preserved_files=["README.md"],
        blocked_reasons=[],
        notes=["apply note"],
        toolchain_results=[],
        validation_results=[
            InitializeCommandReport(
                name="tests",
                display="uv run pytest",
                argv=["uv", "run", "pytest"],
                returncode=0,
            )
        ],
    )

    assert "missing_path=config/pydex.yaml" in inspect_report.as_lines()
    assert "validation=tests:0:uv run pytest" in run_report.as_lines()


def test_workflow_service_surfaces_inspect_and_apply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The workflow service should expose the current initialize packet context."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    service = InitializeWorkflowService(tmp_path)
    inspect_report = service.inspect_current_project()
    apply_report = service.apply_current_project()

    assert inspect_report.status == "ready"
    assert inspect_report.next_ready_work_id == "work-010-initialize-project"
    assert inspect_report.worktree_policy == "recommended"
    assert apply_report.status == "initialized"
    assert apply_report.blocked_reasons == []
    assert apply_report.next_ready_work_id is None
    snapshot = RuntimeStateService(tmp_path).derive_current_views()
    assert snapshot.work.done_work_ids == ["work-010-initialize-project"]


def test_initialize_rerun_does_not_complete_non_initialize_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize reruns must not mark the next non-initialize packet as done."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    timestamp = datetime.now(tz=UTC)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    session_path = runtime.layout.ledger_path("session-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    progress_ledger = read_progress_ledger(progress_path)
    session_ledger = read_session_ledger(session_path)
    decision_ledger = read_decision_ledger(decision_path)
    progress_ledger.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-010-initialize-project",
                status="done",
                summary="Completed initialize packet.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkPacketRecord(
                timestamp=timestamp,
                record_type="work_packet",
                work_id="work-020-build-cli-surface",
                status="queued",
                title="Implement the CLI surface",
                objective="Build the CLI surface.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=["work-010-initialize-project"],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**", "docs/**"],
                forbidden_write_paths=[".pydex/state/**"],
                validation_commands=["uv run pytest"],
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, decision_ledger),
            (progress_path, progress_ledger),
            (session_path, session_ledger),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    report = InitializeWorkflowService(tmp_path).apply_current_project()

    assert report.status == "initialized"
    assert report.next_ready_work_id == "work-020-build-cli-surface"
    snapshot = runtime.derive_current_views()
    assert snapshot.work.done_work_ids == ["work-010-initialize-project"]
    assert snapshot.work.next_ready_work_id == "work-020-build-cli-surface"
