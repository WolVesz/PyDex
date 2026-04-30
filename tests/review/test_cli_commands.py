"""CLI tests for the PyDex review command surface."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.review.service import ReviewValidationExecution, ReviewWorkflowService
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
    include_tests: bool = True,
    include_docs: bool = True,
    review_handoff: str = "pydex review",
    review_status: str = "queued",
    review_dependencies: list[str] | None = None,
    review_allowed_write_paths: list[str] | None = None,
    review_forbidden_write_paths: list[str] | None = None,
) -> None:
    (project_root / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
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
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def _append_release_signoff_packets(project_root: Path) -> None:
    """Append later review packets so the terminal packet exercises repo-level sign-off."""

    runtime = RuntimeStateService(project_root)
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
                        status="done",
                        title="Implement the PyDex review runtime",
                        objective="Encode the recursive review loop.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=["work-048-develop-engine"],
                        handoff_target="pydex review",
                        allowed_write_paths=["docs/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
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
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def _append_terminal_review_packet(project_root: Path, *, work_id: str) -> None:
    """Append a later terminal review packet so a bounded packet is no longer terminal."""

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


def test_review_inspect_json_surfaces_current_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The root CLI should surface the next ready review packet in JSON mode."""

    _seed_review_runtime(tmp_path)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["review", "inspect", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["target_work_id"] == "work-049-review-runtime"


def test_review_prepare_json_blocks_on_failed_harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should exit nonzero when the pre-review harness fails."""

    _seed_review_runtime(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)

    result = CliRunner().invoke(app, ["review", "prepare", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    bundle_path = tmp_path / ".pydex" / "review" / "current-review.json"
    assert bundle_path.exists()


def test_review_run_json_returns_clean_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clean terminal review run should return zero and persist release signoff."""

    _seed_review_runtime(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(app, ["review", "run", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "clean"
    assert payload["pass_number"] == 1
    latest_path = tmp_path / ".pydex" / "review" / "latest-pass.json"
    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    assert latest_path.exists()
    assert release_path.exists()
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
    current_work = json.loads(
        (tmp_path / ".pydex" / "current" / "current-work.json").read_text(encoding="utf-8")
    )
    assert "work-049-review-runtime" in current_work["done_work_ids"]
    assert current_work["next_ready_work_id"] is None


def test_review_prepare_json_uses_release_signoff_scope_for_terminal_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should widen to repo-level release sign-off for the terminal review packet."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "prepare", "--work-id", "work-095-extension-surface-proof", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert "docs/release-hardening.md" in payload["artifact_paths"]
    assert "docs/release-hardening.md" in payload["target_artifact_paths"]


def test_review_run_json_persists_repo_level_release_signoff_for_terminal_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clean terminal review run should persist the repo-level release sign-off artifact."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-095-extension-surface-proof", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    release_payload = json.loads(
        (tmp_path / ".pydex" / "review" / "latest-release-pass.json").read_text(
            encoding="utf-8"
        )
    )
    assert payload["status"] == "clean"
    assert payload["out_of_scope_findings"] == []
    assert release_payload["work_id"] == "work-095-extension-surface-proof"
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in release_payload["notes"]
    )


def test_review_blocked_recheck_keeps_release_signoff_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A targeted blocked recheck should not overwrite the repo-level clean sign-off."""

    _seed_review_runtime(tmp_path, review_status="done")
    _append_release_signoff_packets(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)
    runner = CliRunner()

    clean_result = runner.invoke(
        app,
        ["review", "run", "--work-id", "work-095-extension-surface-proof", "--json"],
    )
    assert clean_result.exit_code == 0
    release_path = tmp_path / ".pydex" / "review" / "latest-release-pass.json"
    clean_release_payload = json.loads(release_path.read_text(encoding="utf-8"))

    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _failing_validation)
    blocked_result = runner.invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert blocked_result.exit_code == 1
    blocked_payload = json.loads(blocked_result.stdout)
    assert blocked_payload["status"] == "blocked"
    assert json.loads(release_path.read_text(encoding="utf-8")) == clean_release_payload


def test_review_run_json_allows_explicit_recheck_of_completed_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit packet id should allow rechecking a completed review packet."""

    _seed_review_runtime(tmp_path, review_status="done")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "clean"
    assert payload["work_id"] == "work-049-review-runtime"


def test_review_run_json_allows_explicit_recheck_of_completed_nonreview_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completed packets should allow historical rechecks even after handoff has advanced."""

    _seed_review_runtime(tmp_path, review_handoff="$develop", review_status="done")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "clean"
    assert payload["work_id"] == "work-049-review-runtime"
    assert (
        "Explicit completed-packet recheck bypassed the current handoff target."
        in payload["notes"]
    )


def test_review_run_json_blocks_nonreview_packet_even_with_work_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit packet selection should still honor the review handoff contract."""

    _seed_review_runtime(tmp_path, review_handoff="$develop")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime does not hand off through the native review workflow."
    ]


def test_review_run_json_exits_nonzero_for_in_scope_findings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-clean review pass should return a nonzero exit code."""

    _seed_review_runtime(
        tmp_path,
        include_tests=False,
        review_allowed_write_paths=["src/pydex/review/**", "docs/**"],
        review_forbidden_write_paths=[],
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(app, ["review", "run", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "needs_fixes"
    assert payload["in_scope_findings"][0]["finding_id"] == "REVIEW-TEST-001"


def test_review_history_json_returns_persisted_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """History should surface persisted review passes through the root CLI."""

    _seed_review_runtime(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)
    runner = CliRunner()

    run_result = runner.invoke(app, ["review", "run", "--json"])
    assert run_result.exit_code == 0

    history_result = runner.invoke(app, ["review", "history", "--json"])

    assert history_result.exit_code == 0
    payload = json.loads(history_result.stdout)
    assert len(payload["entries"]) == 1
    assert payload["entries"][0]["status"] == "clean"


def test_review_prepare_json_blocks_when_dependencies_are_unresolved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should exit nonzero when packet dependencies are unresolved."""

    _seed_review_runtime(
        tmp_path,
        review_dependencies=["work-048-develop-engine", "work-099-missing"],
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        app,
        ["review", "prepare", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime has unresolved dependencies and cannot enter review yet."
    ]


def test_review_prepare_json_blocks_explicitly_blocked_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should fail closed for an explicitly targeted blocked packet."""

    _seed_review_runtime(tmp_path, review_status="blocked")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(
        app,
        ["review", "prepare", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime is currently blocked and cannot enter review."
    ]


def test_review_run_json_blocks_explicitly_blocked_packet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run should fail closed for an explicitly targeted blocked packet."""

    _seed_review_runtime(tmp_path, review_status="blocked")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime is currently blocked and cannot enter review."
    ]
    latest_payload = json.loads(
        (tmp_path / ".pydex" / "review" / "latest-pass.json").read_text(encoding="utf-8")
    )
    assert payload["latest_pass_path"] == (
        (tmp_path / ".pydex" / "review" / "latest-pass.json").as_posix()
    )
    assert latest_payload["status"] == "blocked"


def test_review_prepare_json_filters_forbidden_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should not emit artifacts that match forbidden packet scope."""

    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["src/**", "tests/review/**", "docs/**"],
        review_forbidden_write_paths=["src/secret/**"],
    )
    _append_terminal_review_packet(tmp_path, work_id="work-095-extension-surface-proof")
    (tmp_path / "src" / "secret").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "secret" / "hidden.py").write_text("SECRET = True\n", encoding="utf-8")
    (tmp_path / "src" / "visible.py").write_text("VISIBLE = True\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "prepare", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert "src/visible.py" in payload["artifact_paths"]
    assert "src/secret/hidden.py" not in payload["artifact_paths"]


def test_review_prepare_json_blocks_external_absolute_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should fail closed when packet scope points outside the repo."""

    external_path = tmp_path.parent / "external-review-target-cli.py"
    external_path.write_text("EXTERNAL = True\n", encoding="utf-8")
    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=[str(external_path)],
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["review", "prepare", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime includes an out-of-repo allowed scope pattern: "
        f"{external_path.as_posix()}"
    ]


def test_review_prepare_json_blocks_relative_parent_traversal_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepare should fail closed when a relative scope escapes the repo root."""

    external_path = tmp_path.parent / "external-review-target-relative-cli.py"
    external_path.write_text("EXTERNAL = True\n", encoding="utf-8")
    _seed_review_runtime(
        tmp_path,
        review_allowed_write_paths=["../external-review-target-relative-cli.py"],
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["review", "prepare", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "work-049-review-runtime includes an out-of-repo allowed scope pattern: "
        "../external-review-target-relative-cli.py"
    ]


def test_review_run_json_exits_nonzero_for_zero_artifact_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run should never return clean when the derived review scope resolves to no files."""

    _seed_review_runtime(
        tmp_path,
        review_dependencies=[],
        review_allowed_write_paths=["src/does-not-exist/**"],
        review_forbidden_write_paths=[],
    )
    _append_terminal_review_packet(tmp_path, work_id="work-095-extension-surface-proof")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "needs_fixes"
    assert payload["in_scope_findings"][0]["finding_id"] == "REVIEW-ARTIFACT-001"


def test_review_run_json_flags_flat_layout_source_without_tests_or_docs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flat-layout Python packages should still trigger source-scope review findings."""

    _seed_review_runtime(
        tmp_path,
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
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ReviewWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        ["review", "run", "--work-id", "work-049-review-runtime", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "needs_fixes"
    assert [entry["finding_id"] for entry in payload["in_scope_findings"]] == [
        "REVIEW-TEST-001",
        "REVIEW-DOC-001",
    ]


def test_review_inspect_plain_text_blocks_with_nonzero_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Plain-text inspect should still fail closed when no review packet is available."""

    _seed_review_runtime(tmp_path, review_handoff="$develop")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["review", "inspect"])

    assert result.exit_code == 1
    assert "status=blocked" in result.stdout
