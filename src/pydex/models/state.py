"""Canonical state models for the PyDex runtime."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _empty_string_list() -> list[str]:
    """Return an empty string list with a concrete type for Pyright."""

    return []


def _empty_packet_list() -> list[CurrentPacketView]:
    """Return an empty packet list with a concrete type for Pyright."""

    return []


def _empty_blocker_list() -> list[CurrentBlocker]:
    """Return an empty blocker list with a concrete type for Pyright."""

    return []


class LedgerModel(BaseModel):
    """Base model for append-only ledger rows."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime


class SessionRecord(LedgerModel):
    """Session-ledger row."""

    session_id: str
    event: str
    mode: str | None = None
    status: str | None = None
    summary: str | None = None
    next_step: str | None = None
    cwd: str | None = None
    objective: str | None = None


class DecisionRecord(LedgerModel):
    """Decision-log row."""

    decision_id: str
    status: str
    kind: str
    plan_revision: str | None = None
    intent_id: str | None = None
    summary: str | None = None
    target_outcome: str | None = None
    desired_final_output: str | None = None
    purpose: str | None = None
    rationale: list[str] = Field(default_factory=_empty_string_list)
    consequences: list[str] = Field(default_factory=_empty_string_list)
    supersedes: str | None = None
    superseded_by: str | None = None
    problem_statement: str | None = None
    user_goal: str | None = None
    solution_philosophy: list[str] = Field(default_factory=_empty_string_list)
    imperatives: list[str] = Field(default_factory=_empty_string_list)
    anti_goals: list[str] = Field(default_factory=_empty_string_list)
    success_criteria: list[str] = Field(default_factory=_empty_string_list)
    quality_bar: str | None = None
    target_users: list[str] = Field(default_factory=_empty_string_list)
    primary_workflows: list[str] = Field(default_factory=_empty_string_list)
    failure_modes: list[str] = Field(default_factory=_empty_string_list)
    validation_expectations: list[str] = Field(default_factory=_empty_string_list)
    architecture_assumptions: list[str] = Field(default_factory=_empty_string_list)
    autonomy_boundaries: list[str] = Field(default_factory=_empty_string_list)
    acceptable_tradeoffs: list[str] = Field(default_factory=_empty_string_list)
    unacceptable_tradeoffs: list[str] = Field(default_factory=_empty_string_list)
    scope_constraints: list[str] = Field(default_factory=_empty_string_list)
    explicit_out_of_scope: list[str] = Field(default_factory=_empty_string_list)
    qa_scope_input: str | None = None
    accepted_defaults: list[str] = Field(default_factory=_empty_string_list)
    open_questions: list[str] = Field(default_factory=_empty_string_list)
    material_open_questions: list[str] = Field(default_factory=_empty_string_list)
    readiness_posture: str | None = None
    assumptions: list[str] = Field(default_factory=_empty_string_list)
    confidence: float | None = None


class RepoMapRecord(LedgerModel):
    """Repo-map row."""

    entity_id: str
    kind: str
    status: str
    path: str
    summary: str | None = None
    harness: list[str] = Field(default_factory=_empty_string_list)
    invariants: list[str] = Field(default_factory=_empty_string_list)
    known_files: list[str] = Field(default_factory=_empty_string_list)
    planned_surfaces: list[str] = Field(default_factory=_empty_string_list)


type ProductSurface = Literal["cli", "api", "ui", "data", "ml", "docs"]
type ProductionTier = Literal["prototype", "qa_ready", "production_ready"]
type ValidationTier = Literal["targeted", "packet", "baseline", "full", "release"]
type ValidationEvidenceStatus = Literal["passed", "failed", "blocked", "reused"]


def _empty_product_surfaces() -> list[ProductSurface]:
    """Return an empty product-surface list with a concrete type."""

    return []


def _empty_journey_list() -> list[UserJourneySpec]:
    """Return an empty user-journey list with a concrete type."""

    return []


def _empty_evidence_spec_list() -> list[AcceptanceEvidenceSpec]:
    """Return an empty evidence-spec list with a concrete type."""

    return []


class UserJourneySpec(BaseModel):
    """Observable user journey that must be proven before readiness claims."""

    model_config = ConfigDict(extra="forbid")

    journey_id: str
    actor: str
    goal: str
    steps: list[str] = Field(default_factory=_empty_string_list)
    expected_outcome: str
    evidence_refs: list[str] = Field(default_factory=_empty_string_list)


class AcceptanceEvidenceSpec(BaseModel):
    """Evidence requirement mapped to validation commands or concrete artifacts."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    requirement: str
    validation_commands: list[str] = Field(default_factory=_empty_string_list)
    artifact_paths: list[str] = Field(default_factory=_empty_string_list)


class ReadinessContract(BaseModel):
    """Product-readiness proof contract for one executable packet."""

    model_config = ConfigDict(extra="forbid")

    production_tier: ProductionTier = "prototype"
    product_surfaces: list[ProductSurface] = Field(default_factory=_empty_product_surfaces)
    target_users: list[str] = Field(default_factory=_empty_string_list)
    journeys: list[UserJourneySpec] = Field(default_factory=_empty_journey_list)
    evidence_requirements: list[AcceptanceEvidenceSpec] = Field(
        default_factory=_empty_evidence_spec_list
    )
    failure_modes: list[str] = Field(default_factory=_empty_string_list)
    notes: list[str] = Field(default_factory=_empty_string_list)


class WorkPacketRecord(LedgerModel):
    """Executable work-packet row."""

    record_type: Literal["work_packet"]
    work_id: str
    status: str
    title: str
    objective: str
    plan_revision: str | None = None
    authoritative_packet: bool = False
    dependencies: list[str] = Field(default_factory=list)
    handoff_target: str | None = None
    why_now: str | None = None
    deliverables: list[str] = Field(default_factory=_empty_string_list)
    acceptance_criteria: list[str] = Field(default_factory=_empty_string_list)
    allowed_write_paths: list[str] = Field(default_factory=_empty_string_list)
    forbidden_write_paths: list[str] = Field(default_factory=_empty_string_list)
    validation_commands: list[str] = Field(default_factory=_empty_string_list)
    branch_policy: str | None = None
    worktree_policy: str | None = None
    parallel_safe: bool = False
    parallelization_rationale: str | None = None
    worker_count_limit: int | None = None
    merge_priority: str | None = None
    integration_strategy: str | None = None
    stop_conditions: list[str] = Field(default_factory=_empty_string_list)
    escalation_questions: list[str] = Field(default_factory=_empty_string_list)
    supported_imperatives: list[str] = Field(default_factory=_empty_string_list)
    intent_refs: list[str] = Field(default_factory=_empty_string_list)
    done_evidence: list[str] = Field(default_factory=_empty_string_list)
    readiness_contract: ReadinessContract | None = None


class WorkStatusRecord(LedgerModel):
    """Work-status row for an existing work packet."""

    record_type: Literal["work_status"]
    work_id: str
    status: str
    summary: str
    plan_revision: str | None = None
    validation_state: str | None = None
    next_step: str | None = None
    actor: str | None = None
    validation_notes: list[str] = Field(default_factory=_empty_string_list)
    done_evidence: list[str] = Field(default_factory=_empty_string_list)


class WorkPacketUpdateRecord(LedgerModel):
    """Append-only update row for an existing work packet."""

    record_type: Literal["work_packet_update"]
    work_id: str
    status: str
    plan_revision: str | None = None
    summary: str | None = None
    title: str | None = None
    why_now: str | None = None
    allowed_write_paths: list[str] = Field(default_factory=_empty_string_list)
    forbidden_write_paths: list[str] = Field(default_factory=_empty_string_list)
    validation_commands: list[str] = Field(default_factory=_empty_string_list)
    readiness_contract: ReadinessContract | None = None
    superseded_by: list[str] = Field(default_factory=_empty_string_list)


class PlanRevisionRecord(LedgerModel):
    """Accepted plan-revision pointer for the authoritative packet set."""

    record_type: Literal["plan_revision"]
    plan_revision: str
    status: str
    summary: str | None = None
    authoritative_projection: str | None = None


ProgressRecord = Annotated[
    WorkPacketRecord | WorkStatusRecord | WorkPacketUpdateRecord | PlanRevisionRecord,
    Field(discriminator="record_type"),
]


class EventLedgerRecord(LedgerModel):
    """Generic event-ledger row used for optional runtime ledgers."""

    event: str
    status: str | None = None
    summary: str | None = None


class ValidationEvidenceRecord(LedgerModel):
    """Append-only validation evidence row used for reuse and readiness proof."""

    record_type: Literal["validation_evidence"]
    evidence_id: str
    work_id: str | None = None
    plan_revision: str | None = None
    tier: ValidationTier
    command_name: str
    display: str
    argv: list[str] = Field(default_factory=_empty_string_list)
    cwd: str
    returncode: int
    status: ValidationEvidenceStatus
    duration_seconds: float = 0.0
    fingerprint: str
    stdout_digest: str
    stderr_digest: str
    allowed_write_paths: list[str] = Field(default_factory=_empty_string_list)
    forbidden_write_paths: list[str] = Field(default_factory=_empty_string_list)
    artifact_paths: list[str] = Field(default_factory=_empty_string_list)
    reused_from_evidence_id: str | None = None


class WorktreeRecord(LedgerModel):
    """Durable worktree lifecycle row."""

    worktree_id: str
    work_id: str
    event: Literal["provision", "close"]
    status: Literal["active", "closed"]
    branch: str
    base_branch: str
    path: str
    wave_id: str | None = None
    merge_priority: str | None = None
    integration_strategy: str | None = None
    summary: str | None = None
    notes: list[str] = Field(default_factory=_empty_string_list)


class WorktreeBootstrapRecord(LedgerModel):
    """Legacy bootstrap row for an empty or newly seeded worktree ledger."""

    event: Literal["bootstrap"]
    status: str
    summary: str | None = None


WorktreeLedgerRecord = Annotated[
    WorktreeRecord | WorktreeBootstrapRecord,
    Field(discriminator="event"),
]


class CurrentIntentView(BaseModel):
    """Derived current intent for the active project."""

    generated_at: datetime
    plan_revision: str | None = None
    decision_id: str | None = None
    intent_id: str | None = None
    target_outcome: str | None = None
    desired_final_output: str | None = None
    purpose: str | None = None
    target_users: list[str] = Field(default_factory=_empty_string_list)
    primary_workflows: list[str] = Field(default_factory=_empty_string_list)
    failure_modes: list[str] = Field(default_factory=_empty_string_list)
    validation_expectations: list[str] = Field(default_factory=_empty_string_list)
    architecture_assumptions: list[str] = Field(default_factory=_empty_string_list)
    autonomy_boundaries: list[str] = Field(default_factory=_empty_string_list)
    qa_scope_input: str | None = None
    material_open_questions: list[str] = Field(default_factory=_empty_string_list)
    material_open_questions_recorded: bool = False
    readiness_posture: str | None = None
    accepted_defaults: list[str] = Field(default_factory=_empty_string_list)
    open_questions: list[str] = Field(default_factory=_empty_string_list)
    assumptions: list[str] = Field(default_factory=_empty_string_list)
    source_timestamp: datetime | None = None


class CurrentPacketView(BaseModel):
    """Derived packet state for the current plan."""

    work_id: str
    title: str
    status: str
    dependencies: list[str] = Field(default_factory=list)
    handoff_target: str | None = None
    authoritative_packet: bool = False


class CurrentPlanView(BaseModel):
    """Derived current plan view."""

    generated_at: datetime
    plan_revision: str | None = None
    packet_order: list[str] = Field(default_factory=_empty_string_list)
    packets: list[CurrentPacketView] = Field(default_factory=_empty_packet_list)


class CurrentWorkView(BaseModel):
    """Derived current work queues and active work."""

    generated_at: datetime
    active_work_ids: list[str] = Field(default_factory=_empty_string_list)
    ready_work_ids: list[str] = Field(default_factory=_empty_string_list)
    blocked_work_ids: list[str] = Field(default_factory=_empty_string_list)
    done_work_ids: list[str] = Field(default_factory=_empty_string_list)
    next_ready_work_id: str | None = None


class CurrentBlocker(BaseModel):
    """Derived blocker row for the current work state."""

    work_id: str
    summary: str
    source_timestamp: datetime


class CurrentBlockersView(BaseModel):
    """Derived current blockers."""

    generated_at: datetime
    blockers: list[CurrentBlocker] = Field(default_factory=_empty_blocker_list)


class StateSnapshot(BaseModel):
    """All derived current views for the canonical runtime state."""

    intent: CurrentIntentView
    plan: CurrentPlanView
    work: CurrentWorkView
    blockers: CurrentBlockersView


class CompatibilityBridgeManifest(BaseModel):
    """Manifest describing an explicit compatibility-bridge action."""

    generated_at: datetime
    mode: Literal["import_codex_memory", "export_codex_memory"]
    canonical_root: str
    compatibility_root: str
    copied_ledgers: dict[str, int] = Field(default_factory=dict)
    opt_in: bool = True
    notes: list[str] = Field(default_factory=_empty_string_list)


JsonObject = dict[str, Any]
