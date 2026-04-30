"""Planning service for durable intent capture, packet generation, and local hardening."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from pydex.evidence import ValidationEvidenceService
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    ProgressRecord,
    SessionRecord,
    StateSnapshot,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.review.plan.service import LocalSocraticPlanReviewer
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService
from pydex.workflows.plan import active_roadmap as _active_roadmap
from pydex.workflows.plan.intent import (
    blocking_questions,
    high_value_questions,
    intent_confidence,
    qa_scope_input,
)
from pydex.workflows.plan.models import (
    IntentContract,
    PlanDraftReport,
    PlanningProfile,
    PlanningRequest,
    PlanQuestion,
    PlanReviewIssue,
    PlanReviewReport,
    PlanShowReport,
    WorkPacketSummary,
)
from pydex.workflows.plan.profile_defaults import (
    PROFILE_PHILOSOPHY,
    PYTHON_ACCEPTED_DEFAULTS,
    assumed_final_output,
    default_success_criteria,
    followup_profile_setup_changed,
    profile_anti_goals,
    profile_explicit_out_of_scope,
    profile_imperatives,
)
from pydex.workflows.plan.readiness import (
    followup_setup_change_requested,
    qa_readiness_contract,
)

active_roadmap_compatibility_allows_intent = (
    _active_roadmap.active_roadmap_compatibility_allows_intent
)
active_roadmap_compatibility_metrics = _active_roadmap.active_roadmap_compatibility_metrics
active_roadmap_rebind_allows_intent = _active_roadmap.active_roadmap_rebind_allows_intent


class PlanningService:
    """Create and inspect durable planning artifacts for the active project."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        self.reviewer = LocalSocraticPlanReviewer()

    def draft_plan(
        self,
        request: PlanningRequest,
        *,
        accept_assumptions: bool,
        persist: bool,
    ) -> PlanDraftReport:
        """Build a planning draft, optionally persist it, and return a reviewable report."""

        self.runtime.ensure_layout()
        intent, questions = self._build_intent_contract(
            request,
            accept_assumptions=accept_assumptions,
        )
        material_questions = blocking_questions(intent, questions)
        if material_questions:
            return PlanDraftReport(
                status="needs_clarification",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                questions=material_questions,
                assumptions=intent.assumptions,
                intent=intent,
            )

        snapshot = self.runtime.derive_current_views()
        progress = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        current_packets = self._current_packets(progress, snapshot)
        reuses_active_plan = bool(current_packets)
        current_intent = self._latest_intent_contract(
            read_decision_ledger(self.runtime.layout.ledger_path("decision-log")),
            decision_id=snapshot.intent.decision_id,
            selected_revision=snapshot.plan.plan_revision,
            source_timestamp=snapshot.intent.source_timestamp,
        )
        if reuses_active_plan and current_intent is not None:
            intent = intent.model_copy(
                update={"accepted_defaults": list(current_intent.accepted_defaults)}
            )
        existing_plan_revision = snapshot.plan.plan_revision
        plan_revision = (
            existing_plan_revision
            if reuses_active_plan and existing_plan_revision is not None
            else _plan_revision()
        )
        packets = (
            current_packets
            if reuses_active_plan
            else self._generate_packets(
                intent=intent,
                profile=request.profile,
                plan_revision=plan_revision,
            )
        )
        if reuses_active_plan and current_intent is None:
            review = PlanReviewReport(
                status="blocked",
                plan_revision=plan_revision,
                score=5.5,
                confidence=0.92,
                verdict=(
                    "Drafting is blocked because the active roadmap has no replayable current "
                    "intent contract."
                ),
                issues=[
                    PlanReviewIssue(
                        issue_id="PLAN-ROADMAP-002",
                        severity="high",
                        title="Active roadmap is missing a replayable current intent",
                        rationale=(
                            "PyDex cannot safely rebind or preview changes against an active "
                            "packet-authoritative roadmap when the current accepted intent "
                            "cannot be replayed from canonical state."
                        ),
                        recommendation=(
                            "Repair the current intent contract for the active plan revision "
                            "before drafting against this roadmap."
                        ),
                        socratic_question=(
                            "Which accepted intent contract currently defines the outcome for "
                            "this active roadmap?"
                        ),
                        requires_user_decision=False,
                    )
                ],
            )
            return PlanDraftReport(
                status="review_blocked",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                plan_revision=plan_revision,
                questions=questions,
                assumptions=intent.assumptions,
                intent=intent,
                packets=[WorkPacketSummary.from_packet(packet) for packet in current_packets],
                review=review,
            )
        if (
            reuses_active_plan
            and current_intent is not None
            and not active_roadmap_rebind_allows_intent(current_intent, intent)
        ):
            review = PlanReviewReport(
                status="blocked",
                plan_revision=plan_revision,
                score=6.0,
                confidence=0.9,
                verdict=(
                    "Drafting is blocked because the active roadmap intent has unresolved "
                    "or materially different implementation decisions."
                ),
                issues=[
                    PlanReviewIssue(
                        issue_id="PLAN-ROADMAP-003",
                        severity="high",
                        title="Active roadmap intent cannot be safely rebound",
                        rationale=(
                            "Reusing the current packet set is only safe when the accepted "
                            "intent is already implementation-ready and the new request does "
                            "not change target users, workflows, evidence, recovery, "
                            "architecture, or autonomy boundaries."
                        ),
                        recommendation=(
                            "Create a follow-up plan revision or explicitly revise the packet "
                            "projection instead of rebinding the active roadmap."
                        ),
                        socratic_question=(
                            "Which accepted packet, journey, and evidence mapping proves the "
                            "new intent without changing the active roadmap?"
                        ),
                        requires_user_decision=True,
                    )
                ],
            )
            return PlanDraftReport(
                status="review_blocked",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                plan_revision=plan_revision,
                questions=questions,
                assumptions=intent.assumptions,
                intent=intent,
                packets=[WorkPacketSummary.from_packet(packet) for packet in current_packets],
                review=review,
            )
        if (
            reuses_active_plan
            and current_intent is not None
            and not active_roadmap_compatibility_allows_intent(
                intent,
                current_packets,
            )
        ):
            review = PlanReviewReport(
                status="blocked",
                plan_revision=plan_revision,
                score=6.0,
                confidence=0.9,
                verdict=(
                    "Drafting is blocked because the new request does not match the active "
                    "roadmap closely enough to rebind its intent safely."
                ),
                issues=[
                    PlanReviewIssue(
                        issue_id="PLAN-ROADMAP-001",
                        severity="high",
                        title="New intent is incompatible with the active roadmap",
                        rationale=(
                            "Persisting this draft would bind the current executable packet set "
                            "to a materially different outcome without proving that the roadmap "
                            "still matches the requested work."
                        ),
                        recommendation=(
                            "Revise the active roadmap explicitly instead of rebinding its "
                            "intent through the current packet projection."
                        ),
                        socratic_question=(
                            "What evidence shows that the current packet set still delivers the "
                            "new target outcome?"
                        ),
                        requires_user_decision=True,
                    )
                ],
            )
            return PlanDraftReport(
                status="review_blocked",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                plan_revision=plan_revision,
                questions=questions,
                assumptions=intent.assumptions,
                intent=intent,
                packets=[WorkPacketSummary.from_packet(packet) for packet in current_packets],
                review=review,
            )
        review_intent = (
            current_intent if reuses_active_plan and current_intent is not None else intent
        )
        review = self.reviewer.review(intent=review_intent, packets=packets)
        review.plan_revision = plan_revision
        if review.status != "ready":
            return PlanDraftReport(
                status="review_blocked",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                plan_revision=plan_revision,
                questions=[*questions, *review.clarification_questions],
                assumptions=intent.assumptions,
                intent=intent,
                packets=[WorkPacketSummary.from_packet(packet) for packet in packets],
                review=review,
            )

        decision_id = (
            f"dec-intent-contract-{plan_revision}-{_utc_now().strftime('%Y%m%dT%H%M%SZ').lower()}"
            if persist
            else None
        )
        next_ready_work_id = snapshot.work.next_ready_work_id if reuses_active_plan else (
            packets[0].work_id if packets else None
        )
        if persist:
            snapshot = self._persist_plan(
                plan_revision=plan_revision,
                decision_id=decision_id or f"dec-intent-contract-{plan_revision}",
                intent=intent,
                packets=packets,
                append_packet_projection=not reuses_active_plan,
                next_ready_work_id=next_ready_work_id,
            )
            next_ready_work_id = snapshot.work.next_ready_work_id

        return PlanDraftReport(
            status="drafted",
            project_root=str(self.runtime.layout.project_root),
            profile=request.profile,
            confidence=intent.confidence,
            wrote_state=persist,
            plan_revision=plan_revision,
            decision_id=decision_id,
            next_ready_work_id=next_ready_work_id,
            questions=questions,
            assumptions=intent.assumptions,
            intent=intent,
            packets=[WorkPacketSummary.from_packet(packet) for packet in packets],
            review=review,
        )

    def followup_plan(
        self,
        request: PlanningRequest,
        *,
        accept_assumptions: bool,
        persist: bool,
    ) -> PlanDraftReport:
        """Create a new follow-up plan revision without forcing initialize when fresh."""

        self.runtime.ensure_layout()
        intent, questions = self._build_intent_contract(
            request,
            accept_assumptions=accept_assumptions,
        )
        material_questions = blocking_questions(intent, questions)
        if material_questions:
            return PlanDraftReport(
                status="needs_clarification",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                questions=material_questions,
                assumptions=intent.assumptions,
                intent=intent,
            )

        snapshot = self.runtime.derive_current_views()
        plan_revision = _plan_revision()
        packets = self._generate_packets(
            intent=intent,
            profile=request.profile,
            plan_revision=plan_revision,
        )
        setup_reusable = _setup_evidence_reusable(
            self.runtime.layout.project_root,
            packets[0] if packets else None,
        )
        setup_change_requested = (
            followup_setup_change_requested(request)
            or followup_profile_setup_changed(snapshot.intent, request.profile)
        )
        if setup_reusable and not setup_change_requested and len(packets) >= 2:
            packets = [
                packets[1].model_copy(
                    update={
                        "dependencies": [],
                        "why_now": (
                            "Follow-up planning starts at development because setup evidence "
                            "is reusable and no setup/toolchain/config change was requested."
                        ),
                    }
                ),
                *packets[2:],
            ]
        review = self.reviewer.review(intent=intent, packets=packets)
        review.plan_revision = plan_revision
        if review.status != "ready":
            return PlanDraftReport(
                status="review_blocked",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                setup_required=setup_change_requested or not setup_reusable,
                reused_setup_evidence=setup_reusable,
                plan_revision=plan_revision,
                questions=[*questions, *review.clarification_questions],
                assumptions=intent.assumptions,
                intent=intent,
                packets=[WorkPacketSummary.from_packet(packet) for packet in packets],
                review=review,
            )

        decision_id = (
            f"dec-intent-contract-{plan_revision}-{_utc_now().strftime('%Y%m%dT%H%M%SZ').lower()}"
            if persist
            else None
        )
        next_ready_work_id = packets[0].work_id if packets else None
        if persist:
            snapshot = self._persist_plan(
                plan_revision=plan_revision,
                decision_id=decision_id or f"dec-intent-contract-{plan_revision}",
                intent=intent,
                packets=packets,
                append_packet_projection=True,
                next_ready_work_id=next_ready_work_id,
            )
            next_ready_work_id = snapshot.work.next_ready_work_id

        return PlanDraftReport(
            status="drafted",
            project_root=str(self.runtime.layout.project_root),
            profile=request.profile,
            confidence=intent.confidence,
            wrote_state=persist,
            setup_required=setup_change_requested or not setup_reusable,
            reused_setup_evidence=setup_reusable,
            plan_revision=plan_revision,
            decision_id=decision_id,
            next_ready_work_id=next_ready_work_id,
            questions=questions,
            assumptions=intent.assumptions,
            intent=intent,
            packets=[WorkPacketSummary.from_packet(packet) for packet in packets],
            review=review,
        )

    def review_current_plan(self):
        """Run the local Socratic review against the current canonical plan."""

        decisions = read_decision_ledger(self.runtime.layout.ledger_path("decision-log"))
        progress = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        snapshot = self.runtime.derive_current_views()
        current_packets = self._current_packets(progress, snapshot)
        if not current_packets:
            message = "No current executable work packets exist in canonical state."
            raise ValueError(message)
        intent = self._latest_intent_contract(
            decisions,
            decision_id=snapshot.intent.decision_id,
            selected_revision=snapshot.plan.plan_revision,
            source_timestamp=snapshot.intent.source_timestamp,
        )
        if intent is None:
            message = "No accepted intent contract exists in canonical state."
            raise ValueError(message)
        report = self.reviewer.review(intent=intent, packets=current_packets)
        report.plan_revision = snapshot.plan.plan_revision
        return report

    def show_current_plan(self) -> PlanShowReport:
        """Return the latest accepted intent summary plus current packet ordering."""

        snapshot = self.runtime.derive_current_views()
        blocker_summaries = [blocker.summary for blocker in snapshot.blockers.blockers]
        return PlanShowReport(
            project_root=str(self.runtime.layout.project_root),
            generated_at=snapshot.plan.generated_at,
            plan_revision=snapshot.plan.plan_revision,
            next_ready_work_id=snapshot.work.next_ready_work_id,
            target_outcome=snapshot.intent.target_outcome,
            desired_final_output=snapshot.intent.desired_final_output,
            purpose=snapshot.intent.purpose,
            target_users=snapshot.intent.target_users,
            primary_workflows=snapshot.intent.primary_workflows,
            failure_modes=snapshot.intent.failure_modes,
            validation_expectations=snapshot.intent.validation_expectations,
            architecture_assumptions=snapshot.intent.architecture_assumptions,
            autonomy_boundaries=snapshot.intent.autonomy_boundaries,
            qa_scope_input=snapshot.intent.qa_scope_input,
            material_open_questions=snapshot.intent.material_open_questions,
            readiness_posture=cast(Any, snapshot.intent.readiness_posture),
            accepted_defaults=snapshot.intent.accepted_defaults,
            open_questions=snapshot.intent.open_questions,
            assumptions=snapshot.intent.assumptions,
            packets=[
                WorkPacketSummary(
                    work_id=packet.work_id,
                    title=packet.title,
                    handoff_target=packet.handoff_target,
                    status=packet.status,
                    dependencies=packet.dependencies,
                )
                for packet in snapshot.plan.packets
            ],
            blocker_summaries=blocker_summaries,
        )

    def _build_intent_contract(
        self,
        request: PlanningRequest,
        *,
        accept_assumptions: bool,
    ) -> tuple[IntentContract, list[PlanQuestion]]:
        questions = high_value_questions(request)
        assumptions: list[str] = []
        target_outcome = request.target_outcome or request.request.strip()
        desired_final_output = request.desired_final_output
        purpose = request.purpose
        success_criteria = list(request.success_criteria)
        user_goal = request.user_goal or target_outcome
        target_users = list(request.target_users)
        primary_workflows = list(request.primary_workflows)
        failure_modes = list(request.failure_modes)
        validation_expectations = list(request.validation_expectations)
        architecture_assumptions = list(request.architecture_assumptions)
        autonomy_boundaries = list(request.autonomy_boundaries)
        material_questions = [question for question in questions if question.blocks_execution]
        readiness_posture = (
            "prototype_only"
            if request.prototype
            else ("needs_clarification" if material_questions else "ready")
        )

        if accept_assumptions and (not material_questions or request.prototype):
            if desired_final_output is None:
                desired_final_output = assumed_final_output(request.profile)
                assumptions.append(
                    "Assumed the desired final output from the selected profile because no "
                    "explicit artifact shape was supplied."
                )
            if purpose is None:
                purpose = (
                    "Deliver the requested Python solution with a durable, reviewable "
                    "implementation path."
                )
                assumptions.append(
                    "Assumed a delivery-first purpose because no explicit operational "
                    "reason was supplied."
                )
            if not success_criteria:
                success_criteria = default_success_criteria(request.profile)
                assumptions.append(
                    "Assumed the default success criteria for the selected Python profile."
                )
        elif accept_assumptions and material_questions:
            assumptions.append(
                "Did not apply assumed answers for material ambiguity; user clarification is "
                "required before production-grade work can start."
            )
        if request.prototype and material_questions:
            assumptions.append(
                "Prototype-only planning may proceed with unresolved material questions, but "
                "the result cannot be labeled QA-ready, release-ready, customer-ready, or "
                "production-ready until those questions are resolved."
            )

        quality_bar = (
            request.quality_bar or "Accurate, maintainable Python code with a strong local harness."
        )
        imperatives = request.imperatives or profile_imperatives(request.profile)
        anti_goals = request.anti_goals or profile_anti_goals(request.profile)
        acceptable_tradeoffs = request.acceptable_tradeoffs or [
            "Prefer explicit, testable Python code over overly clever abstractions."
        ]
        unacceptable_tradeoffs = request.unacceptable_tradeoffs or [
            "Do not sacrifice correctness or reviewability for speed.",
            "Do not widen scope into unrelated product features.",
        ]
        scope_constraints = request.scope_constraints or [
            "Keep the implementation Python-first and project-scoped.",
        ]
        explicit_out_of_scope = request.explicit_out_of_scope or profile_explicit_out_of_scope(
            request.profile
        )
        solution_philosophy = PROFILE_PHILOSOPHY[request.profile]
        open_questions = list(request.open_questions)
        material_open_questions = [question.question for question in material_questions]
        if questions and (accept_assumptions or request.prototype):
            open_questions.extend(question.question for question in questions)

        confidence = intent_confidence(
            target_outcome=target_outcome,
            desired_final_output=desired_final_output,
            purpose=purpose,
            success_criteria=success_criteria,
            target_users=target_users,
            primary_workflows=primary_workflows,
            failure_modes=failure_modes,
            validation_expectations=validation_expectations,
            architecture_assumptions=architecture_assumptions,
            autonomy_boundaries=autonomy_boundaries,
            questions=questions,
            readiness_posture=cast(Any, readiness_posture),
        )
        qa_scope_value = qa_scope_input(
            problem_statement=request.problem_statement or request.request.strip(),
            desired_final_output=desired_final_output or "",
            imperatives=imperatives,
            success_criteria=success_criteria,
            target_users=target_users,
            primary_workflows=primary_workflows,
            failure_modes=failure_modes,
            validation_expectations=validation_expectations,
            explicit_out_of_scope=explicit_out_of_scope,
        )
        return (
            IntentContract(
                intent_id="intent-current",
                problem_statement=request.problem_statement or request.request.strip(),
                target_outcome=target_outcome,
                desired_final_output=desired_final_output or "",
                purpose=purpose or "",
                user_goal=user_goal,
                solution_philosophy=solution_philosophy,
                imperatives=imperatives,
                anti_goals=anti_goals,
                success_criteria=success_criteria,
                quality_bar=quality_bar,
                target_users=target_users,
                primary_workflows=primary_workflows,
                failure_modes=failure_modes,
                validation_expectations=validation_expectations,
                architecture_assumptions=architecture_assumptions,
                autonomy_boundaries=autonomy_boundaries,
                acceptable_tradeoffs=acceptable_tradeoffs,
                unacceptable_tradeoffs=unacceptable_tradeoffs,
                scope_constraints=scope_constraints,
                explicit_out_of_scope=explicit_out_of_scope,
                qa_scope_input=qa_scope_value,
                accepted_defaults=PYTHON_ACCEPTED_DEFAULTS,
                open_questions=open_questions,
                material_open_questions=material_open_questions,
                readiness_posture=cast(Any, readiness_posture),
                assumptions=assumptions,
                confidence=confidence,
            ),
            questions,
        )

    def _generate_packets(
        self,
        *,
        intent: IntentContract,
        profile: PlanningProfile,
        plan_revision: str,
    ) -> list[WorkPacketRecord]:
        package_name = _project_name(self.runtime.layout.project_root)
        timestamp = _utc_now()
        baseline_validation = [
            "uv run pytest --cov=src --cov-report=term-missing --cov-fail-under=95",
            "uv run pyright",
            "uv run ruff check .",
            "uv run pip-audit .",
            "uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json",
        ]
        initialize_packet = WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-010-initialize-project",
            status="queued",
            title="Initialize the Python project baseline",
            objective=(
                "Turn the approved plan into a runnable Python baseline with a local harness."
            ),
            plan_revision=plan_revision,
            authoritative_packet=True,
            dependencies=[],
            handoff_target="pydex initialize",
            why_now=(
                "Initialization must prove the environment and harness before development starts."
            ),
            deliverables=[
                "Configured `uv` workflow and local `.venv`",
                "Typed settings and logging config",
                "Baseline package layout and test harness",
            ],
            acceptance_criteria=[
                "The repo has a runnable Python baseline with config and logging surfaces.",
                "The local harness can execute tests, typecheck, lint, and dependency audit.",
                "Initialization fails loudly if the environment is blocked.",
            ],
            allowed_write_paths=[
                "pyproject.toml",
                ".python-version",
                ".gitignore",
                "README.md",
                "AGENTS.md",
                "config/**",
                "src/**",
                "tests/**",
            ],
            forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
            validation_commands=baseline_validation,
            branch_policy="stay on the current branch unless initialization is explicitly isolated",
            worktree_policy="recommended",
            parallel_safe=False,
            parallelization_rationale=(
                "Initialization touches shared repo and harness contracts and should stay serial."
            ),
            worker_count_limit=1,
            merge_priority="high",
            integration_strategy="merge",
            stop_conditions=[
                "Stop if initialization would write outside the planned repo boundary.",
                "Stop if the toolchain or harness cannot be made runnable safely.",
            ],
            escalation_questions=[],
            supported_imperatives=intent.imperatives,
            intent_refs=[intent.intent_id],
            done_evidence=[
                "A runnable Python baseline exists.",
                "The baseline harness passes or is explicitly blocked with cause.",
            ],
        )
        build_packet = _implementation_packet(
            profile=profile,
            package_name=package_name,
            timestamp=timestamp,
            plan_revision=plan_revision,
            intent=intent,
            baseline_validation=baseline_validation,
        )
        harden_packet = WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id=f"work-030-review-and-harden-{profile}",
            status="queued",
            title="Harden tests, docs, and review readiness",
            objective="Strengthen the implementation until it is ready for explicit review.",
            plan_revision=plan_revision,
            authoritative_packet=True,
            dependencies=[build_packet.work_id],
            handoff_target="pydex review",
            why_now="The final packet should make quality and handoff explicit instead of implied.",
            deliverables=[
                "Final test coverage and validation evidence",
                "Updated README and relevant examples",
                "Review-ready package state",
            ],
            acceptance_criteria=[
                "Behavior changes are reflected in README or examples.",
                "The strongest local harness passes before review starts.",
                "The implementation is ready for explicit review and sign-off.",
            ],
            allowed_write_paths=[
                "README.md",
                "docs/**",
                "examples/**",
                "src/**",
                "tests/**",
                "config/**",
            ],
            forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
            validation_commands=baseline_validation,
            branch_policy="stay serial until the review-ready artifact is complete",
            worktree_policy="recommended",
            parallel_safe=False,
            parallelization_rationale=(
                "The hardening pass closes the same artifact set that review will judge."
            ),
            worker_count_limit=1,
            merge_priority="high",
            integration_strategy="merge",
            stop_conditions=[
                "Stop if the strongest local harness still fails for a real code issue.",
                "Stop if review readiness would require widening scope beyond the accepted intent.",
            ],
            escalation_questions=[],
            supported_imperatives=intent.imperatives,
            intent_refs=[intent.intent_id],
            done_evidence=[
                "Repo-wide validation is green.",
                "README or examples reflect the delivered behavior.",
            ],
            readiness_contract=qa_readiness_contract(
                profile=profile,
                baseline_validation=baseline_validation,
            ),
        )
        return [initialize_packet, build_packet, harden_packet]

    def _persist_plan(
        self,
        *,
        plan_revision: str,
        decision_id: str,
        intent: IntentContract,
        packets: list[WorkPacketRecord],
        append_packet_projection: bool,
        next_ready_work_id: str | None,
    ) -> StateSnapshot:
        decision_ledger = read_decision_ledger(self.runtime.layout.ledger_path("decision-log"))
        progress_ledger = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        session_ledger = read_session_ledger(self.runtime.layout.ledger_path("session-ledger"))
        timestamp = _utc_now()
        session_id = f"sess-{timestamp.strftime('%Y%m%dT%H%M%SZ').lower()}-plan"
        next_packet = packets[0] if packets else None
        next_handoff_target = next_packet.handoff_target if next_packet is not None else None
        if not append_packet_projection and next_ready_work_id is not None:
            current_snapshot = self.runtime.derive_current_views()
            current_packet_map = {
                packet.work_id: packet for packet in current_snapshot.plan.packets
            }
            current_packet = current_packet_map.get(next_ready_work_id)
            if current_packet is not None:
                next_handoff_target = current_packet.handoff_target
        decision_ledger.append(
            DecisionRecord(
                timestamp=timestamp,
                decision_id=decision_id,
                status="accepted",
                kind="intent_contract",
                plan_revision=plan_revision,
                intent_id=intent.intent_id,
                summary=f"Accepted planning intent for {plan_revision}.",
                target_outcome=intent.target_outcome,
                desired_final_output=intent.desired_final_output,
                purpose=intent.purpose,
                user_goal=intent.user_goal,
                solution_philosophy=intent.solution_philosophy,
                imperatives=intent.imperatives,
                anti_goals=intent.anti_goals,
                success_criteria=intent.success_criteria,
                quality_bar=intent.quality_bar,
                target_users=intent.target_users,
                primary_workflows=intent.primary_workflows,
                failure_modes=intent.failure_modes,
                validation_expectations=intent.validation_expectations,
                architecture_assumptions=intent.architecture_assumptions,
                autonomy_boundaries=intent.autonomy_boundaries,
                acceptable_tradeoffs=intent.acceptable_tradeoffs,
                unacceptable_tradeoffs=intent.unacceptable_tradeoffs,
                scope_constraints=intent.scope_constraints,
                explicit_out_of_scope=intent.explicit_out_of_scope,
                qa_scope_input=intent.qa_scope_input,
                accepted_defaults=intent.accepted_defaults,
                open_questions=intent.open_questions,
                material_open_questions=intent.material_open_questions,
                readiness_posture=intent.readiness_posture,
                assumptions=intent.assumptions,
                confidence=intent.confidence,
                problem_statement=intent.problem_statement,
            )
        )
        progress_ledger.append(
            PlanRevisionRecord(
                timestamp=timestamp,
                record_type="plan_revision",
                plan_revision=plan_revision,
                status="accepted",
                summary=f"Accepted planning revision {plan_revision}.",
                authoritative_projection=(
                    "pydex plan draft"
                    if append_packet_projection
                    else "pydex plan draft intent rebind"
                ),
            )
        )
        if append_packet_projection:
            progress_ledger.extend(cast(list[ProgressRecord], packets))
            if next_packet is not None:
                progress_ledger.append(
                    WorkStatusRecord(
                        timestamp=timestamp,
                        record_type="work_status",
                        work_id=next_packet.work_id,
                        status="queued",
                        summary=(
                            "Planning accepted; the next dependency-ready step is "
                            f"{next_packet.handoff_target}."
                        ),
                        plan_revision=plan_revision,
                        actor="pydex",
                        validation_state="planned",
                        next_step=f"Run {next_packet.handoff_target}.",
                    )
                )
        session_ledger.extend(
            [
                SessionRecord(
                    timestamp=timestamp,
                    session_id=session_id,
                    event="session_start",
                    mode="plan",
                    status="in_progress",
                    summary="Started a planning run from the packaged PyDex planning engine.",
                    objective=intent.target_outcome,
                    cwd=str(self.runtime.layout.project_root),
                    next_step="Generate a durable intent contract and executable packets.",
                ),
                SessionRecord(
                    timestamp=timestamp,
                    session_id=session_id,
                    event="checkpoint",
                    mode="plan",
                    status="plan_drafted",
                    summary=(
                        f"Accepted planning intent for {plan_revision}"
                        + (
                            f" with {len(packets)} executable packets."
                            if append_packet_projection
                            else " without replacing the active executable packet set."
                        )
                    ),
                    next_step=(
                        f"Next ready packet: {next_ready_work_id}."
                        if next_ready_work_id is not None
                        else "Review the updated planning intent."
                    ),
                ),
                SessionRecord(
                    timestamp=timestamp,
                    session_id=session_id,
                    event="session_end",
                    mode="plan",
                    status="completed",
                    summary="Planning run completed and canonical state was refreshed.",
                    next_step=(
                        f"Run {next_handoff_target}."
                        if next_handoff_target is not None
                        else "Inspect the canonical plan state."
                    ),
                ),
            ]
        )
        write_model_ledgers_atomically(
            [
                (self.runtime.layout.ledger_path("decision-log"), decision_ledger),
                (self.runtime.layout.ledger_path("progress-ledger"), progress_ledger),
                (self.runtime.layout.ledger_path("session-ledger"), session_ledger),
            ]
        )
        return self.runtime.write_current_views()

    def _current_packets(
        self,
        progress: list[ProgressRecord],
        snapshot: StateSnapshot,
    ) -> list[WorkPacketRecord]:
        packet_order = snapshot.plan.packet_order
        if not packet_order:
            return []
        selected_revision = snapshot.plan.plan_revision
        latest_updates_by_work_id = {
            record.work_id: record
            for record in self._latest_packet_updates(
                progress,
                packet_order,
                selected_revision,
            ).values()
        }
        latest_packet_by_work_id: dict[str, WorkPacketRecord] = {}
        for record in progress:
            if not isinstance(record, WorkPacketRecord):
                continue
            if record.work_id not in packet_order:
                continue
            if selected_revision is not None and record.plan_revision != selected_revision:
                continue
            latest_packet_by_work_id[record.work_id] = record
        current_packet_views = {packet.work_id: packet for packet in snapshot.plan.packets}
        packet_map = {
            work_id: self._apply_packet_update(
                latest_packet_by_work_id[work_id],
                latest_updates_by_work_id.get(work_id),
                current_packet_views.get(work_id),
            )
            for work_id in packet_order
            if work_id in latest_packet_by_work_id
        }
        return [packet_map[work_id] for work_id in packet_order if work_id in packet_map]

    def _latest_packet_updates(
        self,
        progress: list[ProgressRecord],
        packet_order: list[str],
        selected_revision: str | None,
    ) -> dict[str, WorkPacketUpdateRecord]:
        latest_updates: dict[str, WorkPacketUpdateRecord] = {}
        latest_priorities: dict[str, int] = {}
        for record in progress:
            if not isinstance(record, WorkPacketUpdateRecord):
                continue
            if record.work_id not in packet_order:
                continue
            priority = _packet_update_priority(record.plan_revision, selected_revision)
            if priority == 0:
                continue
            current_priority = latest_priorities.get(record.work_id, -1)
            if priority < current_priority:
                continue
            latest_updates[record.work_id] = record
            latest_priorities[record.work_id] = priority
        return latest_updates

    def _apply_packet_update(
        self,
        packet: WorkPacketRecord,
        update: WorkPacketUpdateRecord | None,
        current_packet_view: object | None = None,
    ) -> WorkPacketRecord:
        """Overlay mutable packet metadata from the latest append-only packet update."""

        packet_updates: dict[str, object] = {}
        if current_packet_view is not None:
            status = getattr(current_packet_view, "status", None)
            title = getattr(current_packet_view, "title", None)
            if isinstance(status, str):
                packet_updates["status"] = status
            if isinstance(title, str):
                packet_updates["title"] = title
        if update is None:
            return packet if not packet_updates else packet.model_copy(update=packet_updates)
        if update.title is not None:
            packet_updates["title"] = update.title
        if update.why_now is not None:
            packet_updates["why_now"] = update.why_now
        if update.allowed_write_paths:
            packet_updates["allowed_write_paths"] = update.allowed_write_paths
        if update.forbidden_write_paths:
            packet_updates["forbidden_write_paths"] = update.forbidden_write_paths
        if update.validation_commands:
            packet_updates["validation_commands"] = update.validation_commands
        if update.readiness_contract is not None:
            packet_updates["readiness_contract"] = update.readiness_contract
        if not packet_updates:
            return packet
        return packet.model_copy(update=packet_updates)

    def _latest_intent_contract(
        self,
        decisions: list[DecisionRecord],
        *,
        decision_id: str | None = None,
        selected_revision: str | None = None,
        source_timestamp: datetime | None = None,
    ) -> IntentContract | None:
        accepted = [
            decision
            for decision in decisions
            if decision.kind == "intent_contract" and decision.status == "accepted"
        ]
        if not accepted:
            return None
        latest = None
        if decision_id is not None:
            candidate = next(
                (
                    decision
                    for decision in reversed(accepted)
                    if decision.decision_id == decision_id
                ),
                None,
            )
            if candidate is not None and _intent_matches_anchor(
                candidate,
                selected_revision=selected_revision,
                source_timestamp=source_timestamp,
            ):
                latest = candidate
        if latest is None and selected_revision is not None and source_timestamp is not None:
            latest = next(
                (
                    decision
                    for decision in reversed(accepted)
                    if decision.plan_revision == selected_revision
                    and decision.timestamp <= source_timestamp
                ),
                None,
            )
        if latest is None and selected_revision is not None:
            latest = next(
                (
                    decision
                    for decision in reversed(accepted)
                    if decision.plan_revision == selected_revision
                ),
                None,
            )
        if latest is None and source_timestamp is not None:
            latest = next(
                (
                    decision
                    for decision in reversed(accepted)
                    if decision.timestamp <= source_timestamp
                ),
                None,
            )
        if latest is None:
            latest = accepted[-1]
        readiness_posture = _safe_readiness_posture(latest.readiness_posture)
        if (
            readiness_posture == "ready"
            and "material_open_questions" not in latest.model_fields_set
        ):
            readiness_posture = "needs_clarification"
        return IntentContract(
            intent_id=latest.intent_id or "intent-current",
            problem_statement=latest.problem_statement or latest.summary or "",
            target_outcome=latest.target_outcome or "",
            desired_final_output=latest.desired_final_output or "",
            purpose=latest.purpose or "",
            user_goal=latest.user_goal or latest.target_outcome or "",
            solution_philosophy=latest.solution_philosophy,
            imperatives=latest.imperatives,
            anti_goals=latest.anti_goals,
            success_criteria=latest.success_criteria,
            quality_bar=latest.quality_bar or "",
            target_users=latest.target_users,
            primary_workflows=latest.primary_workflows,
            failure_modes=latest.failure_modes,
            validation_expectations=latest.validation_expectations,
            architecture_assumptions=latest.architecture_assumptions,
            autonomy_boundaries=latest.autonomy_boundaries,
            acceptable_tradeoffs=latest.acceptable_tradeoffs,
            unacceptable_tradeoffs=latest.unacceptable_tradeoffs,
            scope_constraints=latest.scope_constraints,
            explicit_out_of_scope=latest.explicit_out_of_scope,
            qa_scope_input=latest.qa_scope_input or "",
            accepted_defaults=latest.accepted_defaults,
            open_questions=latest.open_questions,
            material_open_questions=latest.material_open_questions,
            readiness_posture=cast(Any, readiness_posture),
            assumptions=latest.assumptions,
            confidence=latest.confidence or 0.0,
        )


def _intent_matches_anchor(
    decision: DecisionRecord,
    *,
    selected_revision: str | None,
    source_timestamp: datetime | None,
) -> bool:
    """Return whether an accepted intent agrees with the replay anchor."""

    if selected_revision is not None and decision.plan_revision != selected_revision:
        return False
    if source_timestamp is not None and decision.timestamp > source_timestamp:
        return False
    return True


def _safe_readiness_posture(value: str | None) -> str:
    """Normalize persisted intent posture with fail-closed compatibility."""

    if value in {"ready", "needs_clarification", "prototype_only"}:
        return value
    return "needs_clarification"


def _implementation_packet(
    *,
    profile: PlanningProfile,
    package_name: str,
    timestamp: datetime,
    plan_revision: str,
    intent: IntentContract,
    baseline_validation: list[str],
) -> WorkPacketRecord:
    if profile == "cli":
        return WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-020-build-cli-surface",
            status="queued",
            title="Implement the core CLI workflow",
            objective="Build the Typer-driven CLI behavior that satisfies the accepted intent.",
            plan_revision=plan_revision,
            authoritative_packet=True,
            dependencies=["work-010-initialize-project"],
            handoff_target="pydex develop",
            why_now="The main CLI behavior is the highest-value deliverable after initialization.",
            deliverables=[
                "Command surface under `src/`",
                "Tests for the core CLI path",
                "Config, logging, and example usage aligned to the CLI behavior",
            ],
            acceptance_criteria=[
                "The requested CLI behavior exists and is testable.",
                "Typer remains the CLI framework unless a stronger reason is recorded later.",
                "The CLI behavior respects the accepted scope and output shape.",
            ],
            allowed_write_paths=[
                f"src/{package_name}/**",
                "src/**",
                "tests/**",
                "config/**",
                "README.md",
                "examples/**",
            ],
            forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
            validation_commands=baseline_validation,
            branch_policy=(
                "stay on the current branch unless the implementation becomes branch-sized"
            ),
            worktree_policy="recommended",
            parallel_safe=False,
            parallelization_rationale=(
                "The core CLI behavior defines the main product semantics and should stay serial."
            ),
            worker_count_limit=1,
            merge_priority="high",
            integration_strategy="merge",
            stop_conditions=[
                "Stop if implementation needs to widen into a different product surface.",
                "Stop if the CLI behavior would violate the accepted final output shape.",
            ],
            escalation_questions=[],
            supported_imperatives=intent.imperatives,
            intent_refs=[intent.intent_id],
            done_evidence=[
                "The CLI behavior is implemented and covered by tests.",
                "Repo-wide validation remains green.",
            ],
        )
    if profile == "api":
        return WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-020-build-api-surface",
            status="queued",
            title="Implement the FastAPI service surface",
            objective=(
                "Build the core API behavior with typed boundaries and explicit async design."
            ),
            plan_revision=plan_revision,
            authoritative_packet=True,
            dependencies=["work-010-initialize-project"],
            handoff_target="pydex develop",
            why_now="The main API behavior is the highest-value deliverable after initialization.",
            deliverables=[
                "FastAPI application surface",
                "Typed request and response boundaries",
                "Async-safe handlers and tests",
            ],
            acceptance_criteria=[
                "FastAPI is the API framework for the first release path.",
                "Async behavior is explicit for IO-heavy surfaces.",
                "Config, logging, and tests cover the main API path.",
            ],
            allowed_write_paths=["src/**", "tests/**", "config/**", "README.md", "examples/**"],
            forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
            validation_commands=baseline_validation,
            branch_policy=(
                "stay on the current branch unless the implementation becomes branch-sized"
            ),
            worktree_policy="recommended",
            parallel_safe=False,
            parallelization_rationale=(
                "The core API behavior defines the main service semantics and should stay serial."
            ),
            worker_count_limit=1,
            merge_priority="high",
            integration_strategy="merge",
            stop_conditions=[
                "Stop if the implementation drifts away from FastAPI or explicit async "
                "design without approval.",
                "Stop if the API surface would violate the accepted final output shape.",
            ],
            escalation_questions=[],
            supported_imperatives=intent.imperatives,
            intent_refs=[intent.intent_id],
            done_evidence=[
                "The FastAPI surface is implemented and covered by tests.",
                "Repo-wide validation remains green.",
            ],
        )
    if profile == "data":
        return WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-020-build-data-pipeline",
            status="queued",
            title="Implement the core data and SQL workflow",
            objective=(
                "Build the requested data workflow with explicit SQL and reproducible execution."
            ),
            plan_revision=plan_revision,
            authoritative_packet=True,
            dependencies=["work-010-initialize-project"],
            handoff_target="pydex develop",
            why_now="The main data workflow is the highest-value deliverable after initialization.",
            deliverables=[
                "Core pipeline logic",
                "Parameterized SQL under `sql/`",
                "Tests for pipeline behavior",
            ],
            acceptance_criteria=[
                "Raw parameterized SQL is used where query logic exists.",
                "The data workflow is reproducible and testable.",
                "Config, logging, and docs cover the main pipeline behavior.",
            ],
            allowed_write_paths=[
                "src/**",
                "tests/**",
                "config/**",
                "sql/**",
                "README.md",
                "examples/**",
            ],
            forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
            validation_commands=baseline_validation,
            branch_policy=(
                "stay on the current branch unless the implementation becomes branch-sized"
            ),
            worktree_policy="recommended",
            parallel_safe=False,
            parallelization_rationale=(
                "The core data workflow defines the main behavior and should stay serial."
            ),
            worker_count_limit=1,
            merge_priority="high",
            integration_strategy="merge",
            stop_conditions=[
                "Stop if the implementation drifts into ORM-driven patterns without approval.",
                "Stop if the pipeline behavior would violate the accepted final output shape.",
            ],
            escalation_questions=[],
            supported_imperatives=intent.imperatives,
            intent_refs=[intent.intent_id],
            done_evidence=[
                "The data workflow is implemented and covered by tests.",
                "Repo-wide validation remains green.",
            ],
        )
    return WorkPacketRecord(
        timestamp=timestamp,
        record_type="work_packet",
        work_id="work-020-build-ml-workflow",
        status="queued",
        title="Implement the core ML workflow",
        objective=(
            "Build the requested ML workflow with reproducible training or inference boundaries."
        ),
        plan_revision=plan_revision,
        authoritative_packet=True,
        dependencies=["work-010-initialize-project"],
        handoff_target="pydex develop",
        why_now="The main ML behavior is the highest-value deliverable after initialization.",
        deliverables=[
            "Core ML workflow",
            "Evaluation or inference tests",
            "Config and docs for the workflow",
        ],
        acceptance_criteria=[
            "The workflow keeps training or inference behavior explicit and testable.",
            "PyTorch and PyTorch Lightning remain the default path for neural-net surfaces.",
            "Config, logging, and validation cover the main workflow path.",
        ],
        allowed_write_paths=["src/**", "tests/**", "config/**", "README.md", "examples/**"],
        forbidden_write_paths=[".pydex/state/**", ".codex-memory/**"],
        validation_commands=baseline_validation,
        branch_policy=("stay on the current branch unless the implementation becomes branch-sized"),
        worktree_policy="recommended",
        parallel_safe=False,
        parallelization_rationale=(
            "The core ML workflow defines the main behavior and should stay serial."
        ),
        worker_count_limit=1,
        merge_priority="high",
        integration_strategy="merge",
        stop_conditions=[
            "Stop if the implementation drifts away from the accepted evaluation or "
            "delivery shape.",
            "Stop if the ML workflow would require unplanned infrastructure or data scope.",
        ],
        escalation_questions=[],
        supported_imperatives=intent.imperatives,
        intent_refs=[intent.intent_id],
        done_evidence=[
            "The ML workflow is implemented and covered by tests.",
            "Repo-wide validation remains green.",
        ],
    )


def _packet_update_priority(record_revision: str | None, selected_revision: str | None) -> int:
    if selected_revision is None:
        return 1
    if record_revision == selected_revision:
        return 2
    if record_revision is None:
        return 1
    return 0


def _plan_revision() -> str:
    return "plan-" + _utc_now().strftime("%Y%m%dT%H%M%SZ").lower()


def _project_name(project_root: Path) -> str:
    pyproject_path = project_root / "pyproject.toml"
    if not pyproject_path.is_file():
        return "app"
    try:
        import tomllib

        loaded = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        project_data = loaded.get("project")
        if isinstance(project_data, dict):
            name = cast(dict[str, Any], project_data).get("name")
            if isinstance(name, str) and name:
                return name.replace("-", "_")
    except OSError, ValueError:
        return "app"
    return "app"


def _setup_evidence_reusable(
    project_root: Path,
    initialize_packet: WorkPacketRecord | None,
) -> bool:
    """Return whether existing validation evidence can stand in for setup."""

    if initialize_packet is None:
        return False
    posture = ValidationEvidenceService(project_root).posture_for_packets([initialize_packet])
    return posture.evidence_ready and posture.reusable_evidence > 0


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)
