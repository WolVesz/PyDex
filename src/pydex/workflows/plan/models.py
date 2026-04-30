"""Typed planning models and CLI reports for the PyDex planning engine."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pydex.models.state import WorkPacketRecord

type PlanningProfile = Literal["cli", "api", "data", "ml"]
type DraftStatus = Literal["needs_clarification", "drafted", "review_blocked"]
type ReviewStatus = Literal["ready", "needs_clarification", "blocked"]
type IssueSeverity = Literal["high", "medium", "low"]
type ReadinessPosture = Literal["ready", "needs_clarification", "prototype_only"]


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_issue_list() -> list[PlanReviewIssue]:
    """Return an empty plan-review issue list with a concrete type."""

    return []


def _empty_question_list() -> list[PlanQuestion]:
    """Return an empty plan-question list with a concrete type."""

    return []


def _empty_packet_summary_list() -> list[WorkPacketSummary]:
    """Return an empty packet-summary list with a concrete type."""

    return []


class PlanningRequest(BaseModel):
    """Normalized input for a single planning run."""

    model_config = ConfigDict(extra="forbid")

    request: str
    profile: PlanningProfile
    problem_statement: str | None = None
    target_outcome: str | None = None
    desired_final_output: str | None = None
    purpose: str | None = None
    user_goal: str | None = None
    quality_bar: str | None = None
    target_users: list[str] = Field(default_factory=_empty_list)
    primary_workflows: list[str] = Field(default_factory=_empty_list)
    failure_modes: list[str] = Field(default_factory=_empty_list)
    validation_expectations: list[str] = Field(default_factory=_empty_list)
    architecture_assumptions: list[str] = Field(default_factory=_empty_list)
    autonomy_boundaries: list[str] = Field(default_factory=_empty_list)
    imperatives: list[str] = Field(default_factory=_empty_list)
    anti_goals: list[str] = Field(default_factory=_empty_list)
    success_criteria: list[str] = Field(default_factory=_empty_list)
    acceptable_tradeoffs: list[str] = Field(default_factory=_empty_list)
    unacceptable_tradeoffs: list[str] = Field(default_factory=_empty_list)
    scope_constraints: list[str] = Field(default_factory=_empty_list)
    explicit_out_of_scope: list[str] = Field(default_factory=_empty_list)
    open_questions: list[str] = Field(default_factory=_empty_list)
    prototype: bool = False


class PlanQuestion(BaseModel):
    """One high-value unresolved planning question."""

    model_config = ConfigDict(extra="forbid")

    field_name: str
    priority: int
    question: str
    reason: str
    category: str = "intent"
    materiality: str = "material"
    blocks_execution: bool = True


class IntentContract(BaseModel):
    """Durable intent contract that feeds planning and later QA."""

    model_config = ConfigDict(extra="forbid")

    intent_id: str
    problem_statement: str
    target_outcome: str
    desired_final_output: str
    purpose: str
    user_goal: str
    solution_philosophy: list[str] = Field(default_factory=_empty_list)
    imperatives: list[str] = Field(default_factory=_empty_list)
    anti_goals: list[str] = Field(default_factory=_empty_list)
    success_criteria: list[str] = Field(default_factory=_empty_list)
    quality_bar: str
    target_users: list[str] = Field(default_factory=_empty_list)
    primary_workflows: list[str] = Field(default_factory=_empty_list)
    failure_modes: list[str] = Field(default_factory=_empty_list)
    validation_expectations: list[str] = Field(default_factory=_empty_list)
    architecture_assumptions: list[str] = Field(default_factory=_empty_list)
    autonomy_boundaries: list[str] = Field(default_factory=_empty_list)
    acceptable_tradeoffs: list[str] = Field(default_factory=_empty_list)
    unacceptable_tradeoffs: list[str] = Field(default_factory=_empty_list)
    scope_constraints: list[str] = Field(default_factory=_empty_list)
    explicit_out_of_scope: list[str] = Field(default_factory=_empty_list)
    qa_scope_input: str
    accepted_defaults: list[str] = Field(default_factory=_empty_list)
    open_questions: list[str] = Field(default_factory=_empty_list)
    material_open_questions: list[str] = Field(default_factory=_empty_list)
    readiness_posture: ReadinessPosture = "needs_clarification"
    assumptions: list[str] = Field(default_factory=_empty_list)
    confidence: float


class PlanReviewIssue(BaseModel):
    """One local Socratic plan-review finding."""

    model_config = ConfigDict(extra="forbid")

    issue_id: str
    severity: IssueSeverity
    title: str
    rationale: str
    recommendation: str
    socratic_question: str
    requires_user_decision: bool = False


class WorkPacketSummary(BaseModel):
    """Compact packet view for planning reports."""

    model_config = ConfigDict(extra="forbid")

    work_id: str
    title: str
    handoff_target: str | None = None
    status: str
    dependencies: list[str] = Field(default_factory=_empty_list)

    @classmethod
    def from_packet(cls, packet: WorkPacketRecord) -> WorkPacketSummary:
        """Create a summary from a durable work-packet record."""

        return cls(
            work_id=packet.work_id,
            title=packet.title,
            handoff_target=packet.handoff_target,
            status=packet.status,
            dependencies=packet.dependencies,
        )


class PlanReviewReport(BaseModel):
    """Output from the local Socratic plan-review pass."""

    model_config = ConfigDict(extra="forbid")

    status: ReviewStatus
    plan_revision: str | None = None
    score: float
    confidence: float
    verdict: str
    issues: list[PlanReviewIssue] = Field(default_factory=_empty_issue_list)
    clarification_questions: list[PlanQuestion] = Field(default_factory=_empty_question_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the review report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the review report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"plan_revision={self.plan_revision}",
            f"score={self.score}",
            f"confidence={self.confidence}",
            f"verdict={self.verdict}",
        ]
        lines.extend(
            f"issue={issue.issue_id} [{issue.severity}] {issue.title}: {issue.rationale}"
            for issue in self.issues
        )
        lines.extend(
            f"clarification={question.field_name}: {question.question}"
            for question in self.clarification_questions
        )
        return lines


class PlanDraftReport(BaseModel):
    """Output from a planning draft run."""

    model_config = ConfigDict(extra="forbid")

    status: DraftStatus
    project_root: str
    profile: PlanningProfile
    confidence: float
    wrote_state: bool
    setup_required: bool = True
    reused_setup_evidence: bool = False
    plan_revision: str | None = None
    decision_id: str | None = None
    next_ready_work_id: str | None = None
    questions: list[PlanQuestion] = Field(default_factory=_empty_question_list)
    assumptions: list[str] = Field(default_factory=_empty_list)
    intent: IntentContract | None = None
    packets: list[WorkPacketSummary] = Field(default_factory=_empty_packet_summary_list)
    review: PlanReviewReport | None = None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the draft report."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the draft report as plain-text lines."""

        lines = [
            f"status={self.status}",
            f"profile={self.profile}",
            f"confidence={self.confidence}",
            f"wrote_state={self.wrote_state}",
            f"setup_required={self.setup_required}",
            f"reused_setup_evidence={self.reused_setup_evidence}",
            f"plan_revision={self.plan_revision}",
            f"decision_id={self.decision_id}",
            f"next_ready_work_id={self.next_ready_work_id}",
        ]
        lines.extend(f"assumption={assumption}" for assumption in self.assumptions)
        lines.extend(
            f"question={question.field_name}: {question.question}" for question in self.questions
        )
        lines.extend(
            f"packet={packet.work_id}:{packet.handoff_target}:{packet.title}"
            for packet in self.packets
        )
        if self.review is not None:
            lines.append(f"review_status={self.review.status}")
            lines.append(f"review_score={self.review.score}")
        return lines


class PlanShowReport(BaseModel):
    """Current canonical planning state plus the latest accepted intent."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    generated_at: datetime
    plan_revision: str | None = None
    next_ready_work_id: str | None = None
    target_outcome: str | None = None
    desired_final_output: str | None = None
    purpose: str | None = None
    target_users: list[str] = Field(default_factory=_empty_list)
    primary_workflows: list[str] = Field(default_factory=_empty_list)
    failure_modes: list[str] = Field(default_factory=_empty_list)
    validation_expectations: list[str] = Field(default_factory=_empty_list)
    architecture_assumptions: list[str] = Field(default_factory=_empty_list)
    autonomy_boundaries: list[str] = Field(default_factory=_empty_list)
    qa_scope_input: str | None = None
    material_open_questions: list[str] = Field(default_factory=_empty_list)
    readiness_posture: ReadinessPosture | None = None
    accepted_defaults: list[str] = Field(default_factory=_empty_list)
    open_questions: list[str] = Field(default_factory=_empty_list)
    assumptions: list[str] = Field(default_factory=_empty_list)
    packets: list[WorkPacketSummary] = Field(default_factory=_empty_packet_summary_list)
    blocker_summaries: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the current plan."""

        return self.model_dump(mode="json")

    def as_lines(self) -> list[str]:
        """Render the current plan as plain-text lines."""

        lines = [
            f"project_root={self.project_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"target_outcome={self.target_outcome}",
            f"desired_final_output={self.desired_final_output}",
            f"purpose={self.purpose}",
            f"readiness_posture={self.readiness_posture}",
        ]
        lines.extend(f"target_user={user}" for user in self.target_users)
        lines.extend(f"primary_workflow={workflow}" for workflow in self.primary_workflows)
        lines.extend(f"failure_mode={failure_mode}" for failure_mode in self.failure_modes)
        lines.extend(
            f"validation_expectation={expectation}"
            for expectation in self.validation_expectations
        )
        lines.extend(
            f"architecture_assumption={assumption}"
            for assumption in self.architecture_assumptions
        )
        lines.extend(f"autonomy_boundary={boundary}" for boundary in self.autonomy_boundaries)
        if self.qa_scope_input:
            lines.append(f"qa_scope_input={self.qa_scope_input}")
        lines.extend(
            f"material_open_question={question}" for question in self.material_open_questions
        )
        lines.extend(f"default={default}" for default in self.accepted_defaults)
        lines.extend(f"open_question={question}" for question in self.open_questions)
        lines.extend(f"assumption={assumption}" for assumption in self.assumptions)
        lines.extend(
            f"packet={packet.work_id}:{packet.handoff_target}:{packet.title}"
            for packet in self.packets
        )
        lines.extend(f"blocker={summary}" for summary in self.blocker_summaries)
        return lines
