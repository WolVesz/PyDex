"""CLI tests for the PyDex planning command surface."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.evidence import ValidationCommandSpec, ValidationEvidenceService
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService
from pydex.toolchain import resolve_uv_command_prefix


@pytest.fixture()
def plan_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for plan CLI tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


def _material_plan_args() -> list[str]:
    """Return CLI args that answer material production-grade planning questions."""

    return [
        "--target-user",
        "billing operators",
        "--primary-workflow",
        "A billing operator runs the workflow and receives a validated invoice output.",
        "--validation-expectation",
        "Focused workflow tests prove the user journey and the baseline harness passes.",
        "--failure-mode",
        "Invalid input fails with clear recovery guidance and no partial output.",
        "--architecture-assumption",
        "Keep the runtime Python-first and avoid new external service dependencies.",
        "--autonomy-boundary",
        "Ask before adding product surfaces or dependencies beyond the accepted plan.",
    ]


def test_plan_draft_json_surfaces_missing_questions(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI should surface unresolved high-value planning questions in JSON mode."""

    monkeypatch.chdir(plan_repo)

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "draft",
            "--request",
            "Build a Python CLI for invoice export.",
            "--profile",
            "cli",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "needs_clarification"
    assert [item["field_name"] for item in payload["questions"]] == [
        "primary_workflows",
        "target_users",
        "desired_final_output",
        "success_criteria",
        "failure_modes",
        "validation_expectations",
        "architecture_assumptions",
        "purpose",
        "autonomy_boundaries",
    ]


def test_plan_draft_persists_and_show_reports_current_plan(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A persisted draft should update canonical state and appear in `plan show`."""

    monkeypatch.chdir(plan_repo)
    runner = CliRunner()

    draft_result = runner.invoke(
        app,
        [
            "plan",
            "draft",
            "--request",
            "Build a Python CLI for invoice export.",
            "--profile",
            "cli",
            "--desired-final-output",
            "A packaged Typer CLI for invoice export.",
            "--purpose",
            "Operators need a repeatable export workflow.",
            "--success-criterion",
            "The CLI exports invoices from the configured source.",
            "--success-criterion",
            "The local harness passes before review.",
            *_material_plan_args(),
            "--json",
        ],
    )

    assert draft_result.exit_code == 0
    draft_payload = json.loads(draft_result.stdout)
    assert draft_payload["status"] == "drafted"
    assert draft_payload["next_ready_work_id"] == "work-010-initialize-project"

    show_result = runner.invoke(app, ["plan", "show", "--json"])

    assert show_result.exit_code == 0
    show_payload = json.loads(show_result.stdout)
    assert show_payload["plan_revision"] == draft_payload["plan_revision"]
    assert show_payload["next_ready_work_id"] == "work-010-initialize-project"
    assert show_payload["desired_final_output"] == "A packaged Typer CLI for invoice export."
    assert show_payload["readiness_posture"] == "ready"
    assert show_payload["target_users"] == ["billing operators"]
    assert show_payload["primary_workflows"]
    assert show_payload["failure_modes"]
    assert show_payload["validation_expectations"]
    assert show_payload["architecture_assumptions"]
    assert show_payload["autonomy_boundaries"]
    assert show_payload["qa_scope_input"]

    review_result = runner.invoke(app, ["plan", "review", "--json"])

    assert review_result.exit_code == 0
    review_payload = json.loads(review_result.stdout)
    assert review_payload["status"] == "ready"


def test_plan_draft_blocks_fast_mode_policy(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workflow commands should not proceed when Codex policy detects Fast mode."""

    codex_config = plan_repo / "codex-config.toml"
    codex_config.write_text('service_tier = "fast"\n', encoding="utf-8")
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))
    monkeypatch.chdir(plan_repo)

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "draft",
            "--request",
            "Build a Python CLI for invoice export.",
            "--profile",
            "cli",
            "--desired-final-output",
            "A packaged Typer CLI for invoice export.",
            "--purpose",
            "Operators need a repeatable export workflow.",
            "--success-criterion",
            "The CLI exports invoices from the configured source.",
            *_material_plan_args(),
            "--json",
        ],
    )

    assert result.exit_code == 2
    assert "Codex policy blocks this workflow" in result.stderr
    assert "service_tier selects fast" in result.stderr


def test_plan_draft_json_blocks_incompatible_active_roadmap(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI should fail closed when a persisted draft tries to rebind an active roadmap."""

    runtime = RuntimeStateService(plan_repo)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
    decisions = [
        DecisionRecord(
            timestamp=timestamp,
            decision_id="dec-intent-contract-r2",
            status="accepted",
            kind="intent_contract",
            plan_revision="pydex-plan-r2",
            intent_id="intent-current",
            problem_statement="Build PyDex.",
            target_outcome="Ship PyDex.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            user_goal="Ship PyDex.",
            solution_philosophy=["Optimize for accurate code first."],
            imperatives=["Keep the implementation Python-first."],
            anti_goals=["Do not widen scope."],
            success_criteria=["The runtime works."],
            quality_bar="High",
            acceptable_tradeoffs=["Prefer explicit code."],
            unacceptable_tradeoffs=["Do not sacrifice correctness."],
            scope_constraints=["Keep the work project-scoped."],
            explicit_out_of_scope=["Mixed-provider routing."],
            qa_scope_input="Ship the packaged runtime.",
            accepted_defaults=["Use uv.", "Use pip-audit."],
            open_questions=[],
            confidence=0.9,
        )
    ]
    progress = [
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="pydex-plan-r2",
            status="accepted",
            summary="Accepted roadmap.",
            authoritative_projection="pydex plan show",
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-000-foundation-bootstrap",
            status="done",
            title="Bootstrap the PyDex package foundation",
            objective="Build the packaged PyDex baseline.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="$initialize",
            why_now=(
                "PyDex needs a project-local runtime baseline before later "
                "engines can build on it."
            ),
            deliverables=[
                "PyDex package baseline",
                "Local runtime configuration",
                "CLI-first harness bootstrap",
            ],
            acceptance_criteria=[
                "The packaged PyDex baseline exists.",
                "The local runtime harness is runnable.",
            ],
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-000-foundation-bootstrap",
            status="done",
            summary="Foundation complete.",
            plan_revision="pydex-plan-r2",
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-040-planning-engine",
            status="ready",
            title="Implement the PyDex planning engine",
            objective="Build the native PyDex planning runtime.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-000-foundation-bootstrap"],
            handoff_target="$develop",
            why_now=(
                "PyDex needs a native planning runtime before initialize, "
                "develop, and review can run through the product."
            ),
            deliverables=[
                "Native PyDex planning runtime",
                "Intent capture and executable work packets",
                "CLI-first planning surfaces",
            ],
            acceptance_criteria=[
                "The PyDex planning runtime preserves the active roadmap safely.",
                "Executable packets remain durable and replayable.",
            ],
            allowed_write_paths=["src/pydex/workflows/plan/**", "src/pydex/cli/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-049-review-runtime",
            status="queued",
            title="Review the PyDex runtime roadmap",
            objective="Close the PyDex quality loop.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-040-planning-engine"],
            handoff_target="$recursive-review-qa",
            why_now=(
                "The PyDex runtime roadmap needs a review gate before the next "
                "workflow engine starts."
            ),
            deliverables=[
                "Review findings for the PyDex runtime roadmap",
                "Validated CLI-first planning behavior",
            ],
            acceptance_criteria=[
                "The PyDex roadmap passes review without unresolved in-scope issues.",
            ],
            allowed_write_paths=["docs/**", "tests/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
    ]
    write_model_ledgers_atomically(
        [
            (runtime.layout.ledger_path("decision-log"), decisions),
            (runtime.layout.ledger_path("progress-ledger"), progress),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()
    monkeypatch.chdir(plan_repo)

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "draft",
            "--request",
            "Build a FastAPI service for invoice export.",
            "--profile",
            "api",
            "--desired-final-output",
            "A FastAPI service for invoice export.",
            "--purpose",
            "Operators need a service endpoint for invoice export.",
            "--success-criterion",
            "The API serves invoice exports.",
            "--success-criterion",
            "The harness passes.",
            *_material_plan_args(),
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "review_blocked"
    assert payload["wrote_state"] is False
    assert payload["review"]["status"] == "blocked"

    show_result = CliRunner().invoke(app, ["plan", "show", "--json"])

    assert show_result.exit_code == 0
    show_payload = json.loads(show_result.stdout)
    assert show_payload["desired_final_output"] == "A packaged PyDex runtime."


def test_plan_draft_json_blocks_active_roadmap_without_replayable_intent(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI should fail closed when an active roadmap has no replayable intent contract."""

    runtime = RuntimeStateService(plan_repo)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
    progress = [
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="pydex-plan-r2",
            status="accepted",
            summary="Accepted roadmap.",
            authoritative_projection="pydex plan show",
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-000-foundation-bootstrap",
            status="done",
            title="Bootstrap the PyDex package foundation",
            objective="Build the packaged PyDex baseline.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="$initialize",
            why_now=(
                "PyDex needs a project-local runtime baseline before later "
                "engines can build on it."
            ),
            deliverables=[
                "PyDex package baseline",
                "Local runtime configuration",
                "CLI-first harness bootstrap",
            ],
            acceptance_criteria=[
                "The packaged PyDex baseline exists.",
                "The local runtime harness is runnable.",
            ],
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-000-foundation-bootstrap",
            status="done",
            summary="Foundation complete.",
            plan_revision="pydex-plan-r2",
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-040-planning-engine",
            status="ready",
            title="Implement the PyDex planning engine",
            objective="Build the native PyDex planning runtime.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-000-foundation-bootstrap"],
            handoff_target="$develop",
            why_now=(
                "PyDex needs a native planning runtime before initialize, "
                "develop, and review can run through the product."
            ),
            deliverables=[
                "Native PyDex planning runtime",
                "Intent capture and executable work packets",
                "CLI-first planning surfaces",
            ],
            acceptance_criteria=[
                "The PyDex planning runtime preserves the active roadmap safely.",
                "Executable packets remain durable and replayable.",
            ],
            allowed_write_paths=["src/pydex/workflows/plan/**", "src/pydex/cli/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-049-review-runtime",
            status="queued",
            title="Review the PyDex runtime roadmap",
            objective="Close the PyDex quality loop.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-040-planning-engine"],
            handoff_target="$recursive-review-qa",
            why_now=(
                "The PyDex runtime roadmap needs a review gate before the next "
                "workflow engine starts."
            ),
            deliverables=[
                "Review findings for the PyDex runtime roadmap",
                "Validated CLI-first planning behavior",
            ],
            acceptance_criteria=[
                "The PyDex roadmap passes review without unresolved in-scope issues.",
            ],
            allowed_write_paths=["docs/**", "tests/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
    ]
    write_model_ledgers_atomically(
        [
            (runtime.layout.ledger_path("decision-log"), []),
            (runtime.layout.ledger_path("progress-ledger"), progress),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()
    monkeypatch.chdir(plan_repo)

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "draft",
            "--request",
            "Continue building PyDex as the default CLI-first Codex runtime.",
            "--profile",
            "cli",
            "--desired-final-output",
            "A packaged PyDex runtime.",
            "--purpose",
            "Replace the skill-only workflow.",
            "--success-criterion",
            "The runtime works.",
            "--success-criterion",
            "The harness passes.",
            *_material_plan_args(),
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "review_blocked"
    assert payload["wrote_state"] is False
    assert payload["review"]["status"] == "blocked"
    assert payload["review"]["issues"][0]["issue_id"] == "PLAN-ROADMAP-002"


def test_plan_followup_json_reuses_setup_evidence(
    plan_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The follow-up command should start at develop when setup proof is fresh."""

    allowed_write_paths = [
        "pyproject.toml",
        ".python-version",
        ".gitignore",
        "README.md",
        "AGENTS.md",
        "config/**",
        "src/**",
        "tests/**",
    ]
    validation_commands = [
        ("tests", "uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=95"),
        ("typecheck", "uv run pyright"),
        ("lint", "uv run ruff check ."),
        ("dependency_audit", "uv run pip-audit ."),
        (
            "quality_gate",
            "uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json",
        ),
    ]
    service = ValidationEvidenceService(plan_repo)
    uv_prefix = resolve_uv_command_prefix(untrusted_root=plan_repo) or ("uv",)
    artifact = plan_repo / ".pydex" / "artifacts" / "pyplexity.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}", encoding="utf-8")
    for command_name, display in validation_commands:
        argv = [*uv_prefix, *display.split()[1:]]
        service.record_execution(
            ValidationCommandSpec(
                work_id="work-010-initialize-project",
                plan_revision=None,
                tier="baseline",
                command_name=command_name,
                display=display,
                argv=argv,
                    cwd=plan_repo,
                    allowed_write_paths=allowed_write_paths,
                    forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
                    artifact_paths=(
                        [".pydex/artifacts/pyplexity.json"]
                        if command_name == "quality_gate"
                        else []
                    ),
                ),
            returncode=0,
            stdout="passed",
            stderr="",
            duration_seconds=1.0,
        )
    monkeypatch.chdir(plan_repo)

    result = CliRunner().invoke(
        app,
        [
            "plan",
            "followup",
            "--request",
            "Add a follow-up CLI workflow.",
            "--profile",
            "cli",
            "--desired-final-output",
            "A second packaged Typer CLI workflow.",
            "--purpose",
            "Operators need the follow-up workflow.",
            "--success-criterion",
            "The new CLI workflow works.",
            "--success-criterion",
            "The local harness passes before review.",
            *_material_plan_args(),
            "--preview",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "drafted"
    assert payload["setup_required"] is False
    assert payload["reused_setup_evidence"] is True
    assert payload["next_ready_work_id"] == "work-020-build-cli-surface"

