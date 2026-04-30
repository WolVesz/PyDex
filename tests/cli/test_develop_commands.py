"""CLI tests for the PyDex develop command surface."""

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
    ProgressRecord,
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
from pydex.workflows.develop import service as develop_service_module
from pydex.workflows.develop.service import DevelopWorkflowService, ValidationExecution


def _no_changed_paths(_service: DevelopWorkflowService) -> tuple[list[str], list[str]]:
    """Return an empty changed-path set for CLI develop tests."""

    return [], []


def _passing_validation(
    _service: DevelopWorkflowService,
    _packet: WorkPacketRecord,
) -> tuple[list[ValidationExecution], list[str]]:
    """Return one passing validation result for CLI tests."""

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
    """Return one failing validation result for CLI tests."""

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


@pytest.fixture()
def develop_cli_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for develop CLI tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


def _seed_develop_cli_runtime(project_root: Path) -> None:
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
                        desired_final_output="A native develop workflow.",
                        purpose="Operators need packet-safe execution.",
                        user_goal="Ship the develop loop.",
                        solution_philosophy=["Optimize for accurate code first."],
                        imperatives=["Keep the implementation Python-first."],
                        anti_goals=["Do not widen scope."],
                        success_criteria=["The harness passes."],
                        quality_bar="High",
                        target_users=["PyDex operators"],
                        primary_workflows=[
                            "An operator executes a packet and records durable progress."
                        ],
                        failure_modes=["Ambiguous packet authority blocks execution."],
                        validation_expectations=["Focused develop tests and baseline checks pass."],
                        architecture_assumptions=[
                            "Keep develop state in append-only PyDex ledgers."
                        ],
                        autonomy_boundaries=[
                            "Ask before widening packet scope or product surfaces."
                        ],
                        acceptable_tradeoffs=["Prefer explicit code."],
                        unacceptable_tradeoffs=["Do not sacrifice correctness."],
                        scope_constraints=["Keep the repo project-scoped."],
                        explicit_out_of_scope=["Non-Python runtime dependencies."],
                        qa_scope_input="Ship the develop workflow.",
                        accepted_defaults=["Use uv."],
                        open_questions=[],
                        material_open_questions=[],
                        readiness_posture="ready",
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
                        validation_commands=["uv run pytest tests/workflows/develop -q"],
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-049-review-runtime",
                        status="queued",
                        title="Implement the review runtime",
                        objective="Encode the recursive review runtime.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=["work-048-develop-engine"],
                        handoff_target="pydex develop",
                        allowed_write_paths=["src/pydex/review/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=["uv run pytest tests/review -q"],
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def test_develop_inspect_reports_current_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop inspect should surface the next ready packet."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(app, ["develop", "inspect", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["target_work_id"] == "work-048-develop-engine"


def test_develop_inspect_exits_nonzero_for_blocked_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop inspect should exit nonzero when the targeted packet is blocked."""

    _seed_develop_cli_runtime(develop_cli_repo)
    runtime = RuntimeStateService(develop_cli_repo)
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
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        ["develop", "inspect", "--work-id", "work-048-develop-engine", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["packet_status"] == "blocked"


def test_develop_inspect_rejects_explicit_done_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop inspect should fail closed when explicitly targeting a completed packet."""

    _seed_develop_cli_runtime(develop_cli_repo)
    runtime = RuntimeStateService(develop_cli_repo)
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
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        ["develop", "inspect", "--work-id", "work-048-develop-engine", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["packet_status"] == "done"
    assert payload["blocked_reasons"] == ["work-048-develop-engine is already complete."]


def test_develop_inspect_exits_nonzero_when_git_cannot_start(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop inspect should fail closed with structured JSON when git cannot start."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)

    def fake_run(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("git is missing")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    result = CliRunner().invoke(app, ["develop", "inspect", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
    ]


def test_develop_start_real_cli_path_marks_packet_active(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop start should append the in-progress state through the real CLI path."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(app, ["develop", "start", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "in_progress"
    assert payload["work_id"] == "work-048-develop-engine"


def test_develop_validate_reports_failed_commands_nonzero(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop validate should exit nonzero when the packet harness fails."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _failing_validation)

    result = CliRunner().invoke(app, ["develop", "validate", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["validation_state"] == "failed"


def test_develop_validate_rejects_explicit_done_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop validate should fail closed when explicitly targeting a completed packet."""

    _seed_develop_cli_runtime(develop_cli_repo)
    runtime = RuntimeStateService(develop_cli_repo)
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
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        ["develop", "validate", "--work-id", "work-048-develop-engine", "--json"],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["packet_status"] == "done"
    assert payload["summary"] == "work-048-develop-engine is already complete."


def test_develop_complete_real_cli_path_records_done(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop complete should persist a done row and advance the queue."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "complete",
            "--summary",
            "Completed the develop engine packet.",
            "--done-evidence",
            "Added the native develop workflow.",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "done"
    assert payload["next_ready_work_id"] == "work-049-review-runtime"


def test_develop_block_real_cli_path_records_blocked_state(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop block should append an explicit blocked transition through the CLI."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "block",
            "--summary",
            "Blocked on a missing answer.",
            "--reason",
            "Need a user decision.",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == ["Need a user decision."]


def test_develop_block_blocks_fast_mode_policy(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop block should not mutate state when Codex Fast mode is configured."""

    _seed_develop_cli_runtime(develop_cli_repo)
    codex_config = develop_cli_repo / "codex-config.toml"
    codex_config.write_text('service_tier = "fast"\n', encoding="utf-8")
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))
    monkeypatch.chdir(develop_cli_repo)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "block",
            "--summary",
            "Blocked on a missing answer.",
            "--json",
        ],
    )

    assert result.exit_code == 2
    assert "Codex policy blocks this workflow" in result.stderr
    assert "service_tier selects fast" in result.stderr


def test_develop_block_rejects_completed_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop block should fail closed for a completed packet."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    CliRunner().invoke(
        app,
        [
            "develop",
            "complete",
            "--summary",
            "Completed the develop engine packet.",
            "--json",
        ],
    )
    result = CliRunner().invoke(
        app,
        [
            "develop",
            "block",
            "--summary",
            "Blocked after completion.",
            "--work-id",
            "work-048-develop-engine",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["summary"] == "work-048-develop-engine is already complete."


def test_develop_decision_real_cli_path_records_decision(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should append a durable decision record."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Keep the develop engine serial by default.",
            "--rationale",
            "Packet execution semantics should stabilize in one lane first.",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "recorded"
    assert payload["kind"] == "architecture"


def test_develop_decision_blocks_fast_mode_policy(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should not record state when Codex Fast mode is configured."""

    _seed_develop_cli_runtime(develop_cli_repo)
    codex_config = develop_cli_repo / "codex-config.toml"
    codex_config.write_text('service_tier = "fast"\n', encoding="utf-8")
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))
    monkeypatch.chdir(develop_cli_repo)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Keep the develop engine serial by default.",
            "--rationale",
            "Packet execution semantics should stabilize in one lane first.",
            "--json",
        ],
    )

    assert result.exit_code == 2
    assert "Codex policy blocks this workflow" in result.stderr
    assert "service_tier selects fast" in result.stderr


def test_develop_decision_rejects_noncurrent_explicit_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should fail closed when another lane is already active."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    CliRunner().invoke(app, ["develop", "start", "--json"])
    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Record against the wrong packet.",
            "--rationale",
            "This should fail closed.",
            "--work-id",
            "work-049-review-runtime",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["work_id"] == "work-049-review-runtime"
    assert "Another packet is already active" in payload["blocked_reasons"][0]


def test_develop_decision_rejects_nondevelop_handoff_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should fail closed for packets outside the native develop lane."""

    _seed_develop_cli_runtime(develop_cli_repo)
    runtime = RuntimeStateService(develop_cli_repo)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    session_path = runtime.layout.ledger_path("session-ledger")
    updated_progress: list[ProgressRecord] = []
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
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Record against a non-develop packet.",
            "--rationale",
            "This should fail closed.",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["work_id"] == "work-048-develop-engine"
    assert payload["blocked_reasons"] == [
        "work-048-develop-engine does not hand off through the native develop workflow."
    ]


def test_develop_decision_rejects_completed_packet(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should fail closed with structured JSON for completed packets."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)
    monkeypatch.setattr(DevelopWorkflowService, "_run_validation_commands", _passing_validation)

    CliRunner().invoke(
        app,
        [
            "develop",
            "complete",
            "--summary",
            "Completed the develop engine packet.",
            "--json",
        ],
    )
    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Record against a completed packet.",
            "--rationale",
            "This should fail closed.",
            "--work-id",
            "work-048-develop-engine",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["work_id"] == "work-048-develop-engine"
    assert payload["summary"] == "work-048-develop-engine is already complete."
    assert payload["blocked_reasons"] == ["work-048-develop-engine is already complete."]


def test_develop_decision_rejects_when_no_packet_is_available(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should emit blocked JSON when no develop packet is active or ready."""

    _seed_develop_cli_runtime(develop_cli_repo)
    runtime = RuntimeStateService(develop_cli_repo)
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
    monkeypatch.chdir(develop_cli_repo)
    monkeypatch.setattr(DevelopWorkflowService, "_collect_changed_paths", _no_changed_paths)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Record with no develop packet available.",
            "--rationale",
            "This should fail closed.",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["work_id"] is None
    assert payload["summary"] == "Develop decision is blocked."
    assert payload["blocked_reasons"] == [
        "No develop-target packet is currently active or ready."
    ]


def test_develop_decision_rejects_git_unavailable_with_structured_json(
    develop_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Develop decision should emit a blocked JSON report when git cannot start."""

    _seed_develop_cli_runtime(develop_cli_repo)
    monkeypatch.chdir(develop_cli_repo)

    def fake_run(*_args: object, **_kwargs: object) -> object:
        raise FileNotFoundError("git is missing")

    monkeypatch.setattr(develop_service_module.subprocess, "run", fake_run)

    result = CliRunner().invoke(
        app,
        [
            "develop",
            "decision",
            "--kind",
            "architecture",
            "--summary",
            "Record while git is unavailable.",
            "--rationale",
            "This should fail closed.",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
    ]
