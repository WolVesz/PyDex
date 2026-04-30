"""Service-level tests for the PyDex planning engine."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

import pytest

from pydex.evidence import ValidationCommandSpec, ValidationEvidenceService
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    ReadinessContract,
    SessionRecord,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.review.plan import LocalSocraticPlanReviewer
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService
from pydex.toolchain import resolve_uv_command_prefix
from pydex.workflows import plan as planning_package
from pydex.workflows.plan import (
    IntentContract,
    PlanDraftReport,
    PlanningRequest,
    PlanningService,
    PlanQuestion,
    PlanReviewReport,
    PlanShowReport,
    WorkPacketSummary,
)


class _ReadyPydexIntentFields(TypedDict):
    """Typed material fields for ready PyDex roadmap fixtures."""

    target_users: list[str]
    primary_workflows: list[str]
    failure_modes: list[str]
    validation_expectations: list[str]
    architecture_assumptions: list[str]
    autonomy_boundaries: list[str]
    material_open_questions: list[str]
    readiness_posture: str


@pytest.fixture()
def planning_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for planning tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


def _record_full_initialize_evidence(project_root: Path) -> None:
    """Record reusable evidence for every generated initialize validation command."""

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
    service = ValidationEvidenceService(project_root)
    uv_prefix = resolve_uv_command_prefix(untrusted_root=project_root) or ("uv",)
    artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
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
                cwd=project_root,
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


def _complete_planning_request(**updates: object) -> PlanningRequest:
    """Return a production-grade planning request with material ambiguity answered."""

    data: dict[str, object] = {
        "request": "Build a Python CLI for invoice export.",
        "profile": "cli",
        "desired_final_output": "A packaged Typer CLI for invoice export.",
        "purpose": "Operators need a repeatable export workflow.",
        "target_users": ["billing operators"],
        "primary_workflows": [
            "A billing operator runs the export command and receives a validated invoice file."
        ],
        "success_criteria": [
            "The CLI can export invoices from the configured source.",
            "The local harness passes before review.",
        ],
        "validation_expectations": [
            "Focused CLI tests prove the invoice export workflow and the baseline harness passes."
        ],
        "failure_modes": [
            "Invalid input paths produce clear recovery guidance without partial output."
        ],
        "architecture_assumptions": [
            "Use a Typer CLI with Python-first configuration and no external service dependency."
        ],
        "autonomy_boundaries": [
            "The agent may choose implementation details within the plan, but must ask before "
            "adding new product surfaces or dependencies."
        ],
    }
    data.update(updates)
    return PlanningRequest.model_validate(data)


def _ready_pydex_intent_fields() -> _ReadyPydexIntentFields:
    """Return material intent fields for legacy roadmap fixtures."""

    return {
        "target_users": ["PyDex operators"],
        "primary_workflows": [
            "A PyDex operator plans, develops, and reviews a CLI-first Python project."
        ],
        "failure_modes": ["Ambiguous scope blocks before implementation starts."],
        "validation_expectations": [
            "The workflow is proven by focused tests and the baseline harness."
        ],
        "architecture_assumptions": [
            "Keep the runtime Python-first and state-ledger backed."
        ],
        "autonomy_boundaries": [
            "Ask before adding new product surfaces or external dependencies."
        ],
        "material_open_questions": [],
        "readiness_posture": "ready",
    }


def test_draft_plan_returns_high_value_questions_by_default(planning_repo: Path) -> None:
    """Planning should stop and ask the top unresolved questions before persisting state."""

    service = PlanningService(planning_repo)

    report = service.draft_plan(
        PlanningRequest(
            request="Build a Python CLI for invoice export.",
            profile="cli",
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "needs_clarification"
    assert report.wrote_state is False
    assert [question.field_name for question in report.questions] == [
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


def test_draft_plan_persists_intent_and_packets_when_ready(planning_repo: Path) -> None:
    """A ready planning request should append durable intent and packet state."""

    service = PlanningService(planning_repo)

    report = service.draft_plan(
        _complete_planning_request(),
        accept_assumptions=False,
        persist=True,
    )

    assert report.status == "drafted"
    assert report.wrote_state is True
    assert report.plan_revision is not None
    assert report.next_ready_work_id == "work-010-initialize-project"

    decisions = read_decision_ledger(
        RuntimeStateService(planning_repo).layout.ledger_path("decision-log")
    )
    progress = read_progress_ledger(
        RuntimeStateService(planning_repo).layout.ledger_path("progress-ledger")
    )

    assert decisions[-1].kind == "intent_contract"
    assert decisions[-1].desired_final_output == "A packaged Typer CLI for invoice export."
    packet_work_ids = [
        record.work_id for record in progress if isinstance(record, WorkPacketRecord)
    ]
    assert packet_work_ids == [
        "work-010-initialize-project",
        "work-020-build-cli-surface",
        "work-030-review-and-harden-cli",
    ]
    harden_packet = next(
        record
        for record in progress
        if isinstance(record, WorkPacketRecord)
        and record.work_id == "work-030-review-and-harden-cli"
    )
    assert harden_packet.readiness_contract is not None
    assert harden_packet.readiness_contract.production_tier == "prototype"
    assert {
        requirement.evidence_id
        for requirement in harden_packet.readiness_contract.evidence_requirements
    } == {"harness-green", "operator-docs"}
    snapshot = RuntimeStateService(planning_repo).derive_current_views()
    assert snapshot.work.next_ready_work_id == "work-010-initialize-project"


def test_accept_assumptions_cannot_bypass_material_ambiguity(planning_repo: Path) -> None:
    """Production-grade planning should not convert material unknowns into assumptions."""

    service = PlanningService(planning_repo)

    report = service.draft_plan(
        PlanningRequest(
            request="Build a Python CLI for invoice export.",
            profile="cli",
        ),
        accept_assumptions=True,
        persist=True,
    )

    assert report.status == "needs_clarification"
    assert report.assumptions
    assert report.wrote_state is False
    assert report.intent is not None
    assert report.intent.readiness_posture == "needs_clarification"
    assert read_decision_ledger(
        RuntimeStateService(planning_repo).layout.ledger_path("decision-log")
    ) == []


def test_prototype_plan_can_carry_material_questions_explicitly(planning_repo: Path) -> None:
    """Prototype work can proceed with visible ambiguity but is not readiness-approved."""

    report = PlanningService(planning_repo).draft_plan(
        PlanningRequest(
            request="Spike a Python CLI for invoice export.",
            profile="cli",
            prototype=True,
        ),
        accept_assumptions=True,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.intent is not None
    assert report.intent.readiness_posture == "prototype_only"
    assert report.intent.material_open_questions
    assert any("Prototype-only planning" in assumption for assumption in report.assumptions)


def test_followup_plan_starts_at_develop_when_setup_evidence_is_reusable(
    planning_repo: Path,
) -> None:
    """Follow-up planning should not force initialize when fresh setup proof exists."""

    _record_full_initialize_evidence(planning_repo)

    report = PlanningService(planning_repo).followup_plan(
        _complete_planning_request(
            request="Add a second CLI workflow after setup is proven.",
            desired_final_output="A second packaged Typer CLI workflow.",
            purpose="Operators need the follow-up workflow.",
            success_criteria=[
                "The new CLI workflow works.",
                "The local harness passes before review.",
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is False
    assert report.reused_setup_evidence is True
    assert report.next_ready_work_id == "work-020-build-cli-surface"
    assert [packet.work_id for packet in report.packets] == [
        "work-020-build-cli-surface",
        "work-030-review-and-harden-cli",
    ]


def test_followup_plan_requires_initialize_when_setup_evidence_is_stale(
    planning_repo: Path,
) -> None:
    """Changed setup inputs should stale initialize evidence and force setup again."""

    _record_full_initialize_evidence(planning_repo)
    (planning_repo / "pyproject.toml").write_text(
        "[project]\nname='sample-app'\ndescription='changed'\n",
        encoding="utf-8",
    )

    report = PlanningService(planning_repo).followup_plan(
        _complete_planning_request(
            request="Add a second CLI workflow after setup inputs changed.",
            desired_final_output="A second packaged Typer CLI workflow.",
            purpose="Operators need the follow-up workflow.",
            success_criteria=[
                "The new CLI workflow works.",
                "The local harness passes before review.",
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is True
    assert report.reused_setup_evidence is False
    assert report.next_ready_work_id == "work-010-initialize-project"


def test_followup_plan_requires_initialize_when_request_mentions_setup_change(
    planning_repo: Path,
) -> None:
    """Fresh setup evidence should not skip initialize when new setup work is requested."""

    _record_full_initialize_evidence(planning_repo)

    report = PlanningService(planning_repo).followup_plan(
        _complete_planning_request(
            request="Add a CLI workflow and update pyproject dependencies for the toolchain.",
            desired_final_output="A CLI workflow with updated package configuration.",
            purpose="Operators need the follow-up workflow.",
            success_criteria=[
                "The new CLI workflow works.",
                "The dependency configuration is updated.",
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is True
    assert report.reused_setup_evidence is True
    assert report.next_ready_work_id == "work-010-initialize-project"


def test_followup_plan_requires_initialize_when_profile_changes(
    planning_repo: Path,
) -> None:
    """Reusable CLI setup evidence should not skip initialize for a new API surface."""

    service = PlanningService(planning_repo)
    baseline = service.draft_plan(
        _complete_planning_request(),
        accept_assumptions=False,
        persist=True,
    )
    assert baseline.status == "drafted"
    _record_full_initialize_evidence(planning_repo)

    report = service.followup_plan(
        _complete_planning_request(
            request="Add a FastAPI invoice export endpoint.",
            profile="api",
            desired_final_output="A FastAPI service for invoice export.",
            purpose="Operators need an API endpoint for invoice export.",
            target_users=["billing API operators"],
            primary_workflows=[
                "A billing operator calls the API and receives a validated invoice export."
            ],
            validation_expectations=[
                "Focused API tests prove the endpoint and the baseline harness passes."
            ],
            architecture_assumptions=[
                "Use FastAPI with typed boundaries and explicit async behavior."
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is True
    assert report.reused_setup_evidence is True
    assert report.next_ready_work_id == "work-010-initialize-project"


def test_followup_plan_does_not_treat_product_config_wording_as_setup_change(
    planning_repo: Path,
) -> None:
    """Domain wording about runtime/config should not force initialize by itself."""

    _record_full_initialize_evidence(planning_repo)

    report = PlanningService(planning_repo).followup_plan(
        _complete_planning_request(
            request="Add a runtime behavior screen for the CLI product.",
            desired_final_output="A CLI workflow that displays package configuration data.",
            purpose="Operators need to inspect product environment behavior.",
            success_criteria=[
                "The product configuration view works.",
                "The local harness passes before review.",
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is False
    assert report.next_ready_work_id == "work-020-build-cli-surface"


def test_followup_plan_does_not_treat_unrelated_evidence_as_setup(
    planning_repo: Path,
) -> None:
    """Follow-up planning should only skip initialize for reusable initialize evidence."""

    ValidationEvidenceService(planning_repo).record_execution(
        ValidationCommandSpec(
            work_id="work-020-build-cli-surface",
            plan_revision=None,
            tier="packet",
            command_name="tests",
            display="uv run pytest tests -q",
            argv=["uv", "run", "pytest", "tests", "-q"],
            cwd=planning_repo,
            allowed_write_paths=["src/**", "tests/**"],
            forbidden_write_paths=[".pydex/state/**"],
            artifact_paths=[],
        ),
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )

    report = PlanningService(planning_repo).followup_plan(
        _complete_planning_request(
            request="Add a second CLI workflow after unrelated work.",
            desired_final_output="A second packaged Typer CLI workflow.",
            purpose="Operators need the follow-up workflow.",
            success_criteria=[
                "The new CLI workflow works.",
                "The local harness passes before review.",
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.setup_required is True
    assert report.reused_setup_evidence is False
    assert report.next_ready_work_id == "work-010-initialize-project"


def test_local_socratic_review_flags_unsafe_parallel_packets() -> None:
    """The local review layer should catch unsafe parallel claims deterministically."""

    reviewer = LocalSocraticPlanReviewer()
    intent = IntentContract(
        intent_id="intent-current",
        problem_statement="Build a CLI.",
        target_outcome="A working CLI.",
        desired_final_output="A packaged CLI.",
        purpose="Operators need a repeatable workflow.",
        user_goal="Ship a CLI.",
        solution_philosophy=["Optimize for accurate code first."],
        imperatives=["Keep the implementation Python-first."],
        anti_goals=[],
        success_criteria=["The CLI works."],
        quality_bar="High",
        target_users=["operators"],
        primary_workflows=["Operator runs the CLI and receives the expected output."],
        failure_modes=["Invalid input fails with clear recovery guidance."],
        validation_expectations=["The CLI workflow is covered by tests."],
        architecture_assumptions=["Use a Python Typer CLI."],
        autonomy_boundaries=["Ask before adding product surfaces or dependencies."],
        acceptable_tradeoffs=[],
        unacceptable_tradeoffs=[],
        scope_constraints=[],
        explicit_out_of_scope=[],
        qa_scope_input="Build a packaged CLI.",
        accepted_defaults=[],
        open_questions=[],
        material_open_questions=[],
        readiness_posture="ready",
        assumptions=[],
        confidence=0.9,
    )
    packets = [
        WorkPacketRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet",
            work_id="work-010-initialize-project",
            status="queued",
            title="Initialize",
            objective="Initialize the repo.",
            plan_revision="plan-test",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="pydex initialize",
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=["uv run pytest"],
            parallel_safe=False,
        ),
        WorkPacketRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet",
            work_id="work-020-build-cli-surface",
            status="queued",
            title="Build CLI",
            objective="Build the CLI.",
            plan_revision="plan-test",
            authoritative_packet=True,
            dependencies=["work-010-initialize-project"],
            handoff_target="pydex review",
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=["uv run pytest"],
            parallel_safe=True,
        ),
    ]

    report = reviewer.review(intent=intent, packets=packets)

    assert report.status == "needs_clarification"
    assert any(
        issue.issue_id == "PLAN-PARALLEL-work-020-build-cli-surface" for issue in report.issues
    )


@pytest.mark.parametrize(
    ("profile", "expected_work_id", "expected_phrase"),
    [
        ("api", "work-020-build-api-surface", "FastAPI"),
        ("data", "work-020-build-data-pipeline", "SQL"),
        ("ml", "work-020-build-ml-workflow", "PyTorch"),
    ],
)
def test_draft_plan_preview_supports_non_cli_profiles(
    planning_repo: Path,
    profile: str,
    expected_work_id: str,
    expected_phrase: str,
) -> None:
    """Preview planning should generate profile-specific packets and defaults."""

    report = PlanningService(planning_repo).draft_plan(
        _complete_planning_request(
            request=f"Build a Python {profile} workflow.",
            profile=profile,  # pyright: ignore[reportArgumentType]
            desired_final_output=f"A Python {profile} workflow with tests and docs.",
            primary_workflows=[
                f"An operator runs the {profile} workflow and receives the expected output."
            ],
        ),
        accept_assumptions=True,
        persist=False,
    )

    assert report.status == "drafted"
    assert report.wrote_state is False
    assert report.decision_id is None
    assert report.review is not None
    assert report.review.status == "ready"
    assert report.packets[1].work_id == expected_work_id
    assert report.intent is not None
    assert expected_phrase in "\n".join(report.intent.imperatives)


def test_plan_reports_render_text_output() -> None:
    """The planning report models should produce readable plain-text output."""

    question = PlanQuestion(
        field_name="purpose",
        priority=1,
        question="Why does the work matter?",
        reason="Tradeoffs depend on the reason for the work.",
    )
    summary = WorkPacketSummary(
        work_id="work-010-initialize-project",
        title="Initialize the baseline",
        handoff_target="pydex initialize",
        status="queued",
        dependencies=[],
    )
    intent = IntentContract(
        intent_id="intent-current",
        problem_statement="Build a Python CLI.",
        target_outcome="Ship a CLI.",
        desired_final_output="A packaged Python CLI.",
        purpose="Operators need a repeatable workflow.",
        user_goal="Ship a CLI.",
        solution_philosophy=["Optimize for accurate code first."],
        imperatives=["Keep the implementation Python-first."],
        anti_goals=["Do not widen scope."],
        success_criteria=["The CLI works."],
        quality_bar="High",
        target_users=["operators"],
        primary_workflows=["Operator runs the CLI and receives the expected output."],
        failure_modes=["Invalid input fails with clear recovery guidance."],
        validation_expectations=["The CLI workflow is covered by tests."],
        architecture_assumptions=["Use a Python Typer CLI."],
        autonomy_boundaries=["Ask before adding product surfaces or dependencies."],
        acceptable_tradeoffs=["Prefer explicit code."],
        unacceptable_tradeoffs=["Do not sacrifice correctness."],
        scope_constraints=["Keep the repo project-scoped."],
        explicit_out_of_scope=["Web UI work."],
        qa_scope_input="Ship a packaged CLI.",
        accepted_defaults=["Use uv."],
        open_questions=["Should exports support CSV only?"],
        material_open_questions=[],
        readiness_posture="ready",
        assumptions=["Use the CLI profile defaults."],
        confidence=0.9,
    )
    review = PlanReviewReport(
        status="ready",
        plan_revision="plan-test",
        score=9.5,
        confidence=0.9,
        verdict="Plan is ready.",
        issues=[],
    )
    draft = PlanDraftReport(
        status="drafted",
        project_root="C:/tmp/project",
        profile="cli",
        confidence=0.9,
        wrote_state=False,
        plan_revision="plan-test",
        decision_id="dec-1",
        next_ready_work_id="work-010-initialize-project",
        questions=[question],
        assumptions=intent.assumptions,
        intent=intent,
        packets=[summary],
        review=review,
    )
    show = PlanShowReport(
        project_root="C:/tmp/project",
        generated_at=datetime.now(tz=UTC),
        plan_revision="plan-test",
        next_ready_work_id="work-010-initialize-project",
        target_outcome=intent.target_outcome,
        desired_final_output=intent.desired_final_output,
        purpose=intent.purpose,
        accepted_defaults=intent.accepted_defaults,
        open_questions=intent.open_questions,
        packets=[summary],
        blocker_summaries=["blocked: waiting on credentials"],
    )

    assert "review_status=ready" in draft.as_lines()
    assert "score=9.5" in review.as_lines()
    assert "blocker=blocked: waiting on credentials" in show.as_lines()


def test_planning_package_exports_service_lazily() -> None:
    """The plan package should expose the service without an eager import cycle."""

    assert planning_package.PlanningService is PlanningService


def test_review_current_plan_accepts_roadmap_with_update_overlays(
    planning_repo: Path,
) -> None:
    """Roadmap review should use packet updates and roadmap flow rules."""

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
            target_outcome="Ship PyDex.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            user_goal="Ship PyDex.",
            solution_philosophy=["Optimize for accurate code first."],
            imperatives=["Keep the implementation Python-first."],
            anti_goals=["Do not widen scope."],
            success_criteria=["The runtime works.", "The harness passes."],
            quality_bar="High",
            acceptable_tradeoffs=["Prefer explicit code."],
            unacceptable_tradeoffs=["Do not sacrifice correctness."],
            scope_constraints=["Keep the work project-scoped."],
            explicit_out_of_scope=["Mixed-provider routing."],
            qa_scope_input="Ship the packaged runtime.",
            **_ready_pydex_intent_fields(),
            accepted_defaults=["Use uv.", "Use pip-audit."],
            open_questions=[],
            assumptions=["Keep the accepted roadmap packet set."],
            confidence=0.9,
        ),
        DecisionRecord(
            timestamp=timestamp.replace(microsecond=1),
            decision_id="dec-intent-contract-preview",
            status="accepted",
            kind="intent_contract",
            plan_revision="plan-preview",
            intent_id="intent-preview",
            problem_statement="Build a toy preview app.",
            target_outcome="Ship the preview app.",
            desired_final_output="A toy CLI preview.",
            purpose="Exercise preview drafting.",
            user_goal="Preview another project.",
            solution_philosophy=["Keep previews isolated."],
            imperatives=["Do not replace the active roadmap."],
            anti_goals=["Do not overwrite the accepted plan."],
            success_criteria=["The preview stays out of the active roadmap."],
            quality_bar="High",
            acceptable_tradeoffs=["Use previews for off-roadmap work."],
            unacceptable_tradeoffs=["Do not replace the active roadmap."],
            scope_constraints=["Keep the preview out of the active plan revision."],
            explicit_out_of_scope=["Replacing the accepted roadmap."],
            qa_scope_input="Preview only.",
            accepted_defaults=["Use uv."],
            open_questions=[],
            assumptions=["This is only a preview."],
            confidence=0.8,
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
            title="Bootstrap the package foundation",
            objective="Create the package baseline.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="$initialize",
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/**"],
            validation_commands=[
                "uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=95",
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
            status="queued",
            title="Implement the planning engine",
            objective="Add the native planning runtime.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-000-foundation-bootstrap"],
            handoff_target="$develop",
            allowed_write_paths=["src/pydex/workflows/plan/**", "src/pydex/cli/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest tests/workflows/plan -q",
                "uv run pyright src/pydex/workflows/plan src/pydex/review/plan",
                "uv run ruff check src/pydex/workflows/plan src/pydex/review/plan",
            ],
        ),
        WorkPacketUpdateRecord(
            timestamp=timestamp,
            record_type="work_packet_update",
            work_id="work-040-planning-engine",
            status="queued",
            plan_revision="pydex-plan-r2",
            readiness_contract=ReadinessContract(
                production_tier="prototype",
                product_surfaces=["cli"],
            ),
            validation_commands=[
                "uv run pytest tests/workflows/plan -q",
                "uv run pyright src/pydex/workflows/plan src/pydex/review/plan",
                "uv run ruff check src/pydex/workflows/plan src/pydex/review/plan",
                "uv run pip-audit .",
            ],
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-045-initialize-engine",
            status="queued",
            title="Implement the initialize engine",
            objective="Turn plans into runnable baselines.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-040-planning-engine"],
            handoff_target="$develop",
            allowed_write_paths=["src/pydex/initialize/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest tests/workflows/initialize -q",
                "uv run pyright src/pydex/initialize src/pydex/workflows/initialize",
                "uv run ruff check src/pydex/initialize src/pydex/workflows/initialize",
                "uv run pip-audit .",
            ],
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-050-core-runtime-proof",
            status="queued",
            title="Prove the core runtime",
            objective="Run the CLI-first proof gate.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-045-initialize-engine"],
            handoff_target="$recursive-review-qa",
            allowed_write_paths=["tests/e2e/**", "docs/**"],
            forbidden_write_paths=[".pydex/state/**"],
            validation_commands=[
                "uv run pytest tests/e2e -q",
                "uv run pyright src",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-040-planning-engine",
            status="queued",
            summary="Planning is next.",
            plan_revision="pydex-plan-r2",
        ),
    ]
    progress = [
        record.model_copy(
            update={
                "intent_refs": ["intent-current"],
                "stop_conditions": ["Stop if the packet leaves the accepted PyDex roadmap."],
            }
        )
        if isinstance(record, WorkPacketRecord)
        else record
        for record in progress
    ]
    sessions = [
        SessionRecord(
            timestamp=timestamp,
            session_id="sess-plan",
            event="session_end",
            mode="plan",
            status="completed",
            summary="Planning completed.",
        )
    ]

    write_model_ledgers_atomically(
        [
            (runtime.layout.ledger_path("decision-log"), decisions),
            (runtime.layout.ledger_path("progress-ledger"), progress),
            (runtime.layout.ledger_path("session-ledger"), sessions),
        ]
    )
    runtime.write_current_views()

    report = PlanningService(planning_repo).review_current_plan()
    show_report = PlanningService(planning_repo).show_current_plan()

    assert report.status == "ready"
    assert report.issues == []
    assert report.verdict == "Plan is ready for the next execution stage."
    assert show_report.accepted_defaults == ["Use uv.", "Use pip-audit."]
    assert show_report.target_outcome == "Ship PyDex."
    assert show_report.assumptions == ["Keep the accepted roadmap packet set."]
    progress_after_review = read_progress_ledger(runtime.layout.ledger_path("progress-ledger"))
    snapshot_after_review = runtime.derive_current_views()
    current_packets = PlanningService(planning_repo)._current_packets(  # pyright: ignore[reportPrivateUsage]
        progress_after_review,
        snapshot_after_review,
    )
    planning_packet = next(
        packet for packet in current_packets if packet.work_id == "work-040-planning-engine"
    )
    assert planning_packet.readiness_contract is not None
    assert planning_packet.readiness_contract.production_tier == "prototype"
    packet_statuses = {packet.work_id: packet.status for packet in show_report.packets}
    assert packet_statuses["work-000-foundation-bootstrap"] == "done"
    assert packet_statuses["work-040-planning-engine"] == "queued"


def test_persisted_replan_preserves_active_roadmap(planning_repo: Path) -> None:
    """Persisting a draft on an active plan should update intent without replacing packets."""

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
            target_outcome="Ship PyDex.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            user_goal="Ship PyDex.",
            solution_philosophy=["Optimize for accurate code first."],
            imperatives=["Keep the implementation Python-first."],
            anti_goals=["Do not widen scope."],
            success_criteria=["The runtime works.", "The harness passes."],
            quality_bar="High",
            acceptable_tradeoffs=["Prefer explicit code."],
            unacceptable_tradeoffs=["Do not sacrifice correctness."],
            scope_constraints=["Keep the work project-scoped."],
            explicit_out_of_scope=["Mixed-provider routing."],
            qa_scope_input="Ship the packaged runtime.",
            **_ready_pydex_intent_fields(),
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
            status="queued",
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
            forbidden_write_paths=[".pydex/current/**"],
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
            work_id="work-040-planning-engine",
            status="queued",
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
            allowed_write_paths=["src/pydex/workflows/plan/**"],
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-040-planning-engine",
            status="ready",
            summary="Planning engine is next.",
            plan_revision="pydex-plan-r2",
        ),
    ]
    progress = [
        record.model_copy(
            update={
                "intent_refs": ["intent-current"],
                "stop_conditions": ["Stop if the packet leaves the accepted PyDex roadmap."],
            }
        )
        if isinstance(record, WorkPacketRecord)
        else record
        for record in progress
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
        _complete_planning_request(
            request="Refine the PyDex planning engine for the active roadmap.",
            target_outcome="Ship PyDex.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            success_criteria=["The runtime works.", "The harness passes."],
            target_users=["PyDex operators"],
            primary_workflows=[
                "A PyDex operator plans, develops, and reviews a CLI-first Python project."
            ],
            failure_modes=["Ambiguous scope blocks before implementation starts."],
            validation_expectations=[
                "The workflow is proven by focused tests and the baseline harness."
            ],
            architecture_assumptions=[
                "Keep the runtime Python-first and state-ledger backed."
            ],
            autonomy_boundaries=[
                "Ask before adding new product surfaces or external dependencies."
            ],
        ),
        accept_assumptions=False,
        persist=True,
    )

    assert report.status == "drafted"
    assert report.plan_revision == "pydex-plan-r2"
    assert report.next_ready_work_id == "work-040-planning-engine"

    snapshot = runtime.derive_current_views()
    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.plan.packet_order == [
        "work-000-foundation-bootstrap",
        "work-040-planning-engine",
        "work-049-review-runtime",
    ]
    assert snapshot.work.next_ready_work_id == "work-040-planning-engine"
    assert [packet.work_id for packet in report.packets] == [
        "work-000-foundation-bootstrap",
        "work-040-planning-engine",
        "work-049-review-runtime",
    ]

    preview_report = PlanningService(planning_repo).draft_plan(
        _complete_planning_request(
            request="Refine the PyDex planning engine for the active roadmap.",
            target_outcome="Ship PyDex.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            success_criteria=["The runtime works.", "The harness passes."],
            target_users=["PyDex operators"],
            primary_workflows=[
                "A PyDex operator plans, develops, and reviews a CLI-first Python project."
            ],
            failure_modes=["Ambiguous scope blocks before implementation starts."],
            validation_expectations=[
                "The workflow is proven by focused tests and the baseline harness."
            ],
            architecture_assumptions=[
                "Keep the runtime Python-first and state-ledger backed."
            ],
            autonomy_boundaries=[
                "Ask before adding new product surfaces or external dependencies."
            ],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert preview_report.status == "drafted"
    assert preview_report.wrote_state is False
    assert preview_report.plan_revision == "pydex-plan-r2"
    assert preview_report.next_ready_work_id == "work-040-planning-engine"
    assert [packet.work_id for packet in preview_report.packets] == [
        "work-000-foundation-bootstrap",
        "work-040-planning-engine",
        "work-049-review-runtime",
    ]


def test_persisted_replan_blocks_incompatible_active_roadmap(planning_repo: Path) -> None:
    """An incompatible persisted draft should not rebind the active roadmap."""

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
            **_ready_pydex_intent_fields(),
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
            status="queued",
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
            forbidden_write_paths=[".pydex/current/**"],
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
            work_id="work-040-planning-engine",
            status="queued",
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
            allowed_write_paths=["src/pydex/workflows/plan/**"],
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-040-planning-engine",
            status="ready",
            summary="Planning engine is next.",
            plan_revision="pydex-plan-r2",
        ),
    ]
    progress = [
        record.model_copy(
            update={
                "intent_refs": ["intent-current"],
                "stop_conditions": ["Stop if the packet leaves the accepted PyDex roadmap."],
            }
        )
        if isinstance(record, WorkPacketRecord)
        else record
        for record in progress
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
        _complete_planning_request(
            request="Build a FastAPI service for invoice export.",
            profile="api",
            desired_final_output="A FastAPI service for invoice export.",
            purpose="Operators need a service endpoint for invoice export.",
            success_criteria=["The API serves invoice exports.", "The harness passes."],
        ),
        accept_assumptions=False,
        persist=True,
    )

    assert report.status == "review_blocked"
    assert report.wrote_state is False
    assert report.plan_revision == "pydex-plan-r2"
    assert report.review is not None
    assert report.review.status == "blocked"

    snapshot = runtime.derive_current_views()
    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.work.next_ready_work_id == "work-040-planning-engine"

    preview_report = PlanningService(planning_repo).draft_plan(
        _complete_planning_request(
            request="Build a FastAPI service for invoice export.",
            profile="api",
            desired_final_output="A FastAPI service for invoice export.",
            purpose="Operators need a service endpoint for invoice export.",
            success_criteria=["The API serves invoice exports.", "The harness passes."],
        ),
        accept_assumptions=False,
        persist=False,
    )

    assert preview_report.status == "review_blocked"
    assert preview_report.review is not None
    assert preview_report.review.status == "blocked"


def test_replan_blocks_when_active_roadmap_has_no_replayable_intent(
    planning_repo: Path,
) -> None:
    """An active roadmap without a replayable intent should fail closed for preview and persist."""

    runtime = RuntimeStateService(planning_repo)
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
            forbidden_write_paths=[".pydex/current/**"],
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
            allowed_write_paths=["src/pydex/workflows/plan/**"],
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
            forbidden_write_paths=["src/pydex/orchestration/**"],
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
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-040-planning-engine",
            status="ready",
            summary="Planning engine is next.",
            plan_revision="pydex-plan-r2",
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

    persisted_report = PlanningService(planning_repo).draft_plan(
        _complete_planning_request(
            request="Continue building PyDex as the default CLI-first Codex runtime.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            success_criteria=["The runtime works.", "The harness passes."],
        ),
        accept_assumptions=False,
        persist=True,
    )
    preview_report = PlanningService(planning_repo).draft_plan(
        _complete_planning_request(
            request="Continue building PyDex as the default CLI-first Codex runtime.",
            desired_final_output="A packaged PyDex runtime.",
            purpose="Replace the skill-only workflow.",
            success_criteria=["The runtime works.", "The harness passes."],
        ),
        accept_assumptions=False,
        persist=False,
    )

    for report in (persisted_report, preview_report):
        assert report.status == "review_blocked"
        assert report.wrote_state is False
        assert report.review is not None
        assert report.review.status == "blocked"
        assert report.review.issues[0].issue_id == "PLAN-ROADMAP-002"


def test_revisionless_packet_updates_apply_to_current_plan_review(
    planning_repo: Path,
) -> None:
    """Planning-service packet reconstruction should honor revisionless metadata updates."""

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
            **_ready_pydex_intent_fields(),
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
            title="Bootstrap foundation",
            objective="Build the package foundation.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="$initialize",
            allowed_write_paths=["src/**"],
            forbidden_write_paths=[".pydex/current/**"],
            validation_commands=["uv run pytest", "uv run pyright", "uv run ruff check ."],
        ),
        WorkPacketUpdateRecord(
            timestamp=timestamp.replace(microsecond=1),
            record_type="work_packet_update",
            work_id="work-000-foundation-bootstrap",
            status="done",
            plan_revision=None,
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
            status="queued",
            title="Implement the planning engine",
            objective="Build the planning engine.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-000-foundation-bootstrap"],
            handoff_target="$develop",
            allowed_write_paths=["src/pydex/workflows/plan/**"],
            forbidden_write_paths=["src/pydex/orchestration/**"],
            validation_commands=["uv run pytest", "uv run pyright", "uv run ruff check ."],
        ),
        WorkPacketUpdateRecord(
            timestamp=timestamp.replace(microsecond=2),
            record_type="work_packet_update",
            work_id="work-040-planning-engine",
            status="ready",
            plan_revision=None,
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
            title="Review the planning engine",
            objective="Close the quality loop.",
            plan_revision="pydex-plan-r2",
            authoritative_packet=True,
            dependencies=["work-040-planning-engine"],
            handoff_target="$recursive-review-qa",
            allowed_write_paths=["docs/**", "tests/**"],
            forbidden_write_paths=["src/pydex/orchestration/**"],
            validation_commands=["uv run pytest", "uv run pyright", "uv run ruff check ."],
        ),
        WorkPacketUpdateRecord(
            timestamp=timestamp.replace(microsecond=3),
            record_type="work_packet_update",
            work_id="work-049-review-runtime",
            status="queued",
            plan_revision=None,
            validation_commands=[
                "uv run pytest",
                "uv run pyright",
                "uv run ruff check .",
                "uv run pip-audit .",
            ],
        ),
    ]
    progress = [
        record.model_copy(
            update={
                "intent_refs": ["intent-current"],
                "stop_conditions": ["Stop if the packet leaves the accepted PyDex roadmap."],
            }
        )
        if isinstance(record, WorkPacketRecord)
        else record
        for record in progress
    ]
    write_model_ledgers_atomically(
        [
            (runtime.layout.ledger_path("decision-log"), decisions),
            (runtime.layout.ledger_path("progress-ledger"), progress),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()

    report = PlanningService(planning_repo).review_current_plan()

    assert report.status == "ready"

