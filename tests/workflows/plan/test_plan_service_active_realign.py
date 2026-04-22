"""Active-roadmap realignment tests for the PyDex planning engine."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService
from pydex.workflows.plan import IntentContract, PlanningRequest, PlanningService
from pydex.workflows.plan.service import active_roadmap_compatibility_allows_intent


@pytest.fixture()
def planning_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for planning tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


def _roadmap_packet(work_id: str, *, status: str, handoff_target: str) -> WorkPacketRecord:
    """Build a representative PyDex roadmap packet for compatibility tests."""

    return WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id=work_id,
        status=status,
        title=(
            "Bootstrap the PyDex package foundation"
            if work_id == "work-000-foundation-bootstrap"
            else "Implement the PyDex planning engine"
        ),
        objective=(
            "Build the packaged PyDex baseline."
            if work_id == "work-000-foundation-bootstrap"
            else "Build the native PyDex planning runtime."
        ),
        plan_revision="pydex-plan-r2",
        authoritative_packet=True,
        dependencies=(
            []
            if work_id == "work-000-foundation-bootstrap"
            else ["work-000-foundation-bootstrap"]
        ),
        handoff_target=handoff_target,
        why_now=(
            "PyDex needs a project-local runtime baseline before later "
            "engines can build on it."
            if work_id == "work-000-foundation-bootstrap"
            else "PyDex needs a native planning runtime before initialize, "
            "develop, and review can run through the product."
        ),
        deliverables=(
            [
                "PyDex package baseline",
                "Local runtime configuration",
                "CLI-first harness bootstrap",
            ]
            if work_id == "work-000-foundation-bootstrap"
            else [
                "Native PyDex planning runtime",
                "Intent capture and executable work packets",
                "CLI-first planning surfaces",
            ]
        ),
        acceptance_criteria=(
            [
                "The packaged PyDex baseline exists.",
                "The local runtime harness is runnable.",
            ]
            if work_id == "work-000-foundation-bootstrap"
            else [
                "The PyDex planning runtime preserves the active roadmap safely.",
                "Executable packets remain durable and replayable.",
            ]
        ),
        allowed_write_paths=["src/**"],
        forbidden_write_paths=[".pydex/**"],
        validation_commands=[
            "uv run pytest",
            "uv run pyright",
            "uv run ruff check .",
            "uv run pip-audit .",
        ],
    )


def _intent(
    *,
    target_outcome: str,
    desired_final_output: str,
    purpose: str,
) -> IntentContract:
    """Build a minimal intent contract for compatibility tests."""

    return IntentContract(
        intent_id="intent-current",
        problem_statement=target_outcome,
        target_outcome=target_outcome,
        desired_final_output=desired_final_output,
        purpose=purpose,
        user_goal=target_outcome,
        solution_philosophy=["Optimize for accurate code first."],
        imperatives=["Keep the implementation Python-first."],
        anti_goals=[],
        success_criteria=["The runtime works."],
        quality_bar="High",
        acceptable_tradeoffs=[],
        unacceptable_tradeoffs=[],
        scope_constraints=[],
        explicit_out_of_scope=[],
        qa_scope_input=target_outcome,
        accepted_defaults=[],
        open_questions=[],
        assumptions=[],
        confidence=0.9,
    )


def test_active_roadmap_compatibility_rejects_two_token_overlap() -> None:
    """Two-token lexical overlap is not enough to rebind an active roadmap."""

    current_packets = [
        _roadmap_packet(
            "work-000-foundation-bootstrap",
            status="done",
            handoff_target="$initialize",
        ),
        _roadmap_packet("work-040-planning-engine", status="ready", handoff_target="$develop"),
    ]

    assert active_roadmap_compatibility_allows_intent(
        _intent(
            target_outcome="Refine the packaged runtime.",
            desired_final_output="A packaged runtime.",
            purpose="Improve the runtime.",
        ),
        current_packets,
    ) is False


def test_active_roadmap_compatibility_accepts_three_token_overlap() -> None:
    """Three shared roadmap tokens plus sufficient density can rebind the active roadmap."""

    current_packets = [
        _roadmap_packet(
            "work-000-foundation-bootstrap",
            status="done",
            handoff_target="$initialize",
        ),
        _roadmap_packet("work-040-planning-engine", status="ready", handoff_target="$develop"),
    ]

    assert active_roadmap_compatibility_allows_intent(
        _intent(
            target_outcome="Refine the PyDex packaged runtime.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Improve the PyDex runtime.",
        ),
        current_packets,
    ) is True


def test_persisted_replan_can_realign_drifted_intent_to_active_packets(planning_repo: Path) -> None:
    """A compatible replan should recover from earlier same-revision intent drift."""

    runtime = RuntimeStateService(planning_repo)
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
            target_outcome=(
                "Build PyDex as a Python-first Codex runtime and operator surface that "
                "becomes the default operating layer for CLI-first Python projects first."
            ),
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
        ),
        DecisionRecord(
            timestamp=timestamp.replace(microsecond=1),
            decision_id="dec-intent-contract-bad-rebind",
            status="accepted",
            kind="intent_contract",
            plan_revision="pydex-plan-r2",
            intent_id="intent-current",
            problem_statement="Build a FastAPI service for invoice export.",
            target_outcome="Build a FastAPI service for invoice export.",
            desired_final_output="A FastAPI service for invoice export.",
            purpose="Operators need a service endpoint for invoice export.",
            user_goal="Ship the invoice export API.",
            solution_philosophy=["Optimize for accurate code first."],
            imperatives=["Use FastAPI with explicit async design and typed boundaries."],
            anti_goals=["Do not hide API behavior behind untyped shortcuts."],
            success_criteria=["The API serves invoice exports."],
            quality_bar="High",
            acceptable_tradeoffs=["Prefer explicit code."],
            unacceptable_tradeoffs=["Do not sacrifice correctness."],
            scope_constraints=["Keep the work project-scoped."],
            explicit_out_of_scope=["Desktop GUI surfaces."],
            qa_scope_input="Ship the FastAPI service.",
            accepted_defaults=["Use uv.", "Use pip-audit."],
            open_questions=[],
            confidence=0.9,
        ),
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

    report = PlanningService(planning_repo).draft_plan(
        PlanningRequest(
            request="Continue building PyDex as the default CLI-first Codex runtime.",
            profile="cli",
            target_outcome=(
                "Build PyDex as a Python-first Codex runtime and operator surface that "
                "becomes the default operating layer for CLI-first Python projects first."
            ),
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            success_criteria=["The runtime works.", "The harness passes."],
        ),
        accept_assumptions=False,
        persist=True,
    )

    assert report.status == "drafted"
    assert report.wrote_state is True

    snapshot = runtime.derive_current_views()
    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.intent.decision_id == report.decision_id
    assert snapshot.intent.source_timestamp is not None
    assert snapshot.intent.source_timestamp > timestamp.replace(microsecond=1)
    assert snapshot.intent.target_outcome is not None
    assert snapshot.intent.target_outcome.startswith("Build PyDex as a Python-first Codex runtime")
    assert snapshot.intent.desired_final_output == "A packaged PyDex runtime."

