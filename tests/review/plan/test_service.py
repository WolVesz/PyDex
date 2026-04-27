"""Tests for the local Socratic planning reviewer used by the review runtime."""

from __future__ import annotations

from datetime import UTC, datetime

from pydex.models.state import WorkPacketRecord
from pydex.review.plan.service import LocalSocraticPlanReviewer
from pydex.workflows.plan.models import IntentContract


def _intent(
    *,
    confidence: float = 0.9,
    desired_final_output: str = "A working PyDex runtime.",
    purpose: str = "Ship PyDex.",
) -> IntentContract:
    return IntentContract(
        intent_id="intent-current",
        problem_statement="Build PyDex.",
        target_outcome="Ship PyDex.",
        desired_final_output=desired_final_output,
        purpose=purpose,
        user_goal="Ship PyDex.",
        solution_philosophy=["Optimize for accurate code first."],
        imperatives=["Keep the runtime Python-first."],
        anti_goals=["Do not widen scope."],
        success_criteria=["The runtime works."],
        quality_bar="High",
        acceptable_tradeoffs=["Prefer explicit code."],
        unacceptable_tradeoffs=["Do not sacrifice correctness."],
        scope_constraints=["Stay project-scoped."],
        explicit_out_of_scope=["Mixed-provider routing."],
        qa_scope_input="Ship the PyDex runtime.",
        accepted_defaults=["Use uv."],
        open_questions=[],
        assumptions=[],
        confidence=confidence,
    )


def _packet(
    work_id: str,
    *,
    handoff_target: str,
    dependencies: list[str] | None = None,
    parallel_safe: bool = False,
    parallelization_rationale: str | None = None,
    worker_count_limit: int | None = None,
    integration_strategy: str | None = None,
) -> WorkPacketRecord:
    return WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id=work_id,
        status="queued",
        title=work_id,
        objective=f"Implement {work_id}.",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=list(dependencies or []),
        handoff_target=handoff_target,
        allowed_write_paths=["src/**"],
        forbidden_write_paths=[".pydex/**"],
        acceptance_criteria=[f"{work_id} is implemented and validated."],
        validation_commands=[
            "uv run pytest",
            "uv run pyright",
            "uv run ruff check .",
            "uv run pip-audit .",
            "uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json",
        ],
        parallel_safe=parallel_safe,
        parallelization_rationale=parallelization_rationale,
        worker_count_limit=worker_count_limit,
        integration_strategy=integration_strategy,
    )


def test_reviewer_flags_low_confidence_and_coarse_plan() -> None:
    """Low-confidence coarse plans should not be marked ready."""

    report = LocalSocraticPlanReviewer().review(
        intent=_intent(confidence=0.5, desired_final_output="", purpose=""),
        packets=[
            WorkPacketRecord(
                timestamp=datetime.now(tz=UTC),
                record_type="work_packet",
                work_id="work-001",
                status="queued",
                title="coarse packet",
                objective="Do everything.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=[],
                handoff_target="$develop",
                allowed_write_paths=[],
                forbidden_write_paths=[],
                validation_commands=["uv run pytest"],
            )
        ],
    )

    assert report.status == "needs_clarification"
    issue_ids = {issue.issue_id for issue in report.issues}
    assert "PLAN-INTENT-001" in issue_ids
    assert "PLAN-INTENT-002" in issue_ids
    assert "PLAN-INTENT-003" in issue_ids
    assert "PLAN-PACKET-001" in issue_ids


def test_reviewer_accepts_ready_delivery_plan() -> None:
    """A bounded initialize-develop-review delivery plan should be ready."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet("work-020", handoff_target="pydex develop", dependencies=["work-010"]),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "ready"
    assert report.issues == []
    assert report.verdict == "Plan is ready for initialization."


def test_reviewer_flags_parallel_and_roadmap_flow_gaps() -> None:
    """Broader roadmaps should catch missing stage gates and unsafe parallel claims."""

    packets = [
        _packet("work-010", handoff_target="pydex develop", parallel_safe=True),
        _packet("work-020", handoff_target="pydex develop", dependencies=["work-010"]),
        _packet("work-030", handoff_target="pydex develop", dependencies=["work-020"]),
        _packet("work-040", handoff_target="pydex develop", dependencies=["work-030"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    issue_ids = {issue.issue_id for issue in report.issues}
    assert report.status == "needs_clarification"
    assert "PLAN-FLOW-010" in issue_ids
    assert "PLAN-FLOW-020" in issue_ids
    assert "PLAN-PARALLEL-work-010" in issue_ids


def test_reviewer_flags_scope_evidence_and_speculative_work() -> None:
    """Plan review should reject broad scope and vague abstraction packets."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        WorkPacketRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet",
            work_id="work-020",
            status="queued",
            title="Generic abstraction layer",
            objective="Rewrite the whole repo with a generic abstraction layer.",
            plan_revision="plan-r1",
            authoritative_packet=True,
            dependencies=["work-010"],
            handoff_target="pydex develop",
            allowed_write_paths=["**/*"],
            forbidden_write_paths=[".pydex/**"],
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    issue_ids = {issue.issue_id for issue in report.issues}
    assert report.status == "needs_clarification"
    assert "PLAN-EVIDENCE-work-020" in issue_ids
    assert "PLAN-SCOPE-work-020" in issue_ids
    assert "PLAN-SIMPLICITY-work-020" in issue_ids

