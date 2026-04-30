"""Workflow-level tests for the PyDex initialize engine."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.evidence import ValidationEvidenceService, build_validation_command_spec
from pydex.initialize import service as initialize_service_module
from pydex.initialize.service import CommandExecution, InitializeCommand, InitializeContext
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
    read_validation_ledger,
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
                        target_users=["PyDex operators"],
                        primary_workflows=[
                            "An operator initializes a Python project before development."
                        ],
                        failure_modes=[
                            "Ambiguous initialization intent blocks before scaffolding."
                        ],
                        validation_expectations=[
                            "Initialize validation and the baseline harness pass."
                        ],
                        architecture_assumptions=[
                            "Keep initialize state in append-only PyDex ledgers."
                        ],
                        autonomy_boundaries=[
                            "Ask before changing setup/toolchain scope."
                        ],
                        acceptable_tradeoffs=["Prefer explicit code."],
                        unacceptable_tradeoffs=["Do not sacrifice correctness."],
                        scope_constraints=["Keep the repo project-scoped."],
                        explicit_out_of_scope=["Non-Python runtime dependencies."],
                        qa_scope_input="Ship the CLI.",
                        accepted_defaults=["Use uv."],
                        open_questions=[],
                        material_open_questions=[],
                        readiness_posture="ready",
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


def _replace_initialize_decisions(project_root: Path, decisions: list[DecisionRecord]) -> None:
    """Replace the decision ledger while preserving progress and session ledgers."""

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    session_path = runtime.layout.ledger_path("session-ledger")
    write_model_ledgers_atomically(
        [
            (runtime.layout.ledger_path("decision-log"), decisions),
            (progress_path, read_progress_ledger(progress_path)),
            (session_path, read_session_ledger(session_path)),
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
        if command.name == "create_venv":
            (project_root / ".venv" / "Scripts").mkdir(parents=True, exist_ok=True)
            (project_root / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
            (project_root / ".venv" / "pyvenv.cfg").write_text(
                "version = 3.14.0\n",
                encoding="utf-8",
            )
        if command.name == "quality_gate":
            artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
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


def test_initialize_apply_reuses_matching_validation_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second initialize apply should skip validation when all evidence is reusable."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        if command.name == "quality_gate":
            artifact = tmp_path / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
        if command.name == "create_venv":
            (tmp_path / ".venv" / "Scripts").mkdir(parents=True, exist_ok=True)
            (tmp_path / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
            (tmp_path / ".venv" / "pyvenv.cfg").write_text(
                "version = 3.14.0\n",
                encoding="utf-8",
            )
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
    first_report = service.apply_current_project()
    assert first_report.status == "initialized"
    source_evidence_by_display = {
        result.display: result.evidence_id for result in first_report.validation_results
    }

    def fail_if_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        del project_root
        raise AssertionError(f"unexpected validation run: {command.display}")

    monkeypatch.setattr("pydex.initialize.service._run_command", fail_if_run)
    second_report = InitializeWorkflowService(tmp_path).apply_current_project(
        reuse=True,
        explain_reuse=True,
    )

    assert second_report.status == "initialized"
    assert {result.evidence_status for result in second_report.validation_results} == {"reused"}
    assert {
        result.display: result.reused_from_evidence_id
        for result in second_report.validation_results
    } == source_evidence_by_display
    assert any("reused" in note.casefold() for note in second_report.notes)


def test_initialize_reuse_still_applies_toolchain_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reusable validation evidence must not skip required initialize side effects."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeWorkflowService(tmp_path)
    context = InitializeContext(
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        target_outcome="Build a Python CLI.",
        desired_final_output="A packaged Python CLI.",
        purpose="Operators need a repeatable command surface.",
        accepted_defaults=("Use uv.",),
        worktree_policy="recommended",
    )
    inspection = service.initializer.inspect(context)
    packet = next(
        record
        for record in read_progress_ledger(
            RuntimeStateService(tmp_path).layout.ledger_path("progress-ledger")
        )
        if isinstance(record, WorkPacketRecord)
        and record.work_id == "work-010-initialize-project"
    )
    artifact = tmp_path / ".pydex" / "artifacts" / "pyplexity.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}", encoding="utf-8")
    evidence_service = ValidationEvidenceService(tmp_path)
    for command in inspection.validation_commands:
        evidence_service.record_execution(
            build_validation_command_spec(
                work_id=packet.work_id,
                plan_revision="plan-r1",
                tier="baseline",
                command_name=command.name,
                display=command.display,
                argv=command.argv,
                cwd=tmp_path,
                allowed_write_paths=packet.allowed_write_paths,
                forbidden_write_paths=packet.forbidden_write_paths,
                artifact_paths=(
                    [".pydex/artifacts/pyplexity.json"]
                    if command.name == "quality_gate"
                    else []
                ),
            ),
            returncode=0,
            stdout="passed",
            stderr="",
            duration_seconds=1.0,
        )

    executed_commands: list[str] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        executed_commands.append(command.name)
        if command.name == "create_venv":
            (project_root / ".venv" / "Scripts").mkdir(parents=True, exist_ok=True)
            (project_root / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
            (project_root / ".venv" / "pyvenv.cfg").write_text(
                "version = 3.14.0\n",
                encoding="utf-8",
            )
        if command.name == "quality_gate":
            artifact.write_text("{}", encoding="utf-8")
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    report = InitializeWorkflowService(tmp_path).apply_current_project(reuse=True)

    assert report.status == "initialized"
    assert "create_venv" in executed_commands
    assert any(command in executed_commands for command in ["tests", "quality_gate"])
    assert {result.evidence_status for result in report.validation_results} == {"passed"}


def test_initialize_reuse_probe_does_not_write_partial_markers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should only write reuse markers after every command is reusable."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)
    service = InitializeWorkflowService(tmp_path)
    context = InitializeContext(
        plan_revision="plan-r1",
        next_ready_work_id="work-010-initialize-project",
        target_outcome="Build a Python CLI.",
        desired_final_output="A packaged Python CLI.",
        purpose="Operators need a repeatable command surface.",
        accepted_defaults=("Use uv.",),
        worktree_policy="recommended",
    )
    inspection = service.initializer.inspect(context)
    packet = next(
        record
        for record in read_progress_ledger(
            RuntimeStateService(tmp_path).layout.ledger_path("progress-ledger")
        )
        if isinstance(record, WorkPacketRecord)
        and record.work_id == "work-010-initialize-project"
    )
    first_command = inspection.validation_commands[0]
    ValidationEvidenceService(tmp_path).record_execution(
        build_validation_command_spec(
            work_id=packet.work_id,
            plan_revision="plan-r1",
            tier="baseline",
            command_name=first_command.name,
            display=first_command.display,
            argv=first_command.argv,
            cwd=tmp_path,
            allowed_write_paths=packet.allowed_write_paths,
            forbidden_write_paths=packet.forbidden_write_paths,
        ),
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )
    validation_displays = {command.display for command in inspection.validation_commands}
    executed_validation: list[str] = []

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        if command.name == "quality_gate":
            artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
        if command.display in validation_displays:
            executed_validation.append(command.display)
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
            duration_seconds=0.25,
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)
    report = service.apply_current_project(reuse=True)
    ledger = read_validation_ledger(
        RuntimeStateService(tmp_path).layout.ledger_path("validation-ledger")
    )

    assert report.status == "initialized"
    assert executed_validation == [command.display for command in inspection.validation_commands]
    assert "reused" not in [record.status for record in ledger]


def test_initialize_validation_startup_error_records_blocked_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize startup failures should produce report rows and blocked evidence."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def no_toolchain(
        **_kwargs: object,
    ) -> tuple[tuple[CommandExecution, ...], tuple[str, ...]]:
        return (), ()

    monkeypatch.setattr(initialize_service_module, "_bootstrap_toolchain", no_toolchain)

    def fail_to_start(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("missing executable")

    monkeypatch.setattr(initialize_service_module.subprocess, "run", fail_to_start)

    report = InitializeWorkflowService(tmp_path).apply_current_project()
    ledger = read_validation_ledger(
        RuntimeStateService(tmp_path).layout.ledger_path("validation-ledger")
    )

    assert report.status == "blocked"
    assert report.validation_results
    assert report.validation_results[0].returncode == -127
    assert report.validation_results[0].evidence_status == "blocked"
    assert any(
        "Post-init harness validation failed" in reason
        for reason in report.blocked_reasons
    )
    assert ledger[-1].status == "blocked"


def test_initialize_blocks_incomplete_current_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should not complete when a successful validation lacks required artifacts."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        if command.name == "create_venv":
            (project_root / ".venv" / "Scripts").mkdir(parents=True, exist_ok=True)
            (project_root / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
            (project_root / ".venv" / "pyvenv.cfg").write_text(
                "version = 3.14.0\n",
                encoding="utf-8",
            )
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

    assert report.status == "blocked"
    assert any(
        result.name == "quality_gate" and result.evidence_status == "blocked"
        for result in report.validation_results
    )
    assert any(
        "could not be fingerprinted completely" in reason
        for reason in report.blocked_reasons
    )


def test_initialize_inspect_blocks_legacy_intent_without_readiness_posture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should fail closed when accepted intent predates readiness posture."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    decision_path = runtime.layout.ledger_path("decision-log")
    legacy_decisions = [
        record.model_copy(update={"readiness_posture": None})
        for record in read_decision_ledger(decision_path)
    ]
    _replace_initialize_decisions(tmp_path, legacy_decisions)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    report = InitializeWorkflowService(tmp_path).inspect_current_project()

    assert report.status == "blocked"
    assert any("readiness posture" in reason for reason in report.blocked_reasons)


def test_initialize_apply_blocks_legacy_intent_before_scaffold(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should not scaffold when the accepted intent is ambiguous."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    decision_path = runtime.layout.ledger_path("decision-log")
    legacy_decisions = [
        record.model_copy(update={"readiness_posture": None})
        for record in read_decision_ledger(decision_path)
    ]
    _replace_initialize_decisions(tmp_path, legacy_decisions)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    report = InitializeWorkflowService(tmp_path).apply_current_project()

    assert report.status == "blocked"
    assert report.created_files == []
    assert report.updated_files == []
    assert any("readiness posture" in reason for reason in report.blocked_reasons)


def test_initialize_apply_blocks_ready_intent_without_material_question_tracking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ready legacy intents must explicitly record material-question state."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    _seed_initialize_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    decision_path = runtime.layout.ledger_path("decision-log")
    raw_rows = [
        json.loads(line)
        for line in decision_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for row in raw_rows:
        row.pop("material_open_questions", None)
        row["readiness_posture"] = "ready"
    decision_path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in raw_rows),
        encoding="utf-8",
    )
    runtime.write_current_views()
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    report = InitializeWorkflowService(tmp_path).apply_current_project()

    assert report.status == "blocked"
    assert report.created_files == []
    assert report.updated_files == []
    assert any("material ambiguity tracking" in reason for reason in report.blocked_reasons)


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
        if command.name == "quality_gate":
            artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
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
