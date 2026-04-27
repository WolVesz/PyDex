"""Workflow-level tests for the PyDex review runtime."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.review import ReviewWorkflowService
from pydex.review.models import ReviewHistoryReport, ReviewInspectReport, ReviewRunReport
from pydex.review.service import ReviewValidationExecution
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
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
                        qa_scope_input="Ship the native review runtime.",
                        accepted_defaults=["Use uv."],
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
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def _passing_validation(
    _service: ReviewWorkflowService,
    _packet: WorkPacketRecord,
) -> tuple[list[ReviewValidationExecution], list[str]]:
    return [
        ReviewValidationExecution(
            name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            returncode=0,
            stdout="ok",
            stderr="",
        ),
        ReviewValidationExecution(
            name="typecheck",
            display="uv run pyright src/pydex/review",
            argv=["uv", "run", "pyright", "src/pydex/review"],
            returncode=0,
            stdout="0 errors",
            stderr="",
        ),
        ReviewValidationExecution(
            name="lint",
            display="uv run ruff check src/pydex/review tests/review",
            argv=["uv", "run", "ruff", "check", "src/pydex/review", "tests/review"],
            returncode=0,
            stdout="",
            stderr="",
        ),
        ReviewValidationExecution(
            name="dependency_audit",
            display="uv run pip-audit",
            argv=["uv", "run", "pip-audit"],
            returncode=0,
            stdout="No known vulnerabilities",
            stderr="",
        ),
    ], []


def _failing_validation(
    _service: ReviewWorkflowService,
    _packet: WorkPacketRecord,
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
