"""Workflow-level tests for the PyDex develop engine."""
# pyright: reportPrivateUsage=false, reportUnknownMemberType=false, reportUnknownArgumentType=false

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.replay import _merge_packet_updates
from pydex.state.service import RuntimeStateService
from pydex.workflows import develop as develop_workflow
from pydex.workflows.develop import service as develop_service_module
from pydex.workflows.develop.models import (
    DevelopActionReport,
    DevelopDecisionReport,
    DevelopInspectReport,
)
from pydex.workflows.develop.service import DevelopWorkflowService, ValidationExecution


def _no_changed_paths(_service: DevelopWorkflowService) -> tuple[list[str], list[str]]:
    """Return an empty changed-path set for monkeypatched guardrail checks."""

    return [], []


def _review_path_violation(_service: DevelopWorkflowService) -> tuple[list[str], list[str]]:
    """Return one out-of-scope changed path for guardrail failure tests."""

    return ["src/pydex/review/service.py"], []


def _passing_validation(
    _service: DevelopWorkflowService,
    _packet: WorkPacketRecord,
) -> tuple[list[ValidationExecution], list[str]]:
    """Return one passing validation result."""

    return [
        ValidationExecution(
            name="tests",
            display="uv run pytest tests/workflows/develop -q",
            argv=["uv", "run", "pytest", "tests/workflows/develop", "-q"],
            returncode=0,
            stdout="ok",
            stderr="",
        )
    ], []


def _failing_validation(
    _service: DevelopWorkflowService,
    _packet: WorkPacketRecord,
) -> tuple[list[ValidationExecution], list[str]]:
    """Return one failing validation result."""

    return [
        ValidationExecution(
            name="tests",
            display="uv run pytest tests/workflows/develop -q",
            argv=["uv", "run", "pytest", "tests/workflows/develop", "-q"],
            returncode=1,
            stdout="",
            stderr="failed",
        )
    ], ["tests failed with exit code 1"]


def _py_uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("py", "-3.14", "-m", "uv")


def _missing_uv(_project_root: Path | None = None) -> None:
    del _project_root
    return None


def _seed_develop_runtime(project_root: Path) -> None:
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
                        problem_statement="Build the PyDex develop engine.",
                        target_outcome="Build the PyDex develop engine.",
                        desired_final_output="A native develop workflow with durable state.",
                        purpose="Operators need packet-safe development execution.",
                        user_goal="Ship the develop loop.",
                        solution_philosophy=["Optimize for accurate code first."],
                        imperatives=["Keep the implementation Python-first."],
                        anti_goals=["Do not widen scope."],
                        success_criteria=["The harness passes."],
                        quality_bar="High",
                        acceptable_tradeoffs=["Prefer explicit code."],
                        unacceptable_tradeoffs=["Do not sacrifice correctness."],
                        scope_constraints=["Keep the repo project-scoped."],
                        explicit_out_of_scope=["Non-Python runtime dependencies."],
                        qa_scope_input="Ship the develop workflow.",
                        accepted_defaults=["Use uv."],
                        open_questions=[],
                        confidence=0.92,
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
                        work_id="work-048-develop-engine",
                        status="queued",
                        title="Implement the PyDex develop engine",
                        objective="Encode the packet execution loop.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="pydex develop",
                        allowed_write_paths=[
                            "README.md",
                            "src/pydex/workflows/develop/**",
                            "src/pydex/cli/**",
                            "tests/workflows/develop/**",
                            "tests/cli/**",
                            "docs/**",
                        ],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=[
                            "uv run pytest tests/workflows/develop -q",
                            "uv run pyright src/pydex/workflows/develop",
                            "uv run ruff check src/pydex/workflows/develop",
                            "uv run pip-audit",
                        ],
                        worktree_policy="recommended",
                        acceptance_criteria=[
                            "The develop loop can execute a packet safely.",
                            "Progress updates remain durable.",
                        ],
                        stop_conditions=["Stop on packet authority ambiguity."],
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-049-review-runtime",
                        status="queued",
                        title="Implement the PyDex review runtime",
                        objective="Encode the recursive review runtime.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=["work-048-develop-engine"],
                        handoff_target="pydex develop",
                        allowed_write_paths=["src/pydex/review/**", "tests/review/**", "docs/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=["uv run pytest tests/review -q"],
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def test_workflow_package_exports_service_lazily() -> None:
    """The develop workflow package should expose the service lazily."""

    assert develop_workflow.DevelopWorkflowService is DevelopWorkflowService


def test_reports_render_text_output() -> None:
    """Develop reports should render readable plain-text lines."""

    inspect_report = DevelopInspectReport(
        status="ready",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        next_ready_work_id="work-048-develop-engine",
        active_work_ids=[],
        target_work_id="work-048-develop-engine",
        title="Implement the develop engine",
        packet_status="queued",
        objective="Encode the packet execution loop.",
        handoff_target="pydex develop",
        validation_commands=["uv run pytest"],
    )
    action_report = DevelopActionReport(
        status="done",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        work_id="work-048-develop-engine",
        packet_status="done",
        summary="Completed the packet.",
        validation_state="passed",
        next_ready_work_id="work-049-review-runtime",
    )
    decision_report = DevelopDecisionReport(
        status="recorded",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        work_id="work-048-develop-engine",
        decision_id="dec-architecture-1",
        kind="architecture",
        summary="Keep the develop engine serial by default.",
        rationale=["One lane keeps packet execution semantics predictable."],
        consequences=["Parallel orchestration stays deferred."],
        notes=["Recorded during packet execution."],
    )

    assert "target_work_id=work-048-develop-engine" in inspect_report.as_lines()
    assert "summary=Completed the packet." in action_report.as_lines()
    assert decision_report.as_dict()["decision_id"] == "dec-architecture-1"
    assert "consequence=Parallel orchestration stays deferred." in decision_report.as_lines()


def test_packet_updates_compose_scope_and_validation_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should reflect multiple append-only packet updates in order."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkPacketUpdateRecord(
                timestamp=timestamp,
                record_type="work_packet_update",
                work_id="work-048-develop-engine",
                status="ready",
                plan_revision="plan-r1",
                allowed_write_paths=[
                    "README.md",
                    "src/pydex/workflows/develop/**",
                    "src/pydex/cli/**",
                ],
            ),
            WorkPacketUpdateRecord(
                timestamp=timestamp,
                record_type="work_packet_update",
                work_id="work-048-develop-engine",
                status="ready",
                plan_revision="plan-r1",
                validation_commands=[
                    (
                        "uv run pytest tests/workflows/develop "
                        "tests/cli/test_develop_commands.py -q --no-cov"
                    )
                ],
            ),
        ]
    )
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert "src/pydex/cli/**" in report.allowed_write_paths
    assert report.validation_commands == [
        "uv run pytest tests/workflows/develop tests/cli/test_develop_commands.py -q --no-cov"
    ]


def test_packet_updates_fall_back_to_revisionless_updates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revisionless packet updates should still apply when the active plan revision is selected."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.append(
        WorkPacketUpdateRecord(
            timestamp=timestamp,
            record_type="work_packet_update",
            work_id="work-048-develop-engine",
            status="ready",
            plan_revision=None,
            validation_commands=["uv run pytest tests/workflows/develop -q --no-cov"],
        )
    )
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.validation_commands == ["uv run pytest tests/workflows/develop -q --no-cov"]


def test_inspect_surfaces_current_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The workflow service should surface the next ready develop packet."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.status == "ready"
    assert report.target_work_id == "work-048-develop-engine"
    assert "src/pydex/workflows/develop/**" in report.allowed_write_paths


def test_ready_packet_does_not_block_on_preexisting_dirty_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-existing dirty files should not block the next ready packet before start."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _review_path_violation)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.status == "ready"
    assert report.blocked_reasons == []
    assert any("do not block a ready packet" in note for note in report.notes)


def test_complete_blocks_when_ready_packet_has_out_of_scope_dirty_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completion should fail closed when ready-packet dirt already violates packet scope."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _review_path_violation)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    report = DevelopWorkflowService(tmp_path).complete_current_work(
        summary="Completed the develop engine packet."
    )

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Changed files fall outside the selected packet scope: src/pydex/review/service.py"
    ]


def test_inspect_reports_active_status_for_started_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should surface an active packet after start."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    service.start_current_work()
    report = service.inspect_current_work()

    assert report.status == "active"
    assert report.packet_status == "in_progress"


def test_inspect_surfaces_blocked_packet_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should render canonical blocked packet status as blocked."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkStatusRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_status",
            work_id="work-048-develop-engine",
            status="blocked",
            summary="Blocked on validation.",
            plan_revision="plan-r1",
            validation_state="blocked",
            actor="pydex",
        )
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work("work-048-develop-engine")

    assert report.status == "blocked"
    assert report.packet_status == "blocked"


def test_inspect_explicit_done_packet_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should not present an explicitly completed packet as actionable."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkStatusRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_status",
            work_id="work-048-develop-engine",
            status="done",
            summary="Completed work-048.",
            plan_revision="plan-r1",
            validation_state="passed",
            actor="pydex",
        )
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work("work-048-develop-engine")

    assert report.status == "blocked"
    assert report.packet_status == "done"
    assert report.blocked_reasons == ["work-048-develop-engine is already complete."]


def test_start_appends_progress_and_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Starting the packet should append in-progress state and session memory."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    report = service.start_current_work()
    snapshot = RuntimeStateService(tmp_path).derive_current_views()
    progress = read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert report.status == "in_progress"
    assert snapshot.work.active_work_ids == ["work-048-develop-engine"]
    assert progress[-1].status == "in_progress"
    assert sessions[-1].event == "develop_start"


def test_complete_marks_done_and_advances_next_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completing the packet should validate, record done evidence, and advance the queue."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    report = service.complete_current_work(
        summary="Completed the develop engine packet.",
        done_evidence=["Added the native develop workflow."],
    )
    snapshot = RuntimeStateService(tmp_path).derive_current_views()

    assert report.status == "done"
    assert report.validation_state == "passed"
    assert snapshot.work.done_work_ids == ["work-048-develop-engine"]
    assert snapshot.work.next_ready_work_id == "work-049-review-runtime"
    assert any(
        evidence.startswith("Passed validation:")
        for evidence in report.done_evidence
    )


def test_validate_records_passed_session_checkpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should record a passed checkpoint without mutating packet status."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    progress_before = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )
    report = service.validate_current_work()
    progress_after = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert report.status == "validated"
    assert report.validation_state == "passed"
    assert report.validation_results[0].name == "tests"
    assert progress_before == progress_after
    assert sessions[-1].event == "develop_validate"
    assert sessions[-1].status == "passed"


def test_validate_rejects_completed_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should fail closed when a targeted packet is already done."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkStatusRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_status",
            work_id="work-048-develop-engine",
            status="done",
            summary="Completed work-048.",
            plan_revision="plan-r1",
            validation_state="passed",
            actor="pydex",
        )
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).validate_current_work(
        "work-048-develop-engine"
    )

    assert report.status == "blocked"
    assert report.packet_status == "done"
    assert report.summary == "work-048-develop-engine is already complete."
    assert report.blocked_reasons == ["work-048-develop-engine is already complete."]


def test_validate_records_failed_session_checkpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should record a failed checkpoint and surface the blocker."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _failing_validation)

    service = DevelopWorkflowService(tmp_path)
    progress_before = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )
    report = service.validate_current_work()
    progress_after = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert report.status == "blocked"
    assert report.validation_state == "failed"
    assert report.blocked_reasons == ["tests failed with exit code 1"]
    assert progress_before == progress_after
    assert sessions[-1].event == "develop_validate"
    assert sessions[-1].status == "failed"


def test_complete_records_blocked_status_when_validation_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completion should append a blocked state when packet validation fails."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _failing_validation)

    service = DevelopWorkflowService(tmp_path)
    report = service.complete_current_work(summary="Attempted completion.")
    progress = read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert report.status == "blocked"
    assert report.packet_status == "blocked"
    assert report.validation_results[0].returncode == 1
    assert any("implicitly activated" in note for note in report.notes)
    assert progress[-1].status == "blocked"
    assert sessions[-1].event == "develop_complete"
    assert sessions[-1].status == "blocked"


def test_complete_blocks_when_packet_is_already_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completion should fail closed when the packet is already complete."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    first_report = service.complete_current_work(summary="Completed work-048.")
    second_report = service.complete_current_work(
        summary="Completed work-048 again.",
        work_id="work-048-develop-engine",
    )

    assert first_report.status == "done"
    assert second_report.status == "blocked"
    assert second_report.summary == "work-048-develop-engine is already complete."


def test_complete_blocks_on_scope_violation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completion should fail closed when active-packet changes exceed the packet scope."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    service = DevelopWorkflowService(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    service.start_current_work()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _review_path_violation)
    report = service.complete_current_work(summary="Attempted completion.")
    progress = read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))

    assert report.status == "blocked"
    assert "outside the selected packet scope" in report.blocked_reasons[0]
    assert progress[-1].status == "in_progress"


def test_block_current_work_appends_blocked_progress_and_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit blocking should append durable progress and session rows."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    report = service.block_current_work(
        summary="Blocked on external input.",
        reasons=["Need a user decision."],
    )
    progress = read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert report.status == "blocked"
    assert report.blocked_reasons == ["Need a user decision."]
    assert progress[-1].status == "blocked"
    assert sessions[-1].event == "develop_block"


def test_block_current_work_without_available_packet_fails_cleanly(tmp_path: Path) -> None:
    """Blocking should fail cleanly when there is no active or ready develop packet."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-048-develop-engine",
                status="done",
                summary="Completed work-048.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-049-review-runtime",
                status="done",
                summary="Completed work-049.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()

    report = DevelopWorkflowService(tmp_path).block_current_work(summary="Blocked.")

    assert report.status == "blocked"
    assert report.summary == "No develop packet is available to block."


def test_block_rejects_completed_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocking should fail closed for a packet that is already complete."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    completion = service.complete_current_work(summary="Completed work-048.")
    block_report = service.block_current_work(
        summary="Blocked after completion.",
        work_id="work-048-develop-engine",
    )

    assert completion.status == "done"
    assert block_report.status == "blocked"
    assert block_report.summary == "work-048-develop-engine is already complete."


def test_block_rejects_noncurrent_explicit_packet_when_another_lane_is_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocking a different packet should fail when another develop lane is active."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    service.start_current_work()
    report = service.block_current_work(
        summary="Blocked the wrong packet.",
        work_id="work-049-review-runtime",
    )

    assert report.status == "blocked"
    assert "Another packet is already active." in report.blocked_reasons[0]
    assert report.summary == "Develop block is blocked."


def test_record_decision_appends_decision_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decisions should append durable decision-log rows."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    report = service.record_decision(
        kind="architecture",
        summary="Keep the develop engine serial by default.",
        rationale=["Packet execution semantics should stabilize in one lane first."],
    )
    decisions = read_decision_ledger(service.runtime.layout.ledger_path("decision-log"))

    assert report.status == "recorded"
    assert decisions[-1].summary == "Keep the develop engine serial by default."


def test_record_decision_blocks_when_no_packet_is_available(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision recording should fail closed when no develop packet is active or ready."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-048-develop-engine",
                status="done",
                summary="Completed work-048.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-049-review-runtime",
                status="done",
                summary="Completed work-049.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).record_decision(
        kind="architecture",
        summary="No packet is available.",
        rationale=["The workflow should fail closed."],
    )

    assert report.status == "blocked"
    assert report.work_id is None
    assert report.summary == "Develop decision is blocked."
    assert report.blocked_reasons == [
        "No develop-target packet is currently active or ready."
    ]


def test_record_decision_blocks_noncurrent_explicit_packet_when_another_lane_is_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision recording should fail closed when another develop lane owns packet authority."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    service.start_current_work()

    report = service.record_decision(
        kind="architecture",
        summary="Record against the wrong packet.",
        rationale=["This should fail closed."],
        work_id="work-049-review-runtime",
    )

    assert report.status == "blocked"
    assert report.work_id == "work-049-review-runtime"
    assert "Another packet is already active" in report.blocked_reasons[0]


def test_record_decision_blocks_nondevelop_handoff_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision recording should reject packets that do not hand off through develop."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    updated_progress = []
    for record in read_progress_ledger(progress_path):
        if isinstance(record, WorkPacketRecord) and record.work_id == "work-048-develop-engine":
            updated_progress.append(record.model_copy(update={"handoff_target": "$plan"}))
        else:
            updated_progress.append(record)
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, updated_progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).record_decision(
        kind="architecture",
        summary="Record against a non-develop packet.",
        rationale=["This should fail closed."],
    )

    assert report.status == "blocked"
    assert report.work_id == "work-048-develop-engine"
    assert report.blocked_reasons == [
        "work-048-develop-engine does not hand off through the native develop workflow."
    ]


def test_record_decision_blocks_completed_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision recording should fail closed for a completed packet."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    service.complete_current_work(summary="Completed work-048.")

    report = service.record_decision(
        kind="architecture",
        summary="Record against a completed packet.",
        rationale=["This should fail closed."],
        work_id="work-048-develop-engine",
    )

    assert report.status == "blocked"
    assert report.work_id == "work-048-develop-engine"
    assert report.summary == "work-048-develop-engine is already complete."
    assert report.blocked_reasons == ["work-048-develop-engine is already complete."]


def test_record_decision_generates_distinct_ids_even_when_clock_is_frozen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Decision and session IDs should stay unique even when actions share the same timestamp."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    frozen_now = datetime(2026, 4, 12, 10, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(develop_service_module, "_utc_now", lambda: frozen_now)

    service = DevelopWorkflowService(tmp_path)
    first = service.record_decision(
        kind="architecture",
        summary="Keep the develop engine serial.",
        rationale=["One lane keeps execution predictable."],
    )
    second = service.record_decision(
        kind="architecture",
        summary="Keep the develop engine serial.",
        rationale=["One lane keeps execution predictable."],
    )
    sessions = read_session_ledger(service.runtime.layout.ledger_path("session-ledger"))

    assert first.decision_id != second.decision_id
    assert sessions[-1].session_id != sessions[-2].session_id


def test_active_packet_ignores_preexisting_dirty_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scope checks should ignore dirty files that predate the active packet marker."""

    project_root = tmp_path
    (project_root / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    review_path = project_root / "src" / "pydex" / "review" / "service.py"
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text("value = 1\n", encoding="utf-8")
    old_timestamp = datetime.now(tz=UTC).timestamp() - 3600
    os.utime(review_path, (old_timestamp, old_timestamp))
    _seed_develop_runtime(project_root)

    service = DevelopWorkflowService(project_root)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    start_report = service.start_current_work()
    monkeypatch.setattr(
        DevelopWorkflowService,
        "_collect_changed_paths",
        _review_path_violation,
    )
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    report = service.complete_current_work(summary="Completed despite preexisting dirty files.")

    assert start_report.status == "in_progress"
    assert report.status == "done"
    assert any(
        "predate the active packet" in note
        for note in report.notes
    )


def test_start_returns_existing_active_packet_without_duplicate_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Starting an already active packet should not append duplicate progress rows."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    service = DevelopWorkflowService(tmp_path)
    initial_report = service.start_current_work()
    progress_before = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )
    repeat_report = service.start_current_work()
    progress_after = len(
        read_progress_ledger(service.runtime.layout.ledger_path("progress-ledger"))
    )

    assert initial_report.status == "in_progress"
    assert repeat_report.status == "in_progress"
    assert "already active" in (repeat_report.summary or "")
    assert progress_before == progress_after


def test_start_blocks_when_packet_is_already_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Starting a completed packet should fail closed."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    service = DevelopWorkflowService(tmp_path)
    completion = service.complete_current_work(summary="Completed work-048.")
    start_report = service.start_current_work(work_id="work-048-develop-engine")

    assert completion.status == "done"
    assert start_report.status == "blocked"
    assert start_report.summary == "work-048-develop-engine is already complete."


def test_start_blocks_when_no_packet_is_available(tmp_path: Path) -> None:
    """Starting should fail cleanly when no develop packet is active or ready."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-048-develop-engine",
                status="done",
                summary="Completed work-048.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-049-review-runtime",
                status="done",
                summary="Completed work-049.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()

    report = DevelopWorkflowService(tmp_path).start_current_work()

    assert report.status == "blocked"
    assert report.summary == "Develop start is blocked."


def test_inspect_blocks_when_multiple_packets_are_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should fail closed when packet authority is ambiguous."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-048-develop-engine",
                status="in_progress",
                summary="Started work-048.",
                plan_revision="plan-r1",
                validation_state="pending",
                actor="pydex",
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-049-review-runtime",
                status="in_progress",
                summary="Started work-049.",
                plan_revision="plan-r1",
                validation_state="pending",
                actor="pydex",
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.status == "blocked"
    assert any("Multiple active work packets" in reason for reason in report.blocked_reasons)


def test_inspect_blocks_on_unknown_requested_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should fail cleanly when the requested packet is not executable."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work("work-999")

    assert report.status == "blocked"
    assert "work-999 is not part of the current executable packet set." in report.blocked_reasons


def test_inspect_blocks_when_dependencies_are_unresolved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicitly selecting a downstream packet should enforce dependency readiness."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work("work-049-review-runtime")

    assert report.status == "blocked"
    assert any("unresolved dependencies" in reason for reason in report.blocked_reasons)


def test_inspect_blocks_when_packet_handoff_is_not_develop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspection should reject packets that do not hand off through the develop workflow."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    updated_progress = []
    for record in read_progress_ledger(progress_path):
        if isinstance(record, WorkPacketRecord) and record.work_id == "work-048-develop-engine":
            updated_progress.append(record.model_copy(update={"handoff_target": "$plan"}))
        else:
            updated_progress.append(record)
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, updated_progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.status == "blocked"
    assert any(
        "does not hand off through the native develop workflow" in reason
        for reason in report.blocked_reasons
    )


def test_validate_blocks_when_no_packet_is_available(tmp_path: Path) -> None:
    """Validation should fail cleanly when there is no active or ready develop packet."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-048-develop-engine",
                status="done",
                summary="Completed work-048.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-049-review-runtime",
                status="done",
                summary="Completed work-049.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
        ]
    )
    write_model_ledgers_atomically(
        [
            (decision_path, read_decision_ledger(decision_path)),
            (progress_path, progress),
            (session_path, read_session_ledger(session_path)),
        ]
    )
    runtime.write_current_views()

    report = DevelopWorkflowService(tmp_path).validate_current_work()

    assert report.status == "blocked"
    assert report.summary == "Develop validation is blocked."


def test_inspect_blocks_when_git_status_is_unavailable(tmp_path: Path) -> None:
    """Inspect should fail closed when git status is unavailable for scope enforcement."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stdout=b"")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)
    try:
        report = DevelopWorkflowService(tmp_path).inspect_current_work()
    finally:
        monkeypatch.undo()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
    ]


def test_inspect_blocks_when_git_status_cannot_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should fail closed when the git subprocess cannot start at all."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        raise FileNotFoundError("git is missing")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    report = DevelopWorkflowService(tmp_path).inspect_current_work()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
    ]


def test_run_validation_commands_fail_closed_when_uv_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should fail cleanly when `uv` cannot be resolved locally."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(develop_service_module, "_resolve_uv_command_prefix", _missing_uv)

    service = DevelopWorkflowService(tmp_path)
    packet = service._resolve_context(None).packet
    assert packet is not None

    results, blocked_reasons = service._run_validation_commands(packet)

    assert results == []
    assert blocked_reasons == ["uv is not installed locally. Install it before validating."]


def test_run_validation_commands_stop_after_first_real_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should execute commands in order and stop after the first failure."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(
        develop_service_module,
        "_resolve_uv_command_prefix",
        _py_uv_command,
    )

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> SimpleNamespace:
        calls.append(argv)
        if len(calls) == 1:
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="failed")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    service = DevelopWorkflowService(tmp_path)
    packet = service._resolve_context(None).packet
    assert packet is not None
    packet = packet.model_copy(
        update={
            "validation_commands": [
                "uv run pytest tests/workflows/develop -q",
                "uv run pyright src/pydex/workflows/develop",
            ]
        }
    )

    results, blocked_reasons = service._run_validation_commands(packet)

    assert len(results) == 2
    assert calls[0] == ["py", "-3.14", "-m", "uv", "run", "pytest", "tests/workflows/develop", "-q"]
    assert blocked_reasons == [
        "typecheck failed with exit code 1: uv run pyright src/pydex/workflows/develop"
    ]


def test_run_validation_commands_report_missing_executable_startup_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should convert missing executables into blocked reasons instead of crashing."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(
        develop_service_module,
        "_resolve_uv_command_prefix",
        _py_uv_command,
    )
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        raise FileNotFoundError("missing executable")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    service = DevelopWorkflowService(tmp_path)
    packet = service._resolve_context(None).packet
    assert packet is not None
    packet = packet.model_copy(update={"validation_commands": ["missing-tool --check"]})

    results, blocked_reasons = service._run_validation_commands(packet)

    assert results == []
    assert "Could not start validation command `missing-tool --check`" in blocked_reasons[0]


def test_run_validation_commands_timeout_becomes_blocked_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation subprocesses should be bounded and reported cleanly on timeout."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)
    monkeypatch.setattr(
        develop_service_module,
        "_resolve_uv_command_prefix",
        _py_uv_command,
    )
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    def fake_run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        assert kwargs["timeout"] == develop_service_module._VALIDATION_COMMAND_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(cmd=argv, timeout=30, output="partial")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    service = DevelopWorkflowService(tmp_path)
    packet = service._resolve_context(None).packet
    assert packet is not None
    packet = packet.model_copy(update={"validation_commands": ["uv run pytest"]})

    results, blocked_reasons = service._run_validation_commands(packet)

    assert len(results) == 1
    assert results[0].returncode == -9
    assert results[0].stdout == "partial"
    assert blocked_reasons == [
        "tests timed out after 1800 seconds: uv run pytest",
    ]


def test_run_validation_commands_require_nonempty_command_list(tmp_path: Path) -> None:
    """Validation should fail closed when a packet has no commands to run."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    service = DevelopWorkflowService(tmp_path)
    base_packet = service._resolve_context(None).packet
    assert base_packet is not None

    results, blocked_reasons = service._run_validation_commands(
        base_packet.model_copy(update={"validation_commands": []})
    )

    assert results == []
    assert blocked_reasons == ["work-048-develop-engine has no validation commands to run."]


def test_collect_changed_paths_parses_git_porcelain_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git status output should normalize repository-relative paths."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(
            returncode=0,
            stdout=b" M src\\pydex\\cli\\app.py\0?? tests\\cli\\test_develop_commands.py\0",
        )

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    changed_paths, notes = DevelopWorkflowService(tmp_path)._collect_changed_paths()

    assert changed_paths == ["src/pydex/cli/app.py", "tests/cli/test_develop_commands.py"]
    assert notes == []


def test_collect_changed_paths_warns_when_git_status_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git failures should degrade to operator-discipline notes instead of crashing."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(returncode=1, stdout=b"")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    changed_paths, notes = DevelopWorkflowService(tmp_path)._collect_changed_paths()

    assert changed_paths == []
    assert "Git status is unavailable" in notes[0]


def test_collect_changed_paths_warns_when_git_status_cannot_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Git startup failures should also fail closed into the unavailable note."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    _seed_develop_runtime(tmp_path)

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        raise OSError("git unavailable")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    changed_paths, notes = DevelopWorkflowService(tmp_path)._collect_changed_paths()

    assert changed_paths == []
    assert notes == [
        "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
    ]


def test_develop_service_helper_functions_cover_path_and_revision_logic(
    tmp_path: Path,
) -> None:
    """Path, revision, and validation helpers should behave deterministically."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    packet = WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id="work-048-develop-engine",
        status="queued",
        title="Implement the develop engine",
        objective="Encode the packet execution loop.",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=[],
        handoff_target="pydex develop",
        allowed_write_paths=["README.md"],
        forbidden_write_paths=["src/pydex/mcp/**"],
        validation_commands=["uv run pytest tests/workflows/develop -q"],
    )
    update = WorkPacketUpdateRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet_update",
        work_id="work-048-develop-engine",
        status="ready",
        plan_revision="plan-r1",
        title="Updated title",
        why_now="Updated rationale",
        allowed_write_paths=["docs/**"],
        forbidden_write_paths=["src/pydex/review/**"],
        validation_commands=["uv run pyright src/pydex/workflows/develop"],
    )
    merged = _merge_packet_updates(packet, [update])
    tracked_file = tmp_path / "README.md"
    tracked_file.write_text("docs\n", encoding="utf-8")
    old_timestamp = datetime.now(tz=UTC).timestamp() - 3600
    os.utime(tracked_file, (old_timestamp, old_timestamp))

    service = DevelopWorkflowService(tmp_path)

    assert merged.title == "Updated title"
    assert merged.why_now == "Updated rationale"
    assert merged.allowed_write_paths == ["docs/**"]
    assert merged.forbidden_write_paths == ["src/pydex/review/**"]
    assert merged.validation_commands == ["uv run pyright src/pydex/workflows/develop"]
    assert develop_service_module._revision_priority("plan-r1", None) == 1
    assert develop_service_module._revision_priority(None, "plan-r1") == 1
    assert develop_service_module._revision_priority("plan-r1", "plan-r1") == 2
    assert develop_service_module._revision_priority("plan-r2", "plan-r1") == 0
    assert develop_service_module._validation_name(["uv", "run", "pytest"], 1) == "tests"
    assert develop_service_module._validation_name(["uv", "run", "pyright"], 2) == "typecheck"
    assert develop_service_module._validation_name(["uv", "run", "ruff", "check"], 3) == "lint"
    assert (
        develop_service_module._validation_name(["uv", "run", "pip-audit"], 4)
        == "dependency_audit"
    )
    assert (
        develop_service_module._validation_name(["uv", "run", "pyplexity", "check"], 5)
        == "quality_gate"
    )
    assert develop_service_module._validation_name(["python", "-m", "pydex"], 6) == "validation_6"
    assert (
        develop_service_module._split_command("uv run pytest tests/workflows/develop -q")[0]
        == "uv"
    )
    assert develop_service_module._split_command(
        '"C:/Program Files/Python/python.exe" -m pytest'
    )[0] == "C:/Program Files/Python/python.exe"
    assert develop_service_module._materialize_validation_command(
        ["uv", "run", "pytest"],
        uv_command_prefix=("py", "-3.14", "-m", "uv"),
    ) == ["py", "-3.14", "-m", "uv", "run", "pytest"]
    assert develop_service_module._materialize_validation_command(
        ["python", "-m", "pydex"],
        uv_command_prefix=("py", "-3.14", "-m", "uv"),
    ) == ["python", "-m", "pydex"]
    assert develop_service_module._matches_any("README.md", ["README.md"], tmp_path)
    assert develop_service_module._matches_any(
        "README.md",
        [(tmp_path / "README.md").resolve().as_posix()],
        tmp_path,
    )
    assert develop_service_module._is_absolute_pattern(
        (tmp_path / "README.md").resolve().as_posix()
    )
    assert not develop_service_module._is_absolute_pattern("README.md")
    assert develop_service_module._is_ignored_system_path(".pydex/current/current-work.json")
    assert not develop_service_module._is_ignored_system_path("src/pydex/cli/app.py")
    assert (
        develop_service_module._normalize_relative_path("src\\pydex\\cli\\app.py")
        == "src/pydex/cli/app.py"
    )
    assert not develop_service_module._path_changed_after_marker(
        tmp_path,
        "README.md",
        datetime.now(tz=UTC),
    )
    assert develop_service_module._path_changed_after_marker(
        tmp_path,
        "missing.txt",
        datetime.now(tz=UTC),
    )
    assert service._scope_candidate_paths(
        progress=[],
        packet=packet.model_copy(update={"status": "in_progress"}),
        changed_paths=["README.md"],
        selected_revision="plan-r1",
        notes=[],
    ) == ["README.md"]
