"""Tests for the local Socratic planning reviewer used by the review runtime."""

from __future__ import annotations

from datetime import UTC, datetime

from pydex.models.state import (
    AcceptanceEvidenceSpec,
    ReadinessContract,
    UserJourneySpec,
    WorkPacketRecord,
)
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
        target_users=["PyDex operators"],
        primary_workflows=["Operator runs PyDex planning, develop, and review without guessing."],
        failure_modes=["Ambiguous scope produces a blocking clarification question."],
        validation_expectations=["The local harness proves packet behavior and review gates."],
        architecture_assumptions=["Keep the runtime Python-first and state-ledger backed."],
        autonomy_boundaries=["Ask before adding new product surfaces or dependencies."],
        acceptable_tradeoffs=["Prefer explicit code."],
        unacceptable_tradeoffs=["Do not sacrifice correctness."],
        scope_constraints=["Stay project-scoped."],
        explicit_out_of_scope=["Mixed-provider routing."],
        qa_scope_input="Ship the PyDex runtime.",
        accepted_defaults=["Use uv."],
        open_questions=[],
        material_open_questions=[],
        readiness_posture="ready",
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
        stop_conditions=["Stop if the packet leaves the accepted intent or validation scope."],
        intent_refs=["intent-current"],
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


def test_reviewer_returns_blocking_clarification_questions_for_material_gaps() -> None:
    """Adversarial review should turn material plan gaps into user questions."""

    intent = _intent().model_copy(
        update={
            "primary_workflows": [],
            "material_open_questions": ["Which workflow proves the feature is ready?"],
            "readiness_posture": "needs_clarification",
            "confidence": 0.7,
        }
    )
    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet("work-020", handoff_target="pydex develop", dependencies=["work-010"]),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=intent, packets=packets)

    assert report.status == "needs_clarification"
    assert any(question.blocks_execution for question in report.clarification_questions)
    assert {
        "material_open_questions",
        "primary_workflows",
    }.issubset({question.field_name for question in report.clarification_questions})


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


def test_reviewer_blocks_readiness_claim_without_contract() -> None:
    """User-QA or business-ready claims need a falsifiable readiness contract."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "title": "Build User QA ready guided UX",
                "objective": "Ship a business-ready UI workflow.",
                "acceptance_criteria": ["The feature is User QA ready."],
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-work-020" in {issue.issue_id for issue in report.issues}


def test_reviewer_blocks_ready_for_qa_claim_without_contract() -> None:
    """Readiness detection should catch common reversed QA phrasing."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "title": "Prepare workflow ready for User QA",
                "objective": "Ship the CLI workflow.",
                "acceptance_criteria": ["The feature is ready for QA."],
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-work-020" in {issue.issue_id for issue in report.issues}


def test_reviewer_blocks_qa_ready_ui_contract_without_journeys() -> None:
    """UI readiness cannot pass planning without observable user journeys."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["ui"],
                    target_users=["operator"],
                    journeys=[],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="ui-proof",
                            requirement="Operator can complete the UI journey.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    issue_ids = {issue.issue_id for issue in report.issues}
    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-UI-work-020" in issue_ids


def test_reviewer_blocks_non_ui_qa_ready_contract_without_journeys() -> None:
    """All QA-ready packets need journeys, not only UI packets."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["cli"],
                    target_users=["operator"],
                    journeys=[],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="cli-proof",
                            requirement="Operator can complete the CLI journey.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    issue_ids = {issue.issue_id for issue in report.issues}
    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-JOURNEY-work-020" in issue_ids


def test_reviewer_blocks_unmapped_readiness_evidence() -> None:
    """Readiness evidence must point at a command or artifact path."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["cli"],
                    target_users=["operator"],
                    journeys=[
                        UserJourneySpec(
                            journey_id="cli-happy-path",
                            actor="operator",
                            goal="Run the CLI command successfully.",
                            steps=["Run the CLI command."],
                            expected_outcome="The command completes with usable output.",
                        )
                    ],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="cli-proof",
                            requirement="CLI journey is proven.",
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    issue_ids = {issue.issue_id for issue in report.issues}
    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-MAPPING-work-020-cli-proof" in issue_ids


def test_reviewer_blocks_readiness_journey_without_evidence_refs() -> None:
    """Plans should not accept nominal journeys that are not tied to evidence."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["cli"],
                    target_users=["operator"],
                    journeys=[
                        UserJourneySpec(
                            journey_id="cli-happy-path",
                            actor="operator",
                            goal="Run the CLI command successfully.",
                            steps=["Run the CLI command."],
                            expected_outcome="The command completes with usable output.",
                        )
                    ],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="cli-proof",
                            requirement="CLI journey is proven.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-JOURNEY-MAPPING-work-020-cli-happy-path" in {
        issue.issue_id for issue in report.issues
    }


def test_reviewer_blocks_readiness_journey_with_unknown_evidence_ref() -> None:
    """Journey refs should point to evidence requirements in the same contract."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["cli"],
                    target_users=["operator"],
                    journeys=[
                        UserJourneySpec(
                            journey_id="cli-happy-path",
                            actor="operator",
                            goal="Run the CLI command successfully.",
                            steps=["Run the CLI command."],
                            expected_outcome="The command completes with usable output.",
                            evidence_refs=["missing-proof"],
                        )
                    ],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="cli-proof",
                            requirement="CLI journey is proven.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-JOURNEY-UNKNOWN-work-020-cli-happy-path" in {
        issue.issue_id for issue in report.issues
    }


def test_reviewer_allows_prototype_data_contract_without_recovery_evidence() -> None:
    """Prototype data packets should not be rejected by QA recovery gates."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="prototype",
                    product_surfaces=["data"],
                    target_users=["operator"],
                    journeys=[],
                    evidence_requirements=[],
                    failure_modes=["Bad uploads may be handled later."],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert "PLAN-READINESS-DATA-work-020" not in {
        issue.issue_id for issue in report.issues
    }


def test_reviewer_blocks_prototype_contract_with_qa_ready_language() -> None:
    """Prototype packets must not carry QA-ready language even when journeys exist."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "title": "Build QA-ready prototype workflow",
                "objective": "Prototype the operator workflow.",
                "readiness_contract": ReadinessContract(
                    production_tier="prototype",
                    product_surfaces=["cli"],
                    target_users=["operator"],
                    journeys=[
                        UserJourneySpec(
                            journey_id="cli-happy-path",
                            actor="operator",
                            goal="Run the CLI command successfully.",
                            steps=["Run the CLI command."],
                            expected_outcome="The command completes with usable output.",
                            evidence_refs=["cli-proof"],
                        )
                    ],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="cli-proof",
                            requirement="CLI journey is proven.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                ),
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert report.status == "needs_clarification"
    assert "PLAN-READINESS-PROTOTYPE-work-020" in {
        issue.issue_id for issue in report.issues
    }


def test_reviewer_blocks_qa_ready_data_contract_without_recovery_evidence() -> None:
    """QA-ready data packets need explicit bad-input recovery proof."""

    packets = [
        _packet("work-010", handoff_target="pydex initialize"),
        _packet(
            "work-020",
            handoff_target="pydex develop",
            dependencies=["work-010"],
        ).model_copy(
            update={
                "readiness_contract": ReadinessContract(
                    production_tier="qa_ready",
                    product_surfaces=["data"],
                    target_users=["operator"],
                    journeys=[
                        UserJourneySpec(
                            journey_id="data-upload",
                            actor="operator",
                            goal="Upload data.",
                            steps=["Upload a CSV."],
                            expected_outcome="The upload succeeds.",
                            evidence_refs=["happy-path"],
                        )
                    ],
                    evidence_requirements=[
                        AcceptanceEvidenceSpec(
                            evidence_id="happy-path",
                            requirement="Happy-path upload works.",
                            validation_commands=["uv run pytest"],
                        )
                    ],
                )
            }
        ),
        _packet("work-030", handoff_target="pydex review", dependencies=["work-020"]),
    ]

    report = LocalSocraticPlanReviewer().review(intent=_intent(), packets=packets)

    assert "PLAN-READINESS-DATA-work-020" in {
        issue.issue_id for issue in report.issues
    }

