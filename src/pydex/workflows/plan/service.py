"""Planning service for durable intent capture, packet generation, and local hardening."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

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

_PYTHON_ACCEPTED_DEFAULTS = [
    "Use `uv` with a repo-local `.venv/`.",
    "Keep tool configuration in `pyproject.toml` and runtime config in `config/*.yaml`.",
    "Use Pyright, pytest with greater-than-95-percent coverage, Ruff, `pip-audit`, and PyPlexity.",
    "Prefer Typer for CLIs and FastAPI for APIs.",
    "Keep raw parameterized SQL in `sql/*.sql` and avoid ORM defaults.",
]
_ACTIVE_ROADMAP_COMPATIBILITY_SHARED_TOKEN_MIN = 3
_ACTIVE_ROADMAP_COMPATIBILITY_JACCARD_MIN = 0.06
_PROFILE_PHILOSOPHY: dict[PlanningProfile, list[str]] = {
    "cli": [
        "Optimize for accurate code first.",
        "Prefer a small reusable Python CLI over a larger mixed-purpose repo.",
        "Keep the operator surface explicit and project-scoped.",
    ],
    "api": [
        "Optimize for accurate code first.",
        "Use FastAPI with explicit async design and typed boundaries.",
        "Keep operational concerns visible in config, logging, and validation.",
    ],
    "data": [
        "Optimize for accurate code first.",
        "Prefer explicit SQL and reproducible pipeline steps over hidden ORM behavior.",
        "Keep metrics, assumptions, and failure states inspectable.",
    ],
    "ml": [
        "Optimize for accurate code first.",
        "Prefer reproducible training and evaluation over fast but opaque iteration.",
        "Keep model, data, and evaluation boundaries explicit.",
    ],
}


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
        if questions and not accept_assumptions:
            return PlanDraftReport(
                status="needs_clarification",
                project_root=str(self.runtime.layout.project_root),
                profile=request.profile,
                confidence=intent.confidence,
                wrote_state=False,
                questions=questions,
                assumptions=[],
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
        review = self.reviewer.review(intent=intent, packets=packets)
        review.plan_revision = plan_revision
        if review.status != "ready":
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
        questions = _high_value_questions(request)
        assumptions: list[str] = []
        target_outcome = request.target_outcome or request.request.strip()
        desired_final_output = request.desired_final_output
        purpose = request.purpose
        success_criteria = list(request.success_criteria)
        user_goal = request.user_goal or target_outcome

        if accept_assumptions:
            if desired_final_output is None:
                desired_final_output = _assumed_final_output(request.profile)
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
                success_criteria = _default_success_criteria(request.profile)
                assumptions.append(
                    "Assumed the default success criteria for the selected Python profile."
                )

        quality_bar = (
            request.quality_bar or "Accurate, maintainable Python code with a strong local harness."
        )
        imperatives = request.imperatives or _profile_imperatives(request.profile)
        anti_goals = request.anti_goals or _profile_anti_goals(request.profile)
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
        explicit_out_of_scope = request.explicit_out_of_scope or _profile_explicit_out_of_scope(
            request.profile
        )
        solution_philosophy = _PROFILE_PHILOSOPHY[request.profile]
        open_questions = list(request.open_questions)
        if questions and accept_assumptions:
            open_questions.extend(question.question for question in questions)

        confidence = _intent_confidence(
            target_outcome=target_outcome,
            desired_final_output=desired_final_output,
            purpose=purpose,
            success_criteria=success_criteria,
            questions=questions,
            accept_assumptions=accept_assumptions,
        )
        qa_scope_input = _qa_scope_input(
            problem_statement=request.problem_statement or request.request.strip(),
            desired_final_output=desired_final_output or "",
            imperatives=imperatives,
            success_criteria=success_criteria,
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
                acceptable_tradeoffs=acceptable_tradeoffs,
                unacceptable_tradeoffs=unacceptable_tradeoffs,
                scope_constraints=scope_constraints,
                explicit_out_of_scope=explicit_out_of_scope,
                qa_scope_input=qa_scope_input,
                accepted_defaults=_PYTHON_ACCEPTED_DEFAULTS,
                open_questions=open_questions,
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
                acceptable_tradeoffs=intent.acceptable_tradeoffs,
                unacceptable_tradeoffs=intent.unacceptable_tradeoffs,
                scope_constraints=intent.scope_constraints,
                explicit_out_of_scope=intent.explicit_out_of_scope,
                qa_scope_input=intent.qa_scope_input,
                accepted_defaults=intent.accepted_defaults,
                open_questions=intent.open_questions,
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
                            "Planning accepted; initialization is the next dependency-ready "
                            "step."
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
            acceptable_tradeoffs=latest.acceptable_tradeoffs,
            unacceptable_tradeoffs=latest.unacceptable_tradeoffs,
            scope_constraints=latest.scope_constraints,
            explicit_out_of_scope=latest.explicit_out_of_scope,
            qa_scope_input=latest.qa_scope_input or "",
            accepted_defaults=latest.accepted_defaults,
            open_questions=latest.open_questions,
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


def _high_value_questions(request: PlanningRequest) -> list[PlanQuestion]:
    questions: list[PlanQuestion] = []
    if request.desired_final_output is None:
        questions.append(
            PlanQuestion(
                field_name="desired_final_output",
                priority=1,
                question=(
                    "What exact final artifact should this produce: a packaged CLI, API service, "
                    "data pipeline, ML workflow, or another concrete deliverable?"
                ),
                reason="The plan cannot be judged later without a clear output shape.",
            )
        )
    if request.purpose is None:
        questions.append(
            PlanQuestion(
                field_name="purpose",
                priority=2,
                question="Why does this work matter operationally or for the user?",
                reason="Delivery order and tradeoffs depend on the underlying reason for the work.",
            )
        )
    if not request.success_criteria:
        questions.append(
            PlanQuestion(
                field_name="success_criteria",
                priority=3,
                question="What concrete result will prove the work is done and acceptable?",
                reason="A plan needs explicit success criteria before it can lock durable packets.",
            )
        )
    return questions[:3]


def _assumed_final_output(profile: PlanningProfile) -> str:
    if profile == "cli":
        return "A packaged Python CLI with tests, docs, and a passing local harness."
    if profile == "api":
        return "A FastAPI service with typed boundaries, tests, and a passing local harness."
    if profile == "data":
        return "A Python data workflow with explicit SQL, tests, and a passing local harness."
    return "A Python ML workflow with reproducible validation, tests, and a passing local harness."


def _default_success_criteria(profile: PlanningProfile) -> list[str]:
    common = [
        "The requested Python behavior exists and matches the accepted output shape.",
        "The local harness passes: tests, pyright, ruff, pip-audit, and PyPlexity.",
        "README or relevant examples reflect the delivered behavior.",
    ]
    if profile == "api":
        common.insert(1, "The FastAPI and async design choices remain explicit and typed.")
    if profile == "data":
        common.insert(1, "The SQL and data-path behavior remain explicit and reproducible.")
    if profile == "ml":
        common.insert(1, "The evaluation or inference path is explicit and reproducible.")
    return common


def _profile_imperatives(profile: PlanningProfile) -> list[str]:
    imperatives = [
        "Keep the implementation Python-first.",
        "Preserve a strong local validation harness.",
        "Prefer explicit, maintainable behavior over implicit magic.",
    ]
    if profile == "cli":
        imperatives.append(
            "Use Typer for the CLI surface unless a stronger reason is recorded later."
        )
    if profile == "api":
        imperatives.append(
            "Use FastAPI with explicit async design and typed boundaries."
        )
    if profile == "data":
        imperatives.append(
            "Keep raw parameterized SQL in `sql/*.sql` and avoid ORM defaults."
        )
    if profile == "ml":
        imperatives.append(
            "Prefer PyTorch and PyTorch Lightning for neural-net surfaces."
        )
    return imperatives


def _profile_anti_goals(profile: PlanningProfile) -> list[str]:
    anti_goals = [
        "Do not widen scope into unrelated product features.",
        "Do not sacrifice correctness for speed.",
    ]
    if profile == "cli":
        anti_goals.append("Do not replace the CLI surface with a web UI.")
    if profile == "api":
        anti_goals.append("Do not hide API behavior behind untyped or sync-only shortcuts.")
    if profile == "data":
        anti_goals.append("Do not introduce ORM-heavy abstractions for core query behavior.")
    if profile == "ml":
        anti_goals.append("Do not leave the evaluation boundary implicit.")
    return anti_goals


def _profile_explicit_out_of_scope(profile: PlanningProfile) -> list[str]:
    if profile == "cli":
        return ["FastAPI service surfaces", "Non-Python runtime dependencies"]
    if profile == "api":
        return ["Desktop GUI surfaces", "Non-Python runtime dependencies"]
    if profile == "data":
        return ["ORM-heavy application architecture", "Non-Python runtime dependencies"]
    return ["Non-Python runtime dependencies", "Unplanned deployment infrastructure"]


def _intent_confidence(
    *,
    target_outcome: str,
    desired_final_output: str | None,
    purpose: str | None,
    success_criteria: list[str],
    questions: list[PlanQuestion],
    accept_assumptions: bool,
) -> float:
    score = 0.35
    if target_outcome:
        score += 0.2
    if desired_final_output:
        score += 0.15
    if purpose:
        score += 0.15
    if success_criteria:
        score += 0.15
    if questions:
        score -= 0.1 * len(questions)
    if accept_assumptions and questions:
        score += 0.15
    return max(0.2, min(0.98, round(score, 2)))


def _qa_scope_input(
    *,
    problem_statement: str,
    desired_final_output: str,
    imperatives: list[str],
    success_criteria: list[str],
    explicit_out_of_scope: list[str],
) -> str:
    preserved = "; ".join(imperatives)
    success = "; ".join(success_criteria)
    out_of_scope = "; ".join(explicit_out_of_scope)
    return (
        f"Solve: {problem_statement} Deliver: {desired_final_output} Preserve: {preserved} "
        f"Success: {success} Out of scope: {out_of_scope}"
    )


def active_roadmap_compatibility_allows_intent(
    new_intent: IntentContract,
    current_packets: list[WorkPacketRecord],
) -> bool:
    """Return whether the new intent can safely rebind the active packet-authoritative roadmap."""

    shared_token_count, jaccard_similarity = active_roadmap_compatibility_metrics(
        new_intent,
        current_packets,
    )
    return (
        shared_token_count >= _ACTIVE_ROADMAP_COMPATIBILITY_SHARED_TOKEN_MIN
        and jaccard_similarity >= _ACTIVE_ROADMAP_COMPATIBILITY_JACCARD_MIN
    )


def active_roadmap_compatibility_metrics(
    new_intent: IntentContract,
    current_packets: list[WorkPacketRecord],
) -> tuple[int, float]:
    """Measure packet-authoritative roadmap compatibility for a new intent."""

    packet_tokens = _meaningful_tokens(
        *[packet.title for packet in current_packets],
        *[packet.objective for packet in current_packets],
        *[packet.why_now or "" for packet in current_packets],
        *[
            deliverable
            for packet in current_packets
            for deliverable in packet.deliverables
        ],
        *[
            criterion
            for packet in current_packets
            for criterion in packet.acceptance_criteria
        ],
    )
    new_tokens = _meaningful_tokens(
        new_intent.target_outcome,
        new_intent.desired_final_output,
        new_intent.purpose,
    )
    if not packet_tokens or not new_tokens:
        return 0, 0.0
    packet_overlap = packet_tokens & new_tokens
    packet_jaccard = len(packet_overlap) / len(packet_tokens | new_tokens)
    return len(packet_overlap), packet_jaccard


def _meaningful_tokens(*values: str) -> set[str]:
    tokens: set[str] = set()
    stopwords = {
        "a",
        "an",
        "and",
        "as",
        "be",
        "for",
        "in",
        "into",
        "is",
        "of",
        "or",
        "the",
        "to",
        "with",
    }
    for value in values:
        for raw_token in value.lower().replace("-", " ").replace("/", " ").split():
            token = "".join(character for character in raw_token if character.isalnum())
            if len(token) < 3 or token in stopwords:
                continue
            tokens.add(token)
    return tokens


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


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)
