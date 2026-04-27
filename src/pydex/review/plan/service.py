"""Deterministic local Socratic review for PyDex planning artifacts."""

from __future__ import annotations

from pydex.models.state import WorkPacketRecord
from pydex.workflows.plan.models import IntentContract, PlanReviewIssue, PlanReviewReport

_INITIALIZE_HANDOFFS = {"pydex initialize", "$initialize"}
_DEVELOP_HANDOFFS = {"pydex develop", "$develop"}
_REVIEW_HANDOFFS = {"pydex review", "$recursive-review-qa"}
_BASE_MANDATORY_VALIDATION_MARKERS = ("pytest", "pyright", "ruff", "pip-audit")
_ROOT_WIDE_SCOPE_PATTERNS = {"", ".", "./", "*", "**", "./**", "**/*", "./**/*"}
_BROAD_OBJECTIVE_MARKERS = (
    "do everything",
    "rewrite everything",
    "rewrite the whole",
    "refactor everything",
    "refactor the whole",
    "whole repo",
    "entire repo",
    "generic abstraction",
    "abstraction layer",
    "framework for",
)


class LocalSocraticPlanReviewer:
    """Run a local, deterministic planning review over an intent contract and packets."""

    def review(
        self,
        *,
        intent: IntentContract,
        packets: list[WorkPacketRecord],
    ) -> PlanReviewReport:
        """Return a scored local review report for a planning package."""

        issues: list[PlanReviewIssue] = []
        if intent.confidence < 0.75:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-INTENT-001",
                    severity="high",
                    title="Intent confidence is too low to lock the plan",
                    rationale=(
                        "The intent contract is still missing enough certainty that the "
                        "generated packets could optimize for the wrong outcome."
                    ),
                    recommendation=(
                        "Answer the highest-value open questions or rerun planning with "
                        "`--accept-assumptions` only if the remaining ambiguity is acceptable."
                    ),
                    socratic_question=(
                        "What part of the user's goal would change most if the unresolved "
                        "questions are answered differently?"
                    ),
                    requires_user_decision=True,
                )
            )
        if not intent.desired_final_output:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-INTENT-002",
                    severity="high",
                    title="Desired final output is missing",
                    rationale="The plan cannot be judged later without a concrete output shape.",
                    recommendation="Capture the expected artifact or delivery shape explicitly.",
                    socratic_question="What exact artifact proves this work is done?",
                    requires_user_decision=True,
                )
            )
        if not intent.purpose:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-INTENT-003",
                    severity="high",
                    title="Purpose is missing",
                    rationale=(
                        "Delivery order and tradeoffs are weak when the operational "
                        "reason is unclear."
                    ),
                    recommendation="Capture why the work matters before locking the plan.",
                    socratic_question=(
                        "Why does this work matter enough to choose one design over another?"
                    ),
                    requires_user_decision=True,
                )
            )
        if not intent.qa_scope_input.strip():
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-GROUNDING-001",
                    severity="medium",
                    title="Plan lacks explicit QA grounding input",
                    rationale=(
                        "Planning should record the repo and QA context it used before "
                        "locking executable packet scope."
                    ),
                    recommendation=(
                        "Capture the concrete repo state or QA scope that anchors this plan."
                    ),
                    socratic_question=(
                        "What existing project state proves these packets are the right "
                        "smallest next steps?"
                    ),
                )
            )
        if len(packets) < 2:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-PACKET-001",
                    severity="medium",
                    title="Plan is too coarse to execute safely",
                    rationale=(
                        "A single coarse packet forces later execution to rediscover scope, "
                        "validation, and sequencing."
                    ),
                    recommendation=(
                        "Split the work into at least initialize, core delivery, and "
                        "hardening packets."
                    ),
                    socratic_question=(
                        "What is the smallest set of bounded packets that preserves "
                        "autonomy without guessing?"
                    ),
                )
            )
        if packets:
            issues.extend(self._flow_issues(packets))
        for packet in packets:
            if not packet.allowed_write_paths or not packet.forbidden_write_paths:
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-GUARDRAIL-{packet.work_id}",
                        severity="high",
                        title=f"{packet.work_id} lacks explicit write boundaries",
                        rationale=(
                            "Packets need both allowed and forbidden write paths so later "
                            "execution "
                            "does not widen scope silently."
                        ),
                        recommendation=(
                            "Define explicit allowed and forbidden write scopes for every packet."
                        ),
                        socratic_question=(
                            "What file paths must stay out of bounds for this packet to "
                            "remain safe?"
                        ),
                    )
                )
            issues.extend(self._packet_scope_issues(packet))
            missing_markers = [
                marker
                for marker in _mandatory_validation_markers(intent)
                if not any(marker in command for command in packet.validation_commands)
            ]
            if missing_markers:
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-VALIDATION-{packet.work_id}",
                        severity="medium",
                        title=f"{packet.work_id} is missing baseline validation",
                        rationale=(
                            "Python-first packets should carry the strongest realistic local "
                            "harness, "
                            "including tests, typing, lint, dependency audit, and the PyPlexity "
                            "quality gate."
                        ),
                        recommendation=(
                            "Add validation commands for: " + ", ".join(missing_markers) + "."
                        ),
                        socratic_question=(
                            "What is the strongest local harness for this packet, and is it "
                            "encoded explicitly?"
                        ),
                    )
                )
            if packet.parallel_safe and (
                not packet.parallelization_rationale
                or packet.worker_count_limit is None
                or packet.integration_strategy is None
            ):
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-PARALLEL-{packet.work_id}",
                        severity="high",
                        title=f"{packet.work_id} claims parallel safety without full guardrails",
                        rationale=(
                            "Parallel execution needs explicit rationale, worker bounds, and "
                            "integration rules or it weakens scope control."
                        ),
                        recommendation=(
                            "Either make the packet serial or supply explicit parallelization "
                            "metadata and integration strategy."
                        ),
                        socratic_question=(
                            "Why is parallel execution safer than serial work for this packet?"
                        ),
                    )
                )

        deductions = {"high": 2.0, "medium": 1.0, "low": 0.5}
        score = max(0.0, 10.0 - sum(deductions[issue.severity] for issue in issues))
        if any(issue.severity == "high" for issue in issues):
            status = "needs_clarification"
            verdict = "Plan is not safe to execute yet."
        elif issues:
            status = "needs_clarification"
            verdict = "Plan is close, but the remaining guardrail gaps should be fixed first."
        else:
            status = "ready"
            if len(packets) <= 3:
                verdict = "Plan is ready for initialization."
            else:
                verdict = "Plan is ready for the next execution stage."

        return PlanReviewReport(
            status=status,
            score=round(score, 1),
            confidence=0.9 if not issues else 0.86,
            verdict=verdict,
            issues=issues,
        )

    def _packet_scope_issues(self, packet: WorkPacketRecord) -> list[PlanReviewIssue]:
        """Return scope, evidence, and simplicity issues for one packet."""

        issues: list[PlanReviewIssue] = []
        if not packet.acceptance_criteria:
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-EVIDENCE-{packet.work_id}",
                    severity="medium",
                    title=f"{packet.work_id} lacks acceptance evidence",
                    rationale=(
                        "Packets need explicit acceptance criteria so QA can judge whether "
                        "changes support the accepted plan instead of adjacent work."
                    ),
                    recommendation=(
                        "Add concrete acceptance criteria that tie the packet to the accepted "
                        "intent and validation evidence."
                    ),
                    socratic_question=(
                        "What observable result proves this packet is done without widening "
                        "into nearby concerns?"
                    ),
                )
            )
        root_wide_patterns = [
            pattern
            for pattern in packet.allowed_write_paths
            if pattern.strip().replace("\\", "/") in _ROOT_WIDE_SCOPE_PATTERNS
        ]
        if root_wide_patterns:
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-SCOPE-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} uses root-wide write scope",
                    rationale=(
                        "Root-wide allowed paths make it too easy for implementation or QA "
                        "to accept behavior outside the packet's plan contract."
                    ),
                    recommendation=(
                        "Replace root-wide patterns with the smallest source, test, docs, and "
                        "config paths needed for this packet."
                    ),
                    socratic_question=(
                        "Which exact paths must change for this packet, and which should stay "
                        "reserved for a later plan revision?"
                    ),
                )
            )
        scope_text = " ".join(
            [
                packet.title,
                packet.objective,
                *packet.deliverables,
                *packet.acceptance_criteria,
            ]
        ).casefold()
        if any(marker in scope_text for marker in _BROAD_OBJECTIVE_MARKERS):
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-SIMPLICITY-{packet.work_id}",
                    severity="medium",
                    title=f"{packet.work_id} describes overly broad or speculative work",
                    rationale=(
                        "Broad rewrite language and speculative abstraction plans weaken "
                        "small-packet discipline and make scope creep harder to detect."
                    ),
                    recommendation=(
                        "Narrow the packet to the smallest concrete behavior, interface, or "
                        "quality gate needed for the accepted plan."
                    ),
                    socratic_question=(
                        "What is the smallest correct version of this packet that still "
                        "satisfies the user's goal?"
                    ),
                )
            )
        return issues

    def _flow_issues(self, packets: list[WorkPacketRecord]) -> list[PlanReviewIssue]:
        """Return flow-level findings for either a delivery draft or a broader roadmap."""

        if len(packets) <= 3:
            return self._delivery_flow_issues(packets)
        return self._roadmap_flow_issues(packets)

    def _delivery_flow_issues(
        self,
        packets: list[WorkPacketRecord],
    ) -> list[PlanReviewIssue]:
        """Validate the strict initialize-to-review flow for bounded delivery plans."""

        issues: list[PlanReviewIssue] = []
        first_packet = packets[0]
        if first_packet.handoff_target not in _INITIALIZE_HANDOFFS:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-001",
                    severity="medium",
                    title="First packet does not hand off through initialize",
                    rationale=(
                        "The planning engine should feed initialization first so the runtime, "
                        "toolchain, and harness posture are explicit before development starts."
                    ),
                    recommendation="Make the first packet hand off through `pydex initialize`.",
                    socratic_question=(
                        "What proves the environment is ready before implementation begins?"
                    ),
                )
            )
        final_packet = packets[-1]
        if final_packet.handoff_target not in _REVIEW_HANDOFFS:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-002",
                    severity="medium",
                    title="Final packet does not terminate in review",
                    rationale=(
                        "The plan should end in an explicit review-ready hardening packet so "
                        "the quality gate is not implicit."
                    ),
                    recommendation="Make the last packet hand off through `pydex review`.",
                    socratic_question=(
                        "Where does the plan prove quality before calling the work done?"
                    ),
                )
            )
        return issues

    def _roadmap_flow_issues(
        self,
        packets: list[WorkPacketRecord],
    ) -> list[PlanReviewIssue]:
        """Validate the looser stage-gated flow for a broader product roadmap."""

        issues: list[PlanReviewIssue] = []
        initialize_positions = [
            index
            for index, packet in enumerate(packets)
            if packet.handoff_target in _INITIALIZE_HANDOFFS
        ]
        develop_positions = [
            index
            for index, packet in enumerate(packets)
            if packet.handoff_target in _DEVELOP_HANDOFFS
        ]
        review_positions = [
            index
            for index, packet in enumerate(packets)
            if packet.handoff_target in _REVIEW_HANDOFFS
        ]

        if not initialize_positions:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-010",
                    severity="medium",
                    title="Roadmap does not include an initialize stage",
                    rationale=(
                        "A broader roadmap still needs an explicit initialization stage so "
                        "runtime and harness posture are established before implementation work."
                    ),
                    recommendation=(
                        "Include at least one packet that hands off through `pydex initialize`."
                    ),
                    socratic_question=(
                        "Where does the roadmap prove the environment is ready before "
                        "implementation expands?"
                    ),
                )
            )
        elif develop_positions and min(initialize_positions) > min(develop_positions):
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-011",
                    severity="medium",
                    title="Initialize stage occurs after develop work",
                    rationale=(
                        "The roadmap should establish initialization before the first develop "
                        "packet begins."
                    ),
                    recommendation=(
                        "Move the initialize-stage packet ahead of the first develop-stage packet."
                    ),
                    socratic_question=(
                        "What guarantees the environment and harness exist before the first "
                        "develop packet runs?"
                    ),
                )
            )

        if not review_positions:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-020",
                    severity="medium",
                    title="Roadmap does not include an explicit review stage",
                    rationale=(
                        "A broader roadmap still needs a review or QA stage so later release "
                        "claims are not implicit."
                    ),
                    recommendation=(
                        "Include at least one packet that hands off through `pydex review` or "
                        "`$recursive-review-qa`."
                    ),
                    socratic_question=(
                        "Where does the roadmap prove quality before release-hardening or "
                        "proof work?"
                    ),
                )
            )
        elif develop_positions and max(review_positions) < max(develop_positions):
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-FLOW-021",
                    severity="medium",
                    title="Review stage completes before the final develop stage",
                    rationale=(
                        "The roadmap should preserve at least one review or QA stage after the "
                        "last develop-oriented packet."
                    ),
                    recommendation=(
                        "Move a review-stage packet after the final develop-stage packet or "
                        "add a later review gate."
                    ),
                    socratic_question=(
                        "What packet proves the final build stage is actually reviewed?"
                    ),
                )
            )

        return issues


def _mandatory_validation_markers(intent: IntentContract) -> tuple[str, ...]:
    """Return required validation markers for the current planning intent."""

    if any("pyplexity" in item.casefold() for item in intent.accepted_defaults):
        return (*_BASE_MANDATORY_VALIDATION_MARKERS, "pyplexity")
    return _BASE_MANDATORY_VALIDATION_MARKERS
