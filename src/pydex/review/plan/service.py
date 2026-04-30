"""Deterministic local Socratic review for PyDex planning artifacts."""

from __future__ import annotations

from collections.abc import Sequence

from pydex.models.state import WorkPacketRecord
from pydex.readiness import readiness_claimed
from pydex.workflows.plan.models import (
    IntentContract,
    PlanQuestion,
    PlanReviewIssue,
    PlanReviewReport,
)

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
        issues.extend(self._adversarial_intent_issues(intent))
        prototype_only = intent.readiness_posture == "prototype_only"
        if intent.confidence < 0.75 and not prototype_only:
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
            issues.extend(self._packet_traceability_issues(intent, packet))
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
            issues.extend(self._readiness_issues(packet))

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

        clarification_questions = _clarification_questions(issues)
        return PlanReviewReport(
            status=status,
            score=round(score, 1),
            confidence=0.9 if not issues else 0.86,
            verdict=verdict,
            issues=issues,
            clarification_questions=clarification_questions,
        )

    def _adversarial_intent_issues(self, intent: IntentContract) -> list[PlanReviewIssue]:
        """Return adversarial pre-mortem issues for material intent gaps."""

        if intent.readiness_posture == "prototype_only":
            return []
        issues: list[PlanReviewIssue] = []
        if intent.material_open_questions:
            issues.append(
                PlanReviewIssue(
                    issue_id="PLAN-AMBIGUITY-001",
                    severity="high",
                    title="Intent still has unresolved material questions",
                    rationale=(
                        "A non-prototype plan cannot be implementation-ready when answers "
                        "could change scope, architecture, validation, user acceptance, or "
                        "recovery behavior."
                    ),
                    recommendation=(
                        "Answer the material questions or explicitly downgrade the plan to "
                        "prototype-only scope."
                    ),
                    socratic_question=intent.material_open_questions[0],
                    requires_user_decision=True,
                )
            )
        required_fields = [
            (
                "PLAN-ADVERSARIAL-USERS",
                "Target users are unspecified",
                "The user outcome reviewer would have to guess whose workflow defines success.",
                "Capture the target users or operators whose workflow determines acceptance.",
                "Who are the target users or operators for this work?",
                bool(intent.target_users),
            ),
            (
                "PLAN-ADVERSARIAL-WORKFLOWS",
                "Primary workflows are unspecified",
                (
                    "An engineer could implement a technically valid surface that misses "
                    "the real user journey."
                ),
                "Capture end-to-end workflows with start state, action, and expected outcome.",
                "What primary workflows must work end to end?",
                bool(intent.primary_workflows),
            ),
            (
                "PLAN-ADVERSARIAL-EVIDENCE",
                "Validation evidence is unspecified",
                "QA would have to reinterpret generic checks as proof of acceptance.",
                "Map acceptance and workflow claims to concrete validation evidence.",
                "What validation evidence proves each important workflow or acceptance criterion?",
                bool(intent.validation_expectations),
            ),
            (
                "PLAN-ADVERSARIAL-RECOVERY",
                "Failure and recovery behavior is unspecified",
                (
                    "Operators and QA reviewers will regret not knowing how bad inputs "
                    "and errors should behave."
                ),
                "Capture edge cases, failure modes, and recovery expectations before work starts.",
                "What edge cases, failure modes, and recovery behavior must be handled?",
                bool(intent.failure_modes),
            ),
            (
                "PLAN-ADVERSARIAL-ARCHITECTURE",
                "Architecture boundaries are unspecified",
                (
                    "Two reasonable engineers could choose materially different designs "
                    "without this decision."
                ),
                "Capture architecture, dependency, integration, data, and design boundaries.",
                "What architecture or integration boundaries must the implementer preserve?",
                bool(intent.architecture_assumptions),
            ),
            (
                "PLAN-ADVERSARIAL-AUTONOMY",
                "Autonomy boundaries are unspecified",
                (
                    "The agent may guess on decisions that should return to the user "
                    "before implementation continues."
                ),
                "Capture which decisions the agent may make and which require user approval.",
                "What decisions may the agent make independently, and what requires user approval?",
                bool(intent.autonomy_boundaries),
            ),
        ]
        for issue_id, title, rationale, recommendation, question, has_value in required_fields:
            if has_value:
                continue
            issues.append(
                PlanReviewIssue(
                    issue_id=issue_id,
                    severity="high",
                    title=title,
                    rationale=rationale,
                    recommendation=recommendation,
                    socratic_question=question,
                    requires_user_decision=True,
                )
            )
        return issues

    def _packet_traceability_issues(
        self,
        intent: IntentContract,
        packet: WorkPacketRecord,
    ) -> list[PlanReviewIssue]:
        """Return packet traceability issues against the accepted intent contract."""

        if intent.readiness_posture == "prototype_only":
            return []
        issues: list[PlanReviewIssue] = []
        if intent.intent_id not in packet.intent_refs:
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-TRACE-INTENT-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} is not traced to the accepted intent",
                    rationale=(
                        "Every executable packet must state which accepted intent it serves so "
                        "QA can detect scope creep against the plan contract."
                    ),
                    recommendation="Add the accepted intent id to the packet intent refs.",
                    socratic_question=(
                        "Which accepted intent, user journey, and evidence mapping does this "
                        "packet satisfy?"
                    ),
                )
            )
        if not packet.stop_conditions:
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-TRACE-STOP-{packet.work_id}",
                    severity="medium",
                    title=f"{packet.work_id} lacks stop conditions",
                    rationale=(
                        "Stop conditions tell the implementer when a new user decision or plan "
                        "revision is required instead of guessing."
                    ),
                    recommendation=(
                        "Add stop conditions that cover scope, architecture, and evidence drift."
                    ),
                    socratic_question=(
                        "What should stop implementation before it quietly leaves the "
                        "packet boundary?"
                    ),
                )
            )
        return issues

    def _packet_scope_issues(self, packet: WorkPacketRecord) -> list[PlanReviewIssue]:
        """Return scope, evidence, and simplicity issues for one packet."""

        issues: list[PlanReviewIssue] = []
        root_wide_patterns = [
            pattern
            for pattern in packet.allowed_write_paths
            if pattern.strip().replace("\\", "/") in _ROOT_WIDE_SCOPE_PATTERNS
        ]
        scope_text = " ".join(
            [
                packet.title,
                packet.objective,
                *packet.deliverables,
                *packet.acceptance_criteria,
            ]
        ).casefold()
        broad_scope = any(marker in scope_text for marker in _BROAD_OBJECTIVE_MARKERS)
        has_readiness_claim = readiness_claimed(scope_text)
        if (
            not packet.acceptance_criteria
            and (root_wide_patterns or broad_scope or has_readiness_claim)
        ):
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
        if broad_scope:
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

    def _readiness_issues(self, packet: WorkPacketRecord) -> list[PlanReviewIssue]:
        """Return product-readiness contract issues for one packet."""

        issues: list[PlanReviewIssue] = []
        contract = packet.readiness_contract
        readiness_text = _packet_readiness_text(packet)
        has_readiness_claim = readiness_claimed(readiness_text)
        if contract is None:
            if has_readiness_claim:
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-READINESS-{packet.work_id}",
                        severity="high",
                        title=f"{packet.work_id} claims readiness without a contract",
                        rationale=(
                            "Packets that claim User QA, production, business-grade, or guided "
                            "UX readiness need observable journeys and mapped evidence instead "
                            "of relying on generic validation."
                        ),
                        recommendation=(
                            "Add a readiness contract with user journeys and evidence mappings, "
                            "or relabel the packet as prototype scope."
                        ),
                        socratic_question=(
                            "Which user journey and validation artifact proves the readiness "
                            "claim rather than only code health?"
                        ),
                    )
                )
            return issues

        if has_readiness_claim and contract.production_tier == "prototype":
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-PROTOTYPE-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} is prototype-only but claims readiness",
                    rationale=(
                        "Prototype work may carry visible ambiguity, but it must not be "
                        "labeled QA-ready, business-ready, guided UX, release-ready, or "
                        "production-ready."
                    ),
                    recommendation=(
                        "Remove the readiness claim or revise the contract to qa_ready with "
                        "mapped journeys and evidence."
                    ),
                    socratic_question=(
                        "What evidence would justify upgrading this prototype to QA-ready?"
                    ),
                    requires_user_decision=True,
                )
            )

        if (
            contract.production_tier in {"qa_ready", "production_ready"}
            and not contract.evidence_requirements
        ):
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-EVIDENCE-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} lacks readiness evidence requirements",
                    rationale=(
                        "QA-ready and production-ready packets must map acceptance to concrete "
                        "validation commands or artifact paths."
                    ),
                    recommendation=(
                        "Add evidence requirements that point at packet validation commands or "
                        "specific artifacts."
                    ),
                    socratic_question=(
                        "What concrete proof would make this readiness claim falsifiable?"
                    ),
                )
            )
        if (
            contract.production_tier in {"qa_ready", "production_ready"}
            and not contract.journeys
        ):
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-JOURNEY-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} lacks readiness journeys",
                    rationale=(
                        "QA-ready and production-ready packets need observable user journeys; "
                        "generic command success is not enough to prove user readiness."
                    ),
                    recommendation=(
                        "Add journeys that map to concrete readiness evidence or downgrade "
                        "the packet to prototype scope."
                    ),
                    socratic_question=(
                        "What user workflow would fail if this packet only passed static checks?"
                    ),
                )
            )
        if "ui" in contract.product_surfaces and not contract.journeys:
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-UI-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} has UI scope without journeys",
                    rationale=(
                        "UI readiness cannot be proven by static checks alone; it needs "
                        "observable user journeys supplied by the project harness or artifacts."
                    ),
                    recommendation="Add UI journey specs and map them to validation evidence.",
                    socratic_question=(
                        "Which user path would have caught decorative tabs or incomplete flows?"
                    ),
                )
            )
        if (
            contract.production_tier in {"qa_ready", "production_ready"}
            and _data_or_upload_scope(packet, contract.product_surfaces)
            and not _has_recovery_evidence(packet)
        ):
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-DATA-{packet.work_id}",
                    severity="medium",
                    title=f"{packet.work_id} lacks data input and recovery evidence",
                    rationale=(
                        "Data or upload surfaces need explicit validation and recovery proof so "
                        "bad files or raw errors cannot pass as QA-ready."
                    ),
                    recommendation=(
                        "Add acceptance evidence for input validation, upload paths, and "
                        "operator-facing recovery behavior."
                    ),
                    socratic_question=(
                        "What test or artifact proves the user can recover from bad input?"
                    ),
                )
            )
        for evidence in contract.evidence_requirements:
            if not evidence.validation_commands and not evidence.artifact_paths:
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-READINESS-MAPPING-{packet.work_id}-{evidence.evidence_id}",
                        severity="high",
                        title="Readiness evidence requirement is unmapped",
                        rationale=(
                            "Generic acceptance text does not prove readiness unless it maps to "
                            "a validation command or artifact path."
                        ),
                        recommendation=(
                            "Attach the evidence requirement to at least one packet validation "
                            "command or artifact path."
                        ),
                        socratic_question=(
                            "How will QA find this proof without reinterpreting the plan?"
                        ),
                    )
                )
            missing_commands = [
                command
                for command in evidence.validation_commands
                if command not in packet.validation_commands
            ]
            if missing_commands:
                issues.append(
                    PlanReviewIssue(
                        issue_id=f"PLAN-READINESS-COMMAND-{packet.work_id}-{evidence.evidence_id}",
                        severity="medium",
                        title="Readiness evidence references commands outside the packet",
                        rationale=(
                            "Evidence mappings must point at commands the packet actually runs, "
                            "or completion can claim proof that PyDex never executes."
                        ),
                        recommendation=(
                            "Add the command to the packet validation list or adjust the "
                            "evidence mapping."
                        ),
                        socratic_question=(
                            "Which packet command produces the readiness proof?"
                        ),
                    )
                )
        evidence_ids = {evidence.evidence_id for evidence in contract.evidence_requirements}
        for journey in contract.journeys:
            if not journey.evidence_refs:
                issues.append(
                    PlanReviewIssue(
                        issue_id=(
                            f"PLAN-READINESS-JOURNEY-MAPPING-{packet.work_id}-"
                            f"{journey.journey_id}"
                        ),
                        severity="high",
                        title="Readiness journey is unmapped",
                        rationale=(
                            "A named journey does not prove readiness unless it points to "
                            "specific readiness evidence."
                        ),
                        recommendation=(
                            "Add journey evidence refs that point at mapped evidence "
                            "requirements."
                        ),
                        socratic_question=(
                            "Which evidence requirement proves this user journey?"
                        ),
                    )
                )
                continue
            unknown_refs = [ref for ref in journey.evidence_refs if ref not in evidence_ids]
            if unknown_refs:
                issues.append(
                    PlanReviewIssue(
                        issue_id=(
                            f"PLAN-READINESS-JOURNEY-UNKNOWN-{packet.work_id}-"
                            f"{journey.journey_id}"
                        ),
                        severity="high",
                        title="Readiness journey references unknown evidence",
                        rationale=(
                            "Journey evidence refs must point to evidence requirements in "
                            "the same readiness contract."
                        ),
                        recommendation="Correct the journey evidence refs before accepting QA.",
                        socratic_question=(
                            "What mapped evidence should QA use to verify this journey?"
                        ),
                    )
                )
        if (
            has_readiness_claim
            and not contract.journeys
            and contract.production_tier not in {"qa_ready", "production_ready"}
        ):
            issues.append(
                PlanReviewIssue(
                    issue_id=f"PLAN-READINESS-JOURNEY-{packet.work_id}",
                    severity="high",
                    title=f"{packet.work_id} uses readiness language without journeys",
                    rationale=(
                        "Readiness language such as guided UX, business-ready, or User QA "
                        "ready must be grounded in observable journeys."
                    ),
                    recommendation="Add journeys or remove the readiness claim.",
                    socratic_question=(
                        "What exact user workflow is this packet claiming is ready?"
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
        followup_uses_reusable_setup = (
            first_packet.handoff_target in _DEVELOP_HANDOFFS
            and first_packet.why_now is not None
            and "setup evidence is reusable" in first_packet.why_now.casefold()
        )
        if (
            first_packet.handoff_target not in _INITIALIZE_HANDOFFS
            and not followup_uses_reusable_setup
        ):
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


def _clarification_questions(issues: list[PlanReviewIssue]) -> list[PlanQuestion]:
    """Convert material adversarial critiques into user-facing planning questions."""

    questions: list[PlanQuestion] = []
    seen: set[str] = set()
    for issue in issues:
        if not issue.requires_user_decision:
            continue
        field_name = _field_name_for_issue(issue.issue_id)
        question_key = f"{field_name}:{issue.socratic_question}"
        if question_key in seen:
            continue
        seen.add(question_key)
        questions.append(
            PlanQuestion(
                field_name=field_name,
                priority=1 if issue.severity == "high" else 2,
                question=issue.socratic_question,
                reason=issue.rationale,
                category="adversarial_readiness",
                materiality="material",
                blocks_execution=True,
            )
        )
    return questions


def _field_name_for_issue(issue_id: str) -> str:
    """Return the best intent field for one review issue id."""

    if "USERS" in issue_id:
        return "target_users"
    if "WORKFLOWS" in issue_id:
        return "primary_workflows"
    if "EVIDENCE" in issue_id:
        return "validation_expectations"
    if "RECOVERY" in issue_id:
        return "failure_modes"
    if "ARCHITECTURE" in issue_id:
        return "architecture_assumptions"
    if "AUTONOMY" in issue_id:
        return "autonomy_boundaries"
    if "OUTPUT" in issue_id or issue_id == "PLAN-INTENT-002":
        return "desired_final_output"
    if issue_id == "PLAN-INTENT-003":
        return "purpose"
    return "material_open_questions"


def _packet_readiness_text(packet: WorkPacketRecord) -> str:
    """Return normalized readiness-relevant packet text."""

    return " ".join(
        [
            packet.title,
            packet.objective,
            *(packet.deliverables or []),
            *(packet.acceptance_criteria or []),
            *(packet.done_evidence or []),
        ]
    ).casefold()


def _data_or_upload_scope(
    packet: WorkPacketRecord,
    product_surfaces: Sequence[str],
) -> bool:
    """Return whether the packet carries data or upload readiness surface."""

    text = _packet_readiness_text(packet)
    return "data" in product_surfaces or "upload" in text or "csv" in text


def _has_recovery_evidence(packet: WorkPacketRecord) -> bool:
    """Return whether a packet mentions input validation and recovery proof."""

    contract = packet.readiness_contract
    if contract is None:
        return False
    text = " ".join(
        [
            *contract.failure_modes,
            *[
                evidence.requirement
                for evidence in contract.evidence_requirements
            ],
            *packet.acceptance_criteria,
        ]
    ).casefold()
    return (
        ("input" in text or "upload" in text or "csv" in text)
        and ("recover" in text or "recovery" in text or "error" in text)
    )
