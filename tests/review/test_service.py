"""Workflow-level tests for the PyDex review runtime."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from pydex.evidence import ValidationCommandSpec, ValidationEvidenceService
from pydex.models.state import (
    AcceptanceEvidenceSpec,
    DecisionRecord,
    PlanRevisionRecord,
    ReadinessContract,
    UserJourneySpec,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.review import ReviewWorkflowService
from pydex.review import service as review_service_module
from pydex.review.models import ReviewHistoryReport, ReviewInspectReport, ReviewRunReport
from pydex.review.service import ReviewValidationExecution
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    read_validation_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService


def _seed_review_runtime(
    project_root: Path,
    *,
    review_handoff: str = "pydex review",
    include_source: bool = True,
    include_tests: bool = True,
    include_docs: bool = True,
    review_status: str = "queued",
    review_dependencies: list[str] | None = None,
    review_allowed_write_paths: list[str] | None = None,
    review_forbidden_write_paths: list[str] | None = None,
    readiness_contract: ReadinessContract | None = None,
) -> None:
    (project_root / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    if include_source:
        (project_root / "src" / "pydex" / "review").mkdir(parents=True, exist_ok=True)
        (project_root / "src" / "pydex" / "review" / "service.py").write_text(
            '"""review runtime"""\n',
            encoding="utf-8",
        )
    if include_tests:
        (project_root / "tests" / "review").mkdir(parents=True, exist_ok=True)
        (project_root / "tests" / "review" / "test_runtime.py").write_text(
            '"""review tests"""\n\n\ndef test_ok() -> None:\n    assert True\n',
            encoding="utf-8",
        )
    if include_docs:
        (project_root / "docs").mkdir(parents=True, exist_ok=True)
        (project_root / "docs" / "review-engine.md").write_text(
            "# Review Engine\n",
            encoding="utf-8",
        )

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
                        problem_statement="Build the PyDex review runtime.",
                        target_outcome="Build the PyDex review runtime.",
                        desired_final_output="A review runtime with durable pass history.",
                        purpose="Operators need a first-class recursive review surface.",
                        target_users=["PyDex operators"],
                        primary_workflows=[
                            "An operator prepares and runs recursive review for a ready packet."
                        ],
                        failure_modes=["Unresolved scope or evidence gaps block review."],
                        validation_expectations=["Focused review tests and baseline checks pass."],
                        architecture_assumptions=[
                            "Keep review state in append-only PyDex ledgers."
                        ],
                        autonomy_boundaries=[
                            "Ask before widening review scope or accepting scope creep."
                        ],
                        qa_scope_input="Ship the native review runtime.",
                        accepted_defaults=["Use uv."],
                        material_open_questions=[],
                        readiness_posture="ready",
                        confidence=0.93,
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
                        status="done",
                        title="Implement the PyDex develop engine",
                        objective="Encode the develop workflow.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="pydex develop",
                        allowed_write_paths=["src/pydex/review/**", "tests/review/**", "docs/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=[
                            "uv run pytest tests/review -q",
                            "uv run pyright src/pydex/review",
                            "uv run ruff check src/pydex/review tests/review",
                            "uv run pip-audit",
                        ],
                        acceptance_criteria=["The develop runtime is complete."],
                    ),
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
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-049-review-runtime",
                        status=review_status,
                        title="Implement the PyDex review runtime",
                        objective="Encode the recursive review loop.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=(
                            review_dependencies
                            if review_dependencies is not None
                            else ["work-048-develop-engine"]
                        ),
                        handoff_target=review_handoff,
                        allowed_write_paths=(
                            review_allowed_write_paths
                            if review_allowed_write_paths is not None
                            else ["docs/**"]
                        ),
                        forbidden_write_paths=(
                            review_forbidden_write_paths
                            if review_forbidden_write_paths is not None
                            else ["src/pydex/mcp/**"]
                        ),
                        validation_commands=[
                            "uv run pytest tests/review -q",
                            "uv run pyright src/pydex/review",
                            "uv run ruff check src/pydex/review tests/review",
                            "uv run pip-audit",
                        ],
                        acceptance_criteria=[
                            "Recursive review enforces harness gating.",
                            "Review reporting is durable and inspectable.",
                        ],
                        readiness_contract=readiness_contract,
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def _append_ambiguous_intent(project_root: Path) -> None:
    """Append an accepted intent with unresolved material planning questions."""

    runtime = RuntimeStateService(project_root)
    decision_path = runtime.layout.ledger_path("decision-log")
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decisions = read_decision_ledger(decision_path)
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    decisions.append(
        DecisionRecord(
            timestamp=timestamp,
            decision_id="dec-intent-ambiguous",
            status="accepted",
            kind="intent_contract",
            plan_revision="plan-r1",
            intent_id="intent-current",
            problem_statement="Build the PyDex review runtime.",
            target_outcome="Build the PyDex review runtime.",
            desired_final_output="A review runtime with durable pass history.",
            purpose="Operators need a first-class recursive review surface.",
            material_open_questions=["Which reviewed workflow proves QA readiness?"],
            readiness_posture="needs_clarification",
            confidence=0.6,
        )
    )
    progress.append(
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="plan-r1",
            status="accepted",
            summary="Accepted ambiguous test intent.",
            authoritative_projection="test fixture",
        )
    )
    write_model_ledgers_atomically([(decision_path, decisions), (progress_path, progress)])
    runtime.write_current_views()


def _append_legacy_intent_without_posture(project_root: Path) -> None:
    """Append a legacy accepted intent that predates readiness posture."""

    runtime = RuntimeStateService(project_root)
    decision_path = runtime.layout.ledger_path("decision-log")
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decisions = read_decision_ledger(decision_path)
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    decisions.append(
        DecisionRecord(
            timestamp=timestamp,
            decision_id="dec-intent-legacy",
            status="accepted",
            kind="intent_contract",
            plan_revision="plan-r1",
            intent_id="intent-current",
            problem_statement="Build the PyDex review runtime.",
            target_outcome="Build the PyDex review runtime.",
            desired_final_output="A review runtime with durable pass history.",
            purpose="Operators need a first-class recursive review surface.",
            confidence=0.6,
        )
    )
    progress.append(
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="plan-r1",
            status="accepted",
            summary="Accepted legacy test intent.",
            authoritative_projection="test fixture",
        )
    )
    write_model_ledgers_atomically([(decision_path, decisions), (progress_path, progress)])
    runtime.write_current_views()


def _passing_validation(
    _service: ReviewWorkflowService,
    _packet: WorkPacketRecord,
    **_kwargs: object,
) -> tuple[list[ReviewValidationExecution], list[str]]:
    return [
        ReviewValidationExecution(
            name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            returncode=0,
            stdout="ok",
            stderr="",
            evidence_id="ev-tests",
            evidence_status="passed",
        ),
        ReviewValidationExecution(
            name="typecheck",
            display="uv run pyright src/pydex/review",
            argv=["uv", "run", "pyright", "src/pydex/review"],
            returncode=0,
            stdout="0 errors",
            stderr="",
            evidence_id="ev-typecheck",
            evidence_status="passed",
        ),
        ReviewValidationExecution(
            name="lint",
            display="uv run ruff check src/pydex/review tests/review",
            argv=["uv", "run", "ruff", "check", "src/pydex/review", "tests/review"],
            returncode=0,
            stdout="",
            stderr="",
            evidence_id="ev-lint",
            evidence_status="passed",
        ),
        ReviewValidationExecution(
            name="dependency_audit",
            display="uv run pip-audit",
            argv=["uv", "run", "pip-audit"],
            returncode=0,
            stdout="No known vulnerabilities",
            stderr="",
            evidence_id="ev-dependency-audit",
            evidence_status="passed",
        ),
    ], []


def _failing_validation(
    _service: ReviewWorkflowService,
    _packet: WorkPacketRecord,
    **_kwargs: object,
) -> tuple[list[ReviewValidationExecution], list[str]]:
    return [
        ReviewValidationExecution(
            name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            returncode=1,
            stdout="",
            stderr="failed",
        )
    ], ["tests failed with exit code 1: uv run pytest tests/review -q"]


def _append_terminal_review_packet(project_root: Path, *, work_id: str) -> None:
    """Append a later terminal review-handoff packet to the seeded review runtime."""

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    progress.extend(
        [
            WorkPacketRecord(
                timestamp=timestamp,
                record_type="work_packet",
                work_id=work_id,
                status="done",
                title="Terminal release review",
                objective="Validate the final release handoff.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=["work-049-review-runtime"],
                handoff_target="pydex review",
                allowed_write_paths=["docs/**"],
                forbidden_write_paths=["src/pydex/mcp/**"],
                validation_commands=[
                    "uv run pytest tests/review -q",
                    "uv run pyright src/pydex/review",
                    "uv run ruff check src/pydex/review tests/review",
                    "uv run pip-audit",
                ],
                acceptance_criteria=["Terminal release review is complete."],
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id=work_id,
                status="done",
                summary="Completed the terminal release review packet.",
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


def _append_release_signoff_packets(project_root: Path) -> None:
    """Append later review packets so the terminal packet exercises repo-level sign-off."""

    runtime = RuntimeStateService(project_root)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    progress = read_progress_ledger(progress_path)
    timestamp = datetime.now(tz=UTC)
    (project_root / "docs").mkdir(parents=True, exist_ok=True)
    (project_root / "docs" / "release-hardening.md").write_text(
        "# Release hardening\n",
        encoding="utf-8",
    )
    (project_root / "docs" / "extension-surface-proof.md").write_text(
        "# Extension surface proof\n",
        encoding="utf-8",
    )
    progress.extend(
        [
            WorkPacketRecord(
                timestamp=timestamp,
                record_type="work_packet",
                work_id="work-090-release-hardening",
                status="done",
                title="Release hardening",
                objective="Harden the full product release.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=["work-049-review-runtime"],
                handoff_target="pydex review",
                allowed_write_paths=["docs/release-hardening.md"],
                forbidden_write_paths=["src/pydex/mcp/**"],
                validation_commands=[
                    "uv run pytest tests/review -q",
                    "uv run pyright src/pydex/review",
                    "uv run ruff check src/pydex/review tests/review",
                    "uv run pip-audit",
                ],
                acceptance_criteria=["Release hardening is complete."],
            ),
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-090-release-hardening",
                status="done",
                summary="Completed release hardening.",
                plan_revision="plan-r1",
                validation_state="passed",
                actor="pydex",
            ),
            WorkPacketRecord(
                timestamp=timestamp,
                record_type="work_packet",
                work_id="work-095-extension-surface-proof",
                status="queued",
                title="Terminal release review",
                objective="Validate the final release handoff.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=["work-090-release-hardening"],
                handoff_target="pydex review",
                allowed_write_paths=["docs/extension-surface-proof.md"],
                forbidden_write_paths=["src/pydex/mcp/**"],
                validation_commands=[
                    "uv run pytest tests/review -q",
                    "uv run pyright src/pydex/review",
                    "uv run ruff check src/pydex/review tests/review",
                    "uv run pip-audit",
                ],
                acceptance_criteria=["Terminal release review is complete."],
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


def test_review_package_exports_service_lazily() -> None:
    """The review package should expose the workflow service lazily."""

    assert ReviewWorkflowService is not None


def test_inspect_surfaces_next_ready_review_packet(
    tmp_path: Path,
) -> None:
    """Inspection should surface the next ready review-target packet."""

    _seed_review_runtime(tmp_path)

    report = ReviewWorkflowService(tmp_path).inspect_current_review()

    assert isinstance(report, ReviewInspectReport)
    assert report.status == "ready"
    assert report.target_work_id == "work-049-review-runtime"
    assert "Solution Architect" in report.reviewer_roles


def test_inspect_blocks_when_no_review_target_exists(tmp_path: Path) -> None:
    """Inspection should fail closed when no packet hands off through review."""

    _seed_review_runtime(tmp_path, review_handoff="$develop")

    report = ReviewWorkflowService(tmp_path).inspect_current_review()

    assert report.status == "blocked"
    assert report.blocked_reasons == ["No review-target packet is currently active or ready."]


def test_inspect_blocks_unresolved_material_plan_ambiguity(tmp_path: Path) -> None:
    """Review should not run from an accepted plan with material ambiguity."""

    _seed_review_runtime(tmp_path)
    _append_ambiguous_intent(tmp_path)

    report = ReviewWorkflowService(tmp_path).inspect_current_review()

    assert report.status == "blocked"
    assert any("unresolved material ambiguity" in reason for reason in report.blocked_reasons)
    assert any(
        "Which reviewed workflow proves QA readiness?" in reason
        for reason in report.blocked_reasons
    )


def test_inspect_blocks_legacy_intent_without_readiness_posture(tmp_path: Path) -> None:
    """Legacy accepted intents should fail closed until planning is refreshed."""

    _seed_review_runtime(tmp_path)
    _append_legacy_intent_without_posture(tmp_path)

    report = ReviewWorkflowService(tmp_path).inspect_current_review()

    assert report.status == "blocked"
    assert any("missing a valid readiness posture" in reason for reason in report.blocked_reasons)


def test_explicit_work_id_blocks_nonreview_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit packet id should still honor the native review handoff contract."""

    _seed_review_runtime(tmp_path, review_handoff="$develop")
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "blocked"
    assert report.work_id == "work-049-review-runtime"
    assert report.blocked_reasons == [
        "work-049-review-runtime does not hand off through the native review workflow."
    ]


def test_explicit_work_id_can_recheck_a_completed_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit packet id should allow post-completion packet rechecks."""

    _seed_review_runtime(tmp_path, review_status="done")
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "clean"
    assert report.work_id == "work-049-review-runtime"


def test_explicit_work_id_can_recheck_a_completed_nonreview_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit completed packet should allow a historical recheck after handoff changes."""

    _seed_review_runtime(tmp_path, review_handoff="$develop", review_status="done")
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "clean"
    assert report.work_id == "work-049-review-runtime"
    assert any(
        note == "Explicit completed-packet recheck bypassed the current handoff target."
        for note in report.notes
    )


def test_review_blocks_explicit_recheck_when_a_different_packet_is_active(
    tmp_path: Path,
) -> None:
    """Review should not advance an explicit packet while another lane is already active."""

    _seed_review_runtime(tmp_path)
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
            status="in_progress",
            summary="Develop lane is active.",
            plan_revision="plan-r1",
            validation_state="pending",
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

    report = ReviewWorkflowService(tmp_path).inspect_current_review("work-049-review-runtime")

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Another packet is already active. Finish or resolve the active lane before "
        "running review.",
        "work-049-review-runtime has unresolved dependencies and cannot enter review yet.",
    ]


def test_prepare_blocks_on_validation_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should fail closed when the pre-review harness fails."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "tests failed with exit code 1: uv run pytest tests/review -q"
    ]


def test_prepare_blocks_when_no_review_target_exists(tmp_path: Path) -> None:
    """Prepare should fail closed when no review-target packet is available."""

    _seed_review_runtime(tmp_path, review_handoff="$develop")

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "blocked"
    assert report.blocked_reasons == ["No review-target packet is currently active or ready."]


def test_prepare_persists_current_review_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should persist the current review bundle under `.pydex/review`."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "ready"
    bundle_path = tmp_path / ".pydex" / "review" / "current-review.json"
    assert bundle_path.exists()
    assert report.bundle_path == str(bundle_path)
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert payload["status"] == "ready"
    assert payload["work_id"] == "work-049-review-runtime"
    assert payload["pass_number"] == 1


def test_prepare_persists_blocked_current_review_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked prepare should still persist the current review bundle."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "blocked"
    bundle_path = tmp_path / ".pydex" / "review" / "current-review.json"
    assert bundle_path.exists()
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert payload["status"] == "blocked"
    assert payload["work_id"] == "work-049-review-runtime"
    assert payload["blocked_reasons"] == report.blocked_reasons


def test_run_reuses_one_resolved_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A review pass should resolve the current execution context only once."""

    _seed_review_runtime(tmp_path)
    service = ReviewWorkflowService(tmp_path)
    resolve_calls = 0
    original_resolve_context = cast(Callable[[str | None], Any], service._resolve_context)

    def counting_resolve_context(work_id: str | None) -> Any:
        nonlocal resolve_calls
        resolve_calls += 1
        return original_resolve_context(work_id)

    def passing_validation(
        packet: WorkPacketRecord,
        **_kwargs: object,
    ) -> tuple[list[ReviewValidationExecution], list[str]]:
        return _passing_validation(service, packet)

    monkeypatch.setattr(service, "_resolve_context", counting_resolve_context)
    monkeypatch.setattr(service, "_run_validation_commands", passing_validation)

    report = service.run_current_review()

    assert report.status == "clean"
    assert resolve_calls == 1


def test_run_records_clean_pass_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clean terminal run should persist latest-pass, release-pass, and history artifacts."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review()

    assert isinstance(report, ReviewRunReport)
    assert report.status == "clean"
    assert report.in_scope_findings == []
    latest_path = tmp_path / ".pydex" / "review" / "latest-pass.json"
    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    history_path = tmp_path / ".pydex" / "review" / "pass-history.jsonl"
    assert latest_path.exists()
    assert release_path.exists()
    assert history_path.exists()
    latest_payload = json.loads(latest_path.read_text(encoding="utf-8"))
    release_payload = json.loads(release_path.read_text(encoding="utf-8"))
    assert latest_payload["status"] == "clean"
    assert latest_payload["work_id"] == "work-049-review-runtime"
    assert release_payload["status"] == "clean"
    assert release_payload["work_id"] == "work-049-review-runtime"
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in release_payload["notes"]
    )
    assert latest_payload["pass_number"] == 1
    runtime = RuntimeStateService(tmp_path)
    snapshot = runtime.derive_current_views()
    assert "work-049-review-runtime" in snapshot.work.done_work_ids
    assert snapshot.work.next_ready_work_id is None
    session_ledger = read_session_ledger(runtime.layout.ledger_path("session-ledger"))
    assert session_ledger[-1].event == "review_run"
    assert session_ledger[-1].status == "done"

    history = ReviewWorkflowService(tmp_path).review_history()
    assert isinstance(history, ReviewHistoryReport)
    assert len(history.entries) == 1
    assert history.entries[0].status == "clean"


def test_prepare_uses_release_signoff_scope_for_terminal_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Terminal review packets should widen into repo-level release sign-off scope."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).prepare_current_review(
        "work-095-extension-surface-proof"
    )

    assert report.status == "ready"
    assert report.scope_statement is not None
    assert report.scope_statement.startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in report.notes
    )
    assert "docs/release-hardening.md" in report.artifact_paths
    assert "docs/release-hardening.md" in report.target_artifact_paths


def test_run_persists_repo_level_release_signoff_for_terminal_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clean terminal packet run should persist the repo-level release sign-off artifact."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review(
        "work-095-extension-surface-proof"
    )

    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    current_bundle_path = tmp_path / ".pydex" / "review" / "current-review.json"
    release_payload = json.loads(release_path.read_text(encoding="utf-8"))
    current_bundle = json.loads(current_bundle_path.read_text(encoding="utf-8"))
    assert report.status == "clean"
    assert release_payload["work_id"] == "work-095-extension-surface-proof"
    assert release_payload["out_of_scope_findings"] == []
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in release_payload["notes"]
    )
    assert "docs/release-hardening.md" in current_bundle["artifact_paths"]
    assert "docs/release-hardening.md" in current_bundle["target_artifact_paths"]


def test_explicit_blocked_recheck_does_not_overwrite_release_signoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Packet-targeted blocked rechecks should not replace repo-level clean sign-off."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)
    service = ReviewWorkflowService(tmp_path)
    clean_report = service.run_current_review("work-095-extension-surface-proof")

    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    clean_release_payload = json.loads(release_path.read_text(encoding="utf-8"))
    assert clean_report.status == "clean"

    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)
    blocked_report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    latest_payload = json.loads(
        (tmp_path / ".pydex" / "review" / "latest-pass.json").read_text(encoding="utf-8")
    )
    assert blocked_report.status == "blocked"
    assert latest_payload["status"] == "blocked"
    assert json.loads(release_path.read_text(encoding="utf-8")) == clean_release_payload


def test_explicit_clean_recheck_does_not_refresh_release_signoff_for_nonterminal_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A historical recheck should not become repo-level signoff when a later packet exists."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_terminal_review_packet(tmp_path, work_id="work-095-extension-surface-proof")
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    assert report.status == "clean"
    assert not release_path.exists()


def test_run_returns_blocked_report_when_prepare_is_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run should surface a blocked report when prepare fails closed."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review()

    assert report.status == "blocked"
    assert report.summary == "Review is blocked."
    assert report.latest_pass_path == (
        (tmp_path / ".pydex" / "review" / "latest-pass.json").as_posix()
    )
    latest_path = tmp_path / ".pydex" / "review" / "latest-pass.json"
    history_path = tmp_path / ".pydex" / "review" / "pass-history.jsonl"
    assert latest_path.exists()
    assert history_path.exists()
    latest_payload = json.loads(latest_path.read_text(encoding="utf-8"))
    assert latest_payload["status"] == "blocked"
    history = ReviewWorkflowService(tmp_path).review_history()
    assert len(history.entries) == 1
    assert history.entries[0].status == "blocked"


def test_prepare_blocks_when_review_packet_is_already_blocked(tmp_path: Path) -> None:
    """Explicit blocked packets should fail closed during review prepare."""

    _seed_review_runtime(tmp_path, review_status="blocked")

    report = ReviewWorkflowService(tmp_path).prepare_current_review("work-049-review-runtime")

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "work-049-review-runtime is currently blocked and cannot enter review."
    ]


def test_run_blocks_when_review_packet_is_already_blocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit blocked packets should fail closed during review run."""

    _seed_review_runtime(tmp_path, review_status="blocked")
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "work-049-review-runtime is currently blocked and cannot enter review."
    ]


def test_prepare_blocks_when_dependencies_are_unresolved(tmp_path: Path) -> None:
    """Review should fail closed when the target packet still has unresolved dependencies."""

    _seed_review_runtime(
        tmp_path,
        review_dependencies=["work-048-develop-engine", "work-099-missing"],
    )

    report = ReviewWorkflowService(tmp_path).prepare_current_review("work-049-review-runtime")

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "work-049-review-runtime has unresolved dependencies and cannot enter review yet."
    ]


def test_prepare_excludes_forbidden_artifacts_from_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forbidden packet scope should be removed from resolved review artifacts."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/**", "tests/review/**", "docs/**"],
        review_forbidden_write_paths=["src/secret/**"],
    )
    _append_release_signoff_packets(tmp_path)
    (tmp_path / "src" / "secret").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "secret" / "hidden.py").write_text("SECRET = True\n", encoding="utf-8")
    (tmp_path / "src" / "pydex" / "review" / "visible.py").write_text(
        "VISIBLE = True\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).prepare_current_review("work-049-review-runtime")

    assert report.status == "ready"
    assert "src/pydex/review/visible.py" in report.artifact_paths
    assert "src/secret/hidden.py" not in report.artifact_paths


def test_run_emits_out_of_scope_observation_for_forbidden_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forbidden packet scope should surface as an explicit out-of-scope observation."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/**", "tests/review/**", "docs/**"],
        review_forbidden_write_paths=["src/secret/**"],
    )
    _append_release_signoff_packets(tmp_path)
    (tmp_path / "src" / "pydex" / "review" / "visible.py").write_text(
        '"""visible."""\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "clean"
    assert [entry.finding_id for entry in report.out_of_scope_findings] == ["REVIEW-SCOPE-001"]


def test_run_flags_plan_scope_creep_as_blocking_qa_finding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QA should block source surfaces that drift beyond the accepted packet intent."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=[
            "src/pydex/review/**",
            "src/pydex/orchestration/**",
            "tests/review/**",
            "docs/**",
        ],
        review_forbidden_write_paths=[],
    )
    _append_release_signoff_packets(tmp_path)
    (tmp_path / "src" / "pydex" / "orchestration").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "pydex" / "orchestration" / "server.py").write_text(
        '"""Orchestration runtime."""\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    finding = next(
        entry
        for entry in report.in_scope_findings
        if entry.finding_id == "REVIEW-SCOPE-CREEP-001"
    )
    assert finding.classification == "scope_creep"
    assert finding.artifact_paths == ["src/pydex/orchestration/server.py"]
    outcomes = {entry.role: entry for entry in report.reviewer_outcomes}
    assert outcomes["Plan Scope Guard"].verdict == "needs_fixes"


def test_run_flags_single_out_of_scope_source_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lone source artifact outside accepted packet intent should fail closed."""

    _seed_review_runtime(
        tmp_path,
        include_source=False,
        review_dependencies=[],
        review_allowed_write_paths=[
            "src/pydex/orchestration/**",
            "tests/review/**",
            "docs/**",
        ],
        review_forbidden_write_paths=[],
    )
    _append_release_signoff_packets(tmp_path)
    (tmp_path / "src" / "pydex" / "orchestration").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "pydex" / "orchestration" / "server.py").write_text(
        '"""Orchestration runtime."""\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    finding = next(
        entry
        for entry in report.in_scope_findings
        if entry.finding_id == "REVIEW-SCOPE-CREEP-001"
    )
    assert finding.classification == "scope_creep"
    assert finding.artifact_paths == ["src/pydex/orchestration/server.py"]


def test_run_blocks_qa_ready_ui_packet_without_journey_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A passing technical harness should not prove UI readiness by itself."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["ui"],
            target_users=["operator"],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="ui-proof",
                    requirement="Operator completes the UI workflow.",
                    validation_commands=["uv run pytest tests/review -q"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-UI-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_qa_ready_cli_packet_without_journeys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review should require journeys for QA-ready packets on every surface."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["cli"],
            target_users=["operator"],
            journeys=[],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="cli-proof",
                    requirement="Operator completes the CLI workflow.",
                    validation_commands=["uv run pytest tests/review -q"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-JOURNEY-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_title_only_readiness_claim_without_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review should detect readiness claims in packet titles, not only goals."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkPacketUpdateRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet_update",
            work_id="work-049-review-runtime",
            status="queued",
            plan_revision="plan-r1",
            title="User QA ready review",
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
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_ready_for_qa_title_without_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review readiness detection should catch ready-for-QA phrasing."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkPacketUpdateRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet_update",
            work_id="work-049-review-runtime",
            status="queued",
            plan_revision="plan-r1",
            title="Review package ready for User QA",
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
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_title_only_readiness_claim_on_prototype_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prototype contracts must not silence QA-ready title claims."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="prototype",
            product_surfaces=["cli"],
            target_users=["operator"],
        ),
    )
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkPacketUpdateRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet_update",
            work_id="work-049-review-runtime",
            status="queued",
            plan_revision="plan-r1",
            title="User QA ready review",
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
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-PROTOTYPE-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_ui_journey_with_unsatisfied_evidence_refs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A journey must reference evidence that is actually satisfied."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["ui"],
            target_users=["operator"],
            journeys=[
                UserJourneySpec(
                    journey_id="ui-primary",
                    actor="operator",
                    goal="Complete the UI workflow.",
                    steps=["Open the UI.", "Complete the happy path."],
                    expected_outcome="The UI workflow succeeds.",
                    evidence_refs=["browser-proof"],
                )
            ],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="browser-proof",
                    requirement="Operator completes the UI workflow in a browser.",
                    artifact_paths=["docs/browser-proof.md"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-JOURNEY-STALE-ui-primary" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_rejects_near_miss_command_mapped_readiness_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review command evidence matching should not accept prefix-sharing commands."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["cli"],
            target_users=["operator"],
            journeys=[
                UserJourneySpec(
                    journey_id="cli-tests",
                    actor="operator",
                    goal="Run the mapped tests.",
                    steps=["Run mapped tests."],
                    expected_outcome="The mapped tests pass.",
                    evidence_refs=["mapped-tests"],
                )
            ],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="mapped-tests",
                    requirement="Mapped command evidence exists.",
                    validation_commands=["uv run pytest tests/ui"],
                )
            ],
        ),
    )

    def near_miss_validation(
        _service: ReviewWorkflowService,
        _packet: WorkPacketRecord,
        **_kwargs: object,
    ) -> tuple[list[ReviewValidationExecution], list[str]]:
        return [
            ReviewValidationExecution(
                name="tests",
                display="uv run pytest tests/ui-extra",
                argv=["uv", "run", "pytest", "tests/ui-extra"],
                returncode=0,
                stdout="ok",
                stderr="",
                evidence_id="ev-tests",
                evidence_status="passed",
            )
        ], []

    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", near_miss_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-MISSING-mapped-tests" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_unproven_error_recovery_readiness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Data or upload readiness needs explicit recovery proof, not only happy-path tests."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["data"],
            target_users=["operator"],
            failure_modes=["Bad CSV uploads must show recovery guidance."],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="happy-path",
                    requirement="CSV upload happy path passes.",
                    validation_commands=["uv run pytest tests/review -q"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-RECOVERY-001" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_missing_artifact_only_readiness_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review should not treat an absent artifact-only requirement as satisfied."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["cli"],
            target_users=["operator"],
            journeys=[
                UserJourneySpec(
                    journey_id="cli-docs",
                    actor="operator",
                    goal="Confirm operator documentation exists.",
                    steps=["Open the operator proof."],
                    expected_outcome="The proof artifact is present.",
                )
            ],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="operator-proof",
                    requirement="Operator proof artifact exists.",
                    artifact_paths=["docs/operator-proof.md"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-MISSING-operator-proof" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_blocks_stale_artifact_only_readiness_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing proof files should not satisfy readiness unless they are current."""

    proof = tmp_path / "docs" / "operator-proof.md"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_text("old proof\n", encoding="utf-8")
    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
        readiness_contract=ReadinessContract(
            production_tier="qa_ready",
            product_surfaces=["cli"],
            target_users=["operator"],
            journeys=[
                UserJourneySpec(
                    journey_id="cli-docs",
                    actor="operator",
                    goal="Confirm operator documentation exists.",
                    steps=["Open the operator proof."],
                    expected_outcome="The proof artifact is present.",
                    evidence_refs=["operator-proof"],
                )
            ],
            evidence_requirements=[
                AcceptanceEvidenceSpec(
                    evidence_id="operator-proof",
                    requirement="Operator proof artifact exists.",
                    artifact_paths=["docs/operator-proof.md"],
                )
            ],
        ),
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert "REVIEW-READINESS-MISSING-operator-proof" in {
        finding.finding_id for finding in report.in_scope_findings
    }


def test_run_checks_readiness_contracts_across_release_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Release review must not ignore readiness contracts on completed dependency packets."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )
    runtime = RuntimeStateService(tmp_path)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    progress = read_progress_ledger(progress_path)
    progress.append(
        WorkPacketUpdateRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet_update",
            work_id="work-048-develop-engine",
            status="done",
            plan_revision="plan-r1",
            readiness_contract=ReadinessContract(
                production_tier="qa_ready",
                product_surfaces=["data"],
                target_users=["operator"],
                journeys=[
                    UserJourneySpec(
                        journey_id="data-upload",
                        actor="operator",
                        goal="Recover from a bad upload.",
                        steps=["Upload malformed data.", "Read recovery guidance."],
                        expected_outcome="The operator can correct the input.",
                        evidence_refs=["data-recovery"],
                    )
                ],
                failure_modes=["Bad uploads require recovery guidance."],
                evidence_requirements=[
                    AcceptanceEvidenceSpec(
                        evidence_id="data-recovery",
                        requirement="Bad upload recovery is proven.",
                        artifact_paths=["docs/data-recovery-proof.md"],
                    )
                ],
            ),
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
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    finding_ids = {finding.finding_id for finding in report.in_scope_findings}
    assert report.status == "needs_fixes"
    assert (
        "REVIEW-READINESS-MISSING-data-recovery-WORK-048-DEVELOP-ENGINE"
        in finding_ids
    )


def test_review_reuse_fingerprints_completed_dependency_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review reuse should stale when completed dependency artifacts change."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )

    def uv_command(_project_root: Path) -> tuple[str, ...]:
        del _project_root
        return ("uv",)

    monkeypatch.setattr(
        review_service_module,
        "_resolve_uv_command_prefix",
        uv_command,
    )
    service = ReviewWorkflowService(tmp_path)
    context = service._resolve_context("work-049-review-runtime")
    assert context.packet is not None
    dependency_packet = context.scope_packets[0]
    packet = context.packet.model_copy(
        update={"validation_commands": ["uv run pytest tests/review -q"]}
    )
    allowed_paths, forbidden_paths = review_service_module._validation_scope_paths(
        [dependency_packet, packet]
    )
    ValidationEvidenceService(tmp_path).record_execution(
        ValidationCommandSpec(
            work_id=packet.work_id,
            plan_revision=packet.plan_revision,
            tier="full",
            command_name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            cwd=tmp_path,
            allowed_write_paths=allowed_paths,
            forbidden_write_paths=forbidden_paths,
            artifact_paths=[],
        ),
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )
    (tmp_path / "src" / "pydex" / "review" / "service.py").write_text(
        '"""changed dependency artifact"""\n',
        encoding="utf-8",
    )
    subprocess_calls = 0

    def fake_run(*_args: object, **_kwargs: object) -> object:
        nonlocal subprocess_calls
        subprocess_calls += 1
        return type(
            "Completed",
            (),
            {"returncode": 0, "stdout": "ok", "stderr": ""},
        )()

    monkeypatch.setattr(review_service_module.subprocess, "run", fake_run)

    results, blocked_reasons = service._run_validation_commands(
        packet,
        scope_packets=[dependency_packet, packet],
    )

    assert blocked_reasons == []
    assert subprocess_calls == 1
    assert results[0].evidence_status == "passed"


def test_review_validation_reuses_matching_dependency_scope_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review reuse should match the same combined scope used for recording."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )

    def uv_command(_project_root: Path) -> tuple[str, ...]:
        del _project_root
        return ("uv",)

    monkeypatch.setattr(
        review_service_module,
        "_resolve_uv_command_prefix",
        uv_command,
    )
    service = ReviewWorkflowService(tmp_path)
    context = service._resolve_context("work-049-review-runtime")
    assert context.packet is not None
    packet = context.packet.model_copy(
        update={"validation_commands": ["uv run pytest tests/review -q"]}
    )
    allowed_paths, forbidden_paths = review_service_module._validation_scope_paths(
        [*context.scope_packets[:-1], packet]
    )
    original = ValidationEvidenceService(tmp_path).record_execution(
        ValidationCommandSpec(
            work_id=packet.work_id,
            plan_revision=packet.plan_revision,
            tier="full",
            command_name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            cwd=tmp_path,
            allowed_write_paths=allowed_paths,
            forbidden_write_paths=forbidden_paths,
            artifact_paths=[],
        ),
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )

    def fail_if_run(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("fresh review evidence should have been reused")

    monkeypatch.setattr(review_service_module.subprocess, "run", fail_if_run)
    service.explain_reuse = True
    scoped_packets = [*context.scope_packets[:-1], packet]
    posture = review_service_module._evidence_posture(tmp_path, scoped_packets)
    results, blocked_reasons = service._run_validation_commands(
        packet,
        scope_packets=scoped_packets,
    )

    assert posture.evidence_ready is True
    assert posture.reusable_evidence == 1
    assert blocked_reasons == []
    assert results[0].evidence_status == "reused"
    assert results[0].reused_from_evidence_id == original.evidence_id
    assert service.reuse_explanations == [
        (
            "Reuse available for uv run pytest tests/review -q: "
            "Prior successful validation evidence matches the current fingerprint."
        )
    ]


def test_review_validation_startup_error_records_blocked_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review startup failures should still leave blocked evidence for diagnostics."""

    _seed_review_runtime(tmp_path)

    def uv_command(_project_root: Path) -> tuple[str, ...]:
        del _project_root
        return ("uv",)

    monkeypatch.setattr(
        review_service_module,
        "_resolve_uv_command_prefix",
        uv_command,
    )

    def fake_run(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("missing executable")

    monkeypatch.setattr(review_service_module.subprocess, "run", fake_run)
    service = ReviewWorkflowService(tmp_path)
    packet = service._resolve_context("work-049-review-runtime").packet
    assert packet is not None
    packet = packet.model_copy(update={"validation_commands": ["missing-tool --check"]})

    results, blocked_reasons = service._run_validation_commands(packet)
    ledger = read_validation_ledger(
        RuntimeStateService(tmp_path).layout.ledger_path("validation-ledger")
    )

    assert len(results) == 1
    assert results[0].evidence_status == "blocked"
    assert "Could not start review validation command" in blocked_reasons[0]
    assert ledger[-1].status == "blocked"


def test_review_validation_blocks_incomplete_current_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review should fail closed when a successful command omits required artifacts."""

    _seed_review_runtime(tmp_path)

    def uv_command(_project_root: Path) -> tuple[str, ...]:
        del _project_root
        return ("uv",)

    monkeypatch.setattr(
        review_service_module,
        "_resolve_uv_command_prefix",
        uv_command,
    )

    def fake_run(*_args: object, **_kwargs: object) -> object:
        return type(
            "Completed",
            (),
            {"returncode": 0, "stdout": "quality gate passed", "stderr": ""},
        )()

    monkeypatch.setattr(review_service_module.subprocess, "run", fake_run)
    service = ReviewWorkflowService(tmp_path)
    packet = service._resolve_context("work-049-review-runtime").packet
    assert packet is not None
    packet = packet.model_copy(
        update={
            "validation_commands": [
                (
                    "uv run pyplexity check --format text --json-out "
                    ".pydex/artifacts/pyplexity.json"
                )
            ]
        }
    )

    results, blocked_reasons = service._run_validation_commands(packet)

    assert results[0].returncode == 0
    assert results[0].evidence_status == "blocked"
    assert blocked_reasons == [
        (
            "Validation evidence for `uv run pyplexity check --format text --json-out "
            ".pydex/artifacts/pyplexity.json` could not be fingerprinted completely; "
            "rerun after all required inputs and artifacts are available."
        )
    ]


def test_run_surfaces_semantic_python_findings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review should inspect bounded Python source content, not just artifact presence."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/pydex/review/**", "tests/review/**", "docs/**"],
    )
    (tmp_path / "src" / "pydex" / "review" / "service.py").write_text(
        (
            "def public_api() -> None:\n"
            "    print('debug')\n"
            "    try:\n"
            "        raise RuntimeError('boom')\n"
            "    except:\n"
            "        pass\n"
            "    # TODO: finish me\n"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert {
        "REVIEW-CODE-001",
        "REVIEW-CODE-002",
        "REVIEW-CODE-003",
        "REVIEW-CODE-004",
        "REVIEW-CODE-005",
    } <= {entry.finding_id for entry in report.in_scope_findings}


def test_run_ignores_todo_marker_literals_inside_runtime_logic(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TODO-style literals inside executable code should not count as unresolved markers."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/pydex/review/**", "tests/review/**", "docs/**"],
        review_forbidden_write_paths=[],
    )
    (tmp_path / "src" / "pydex" / "review" / "service.py").write_text(
        '"""review runtime"""\n\n'
        "TOKENS = ('TODO', 'FIXME', 'HACK')\n\n"
        "def review_tokens() -> tuple[str, str, str]:\n"
        '    """Return the semantic marker tuple."""\n\n'
        "    return TOKENS\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert "REVIEW-CODE-005" not in {entry.finding_id for entry in report.in_scope_findings}


def test_prepare_blocks_when_scope_includes_external_absolute_paths(tmp_path: Path) -> None:
    """Absolute artifact scope outside the repo should fail closed."""

    external_path = tmp_path.parent / "external-review-target.py"
    external_path.write_text("EXTERNAL = True\n", encoding="utf-8")
    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=[str(external_path)],
    )

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "work-049-review-runtime includes an out-of-repo allowed scope pattern: "
        f"{external_path.as_posix()}"
    ]


def test_prepare_blocks_when_scope_uses_relative_parent_traversal(tmp_path: Path) -> None:
    """Relative review-scope traversal outside the repo should fail closed."""

    external_path = tmp_path.parent / "external-review-target-relative.py"
    external_path.write_text("EXTERNAL = True\n", encoding="utf-8")
    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["../external-review-target-relative.py"],
    )

    report = ReviewWorkflowService(tmp_path).prepare_current_review()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "work-049-review-runtime includes an out-of-repo allowed scope pattern: "
        "../external-review-target-relative.py"
    ]


def test_run_flags_empty_artifact_scope_as_in_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A review scope that resolves to no files should never report clean."""

    _seed_review_runtime(
        tmp_path,
        review_dependencies=[],
        review_allowed_write_paths=["src/does-not-exist/**"],
        review_forbidden_write_paths=[],
    )
    _append_release_signoff_packets(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == ["REVIEW-ARTIFACT-001"]


def test_run_flags_missing_tests_and_docs_for_flat_layout_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flat-layout Python packages should still count as source-bearing review scope."""

    _seed_review_runtime(
        tmp_path,
        include_source=False,
        include_tests=False,
        include_docs=False,
        review_dependencies=[],
        review_allowed_write_paths=["custom_pkg/**"],
        review_forbidden_write_paths=[],
    )
    (tmp_path / "custom_pkg").mkdir(parents=True, exist_ok=True)
    (tmp_path / "custom_pkg" / "runtime.py").write_text(
        '"""flat layout runtime"""\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == [
        "REVIEW-TEST-001",
        "REVIEW-DOC-001",
    ]


def test_run_flags_missing_tests_as_in_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source-only review scope should produce an in-scope missing-tests finding."""

    _seed_review_runtime(
        tmp_path,
        include_tests=False,
        review_allowed_write_paths=["src/pydex/review/**", "docs/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review()

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == ["REVIEW-TEST-001"]
    outcomes = {entry.role: entry for entry in report.reviewer_outcomes}
    assert outcomes["Testing Expert"].verdict == "needs_fixes"
    assert outcomes["Software Engineer"].verdict == "needs_fixes"
    assert outcomes["Solution Architect"].verdict == "clean"


def test_run_keeps_dependency_docs_and_tests_from_satisfying_target_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bounded dependency scope should count toward review source, test, and doc coverage."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/pydex/review/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "clean"
    assert report.in_scope_findings == []
    assert "REVIEW-SCOPE-CREEP-001" not in {
        entry.finding_id for entry in report.in_scope_findings
    }


def test_run_flags_missing_tests_and_docs_when_source_exists_only_in_done_dependency_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dependency-only source must still trigger full-scope review findings."""

    _seed_review_runtime(
        tmp_path,
        include_tests=False,
        include_docs=False,
        review_allowed_write_paths=["docs/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == [
        "REVIEW-TEST-001",
        "REVIEW-DOC-001",
    ]


def test_reviewer_outcomes_are_role_specific(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reviewer outcomes should only surface the findings attributed to each role."""

    _seed_review_runtime(
        tmp_path,
        include_tests=False,
        review_allowed_write_paths=["src/pydex/review/**", "docs/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review("work-049-review-runtime")
    outcomes = {entry.role: entry for entry in report.reviewer_outcomes}

    assert outcomes["Testing Expert"].findings == ["REVIEW-TEST-001"]
    assert outcomes["Software Engineer"].findings == ["REVIEW-TEST-001"]
    assert outcomes["Solution Architect"].findings == []
    assert outcomes["Solution Architect"].verdict == "clean"


def test_run_flags_missing_docs_as_in_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A source-bearing review scope without docs should require docs before clean closeout."""

    _seed_review_runtime(
        tmp_path,
        include_docs=False,
        review_allowed_write_paths=["src/pydex/review/**", "tests/review/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    report = ReviewWorkflowService(tmp_path).run_current_review()

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == ["REVIEW-DOC-001"]


def test_run_flags_missing_harness_markers_as_in_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing review harness markers should remain an in-scope finding."""

    _seed_review_runtime(tmp_path)

    def tests_only_validation(
        _service: ReviewWorkflowService,
        _packet: WorkPacketRecord,
        **_kwargs: object,
    ) -> tuple[list[ReviewValidationExecution], list[str]]:
        return [
            ReviewValidationExecution(
                name="tests",
                display="uv run pytest tests/review -q",
                argv=["uv", "run", "pytest", "tests/review", "-q"],
                returncode=0,
                stdout="ok",
                stderr="",
            )
        ], []

    monkeypatch.setattr(
        ReviewWorkflowService,
        "_run_validation_commands",
        tests_only_validation,
    )

    report = ReviewWorkflowService(tmp_path).run_current_review()

    assert report.status == "needs_fixes"
    assert [finding.finding_id for finding in report.in_scope_findings] == ["REVIEW-HARNESS-001"]


def test_next_pass_number_increments_across_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit clean rechecks should increment the durable pass number."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    service = ReviewWorkflowService(tmp_path)
    first = service.run_current_review()
    second = service.run_current_review("work-049-review-runtime")

    assert first.pass_number == 1
    assert second.pass_number == 2


def test_inspect_blocks_when_multiple_active_work_packets_exist(tmp_path: Path) -> None:
    """Inspection should fail closed when active-lane state is ambiguous."""

    _seed_review_runtime(tmp_path)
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

    report = ReviewWorkflowService(tmp_path).inspect_current_review()

    assert report.status == "blocked"
    assert any("Multiple active work packets" in reason for reason in report.blocked_reasons)
