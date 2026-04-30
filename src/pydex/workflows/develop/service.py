"""Workflow service for the PyDex develop engine."""

from __future__ import annotations

import ctypes
import os
import shlex
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4

from pydex.evidence import (
    EvidencePosture,
    ReuseDecision,
    ValidationEvidenceService,
    build_validation_command_spec,
)
from pydex.models.state import (
    DecisionRecord,
    ProgressRecord,
    ReadinessContract,
    SessionRecord,
    StateSnapshot,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
    WorktreeRecord,
)
from pydex.readiness import (
    command_matches_requirement,
    intent_ambiguity_blockers,
    readiness_claimed,
)
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    read_worktree_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService
from pydex.toolchain import resolve_uv_command_prefix as _shared_resolve_uv_command_prefix
from pydex.workflows.develop.models import (
    DevelopActionReport,
    DevelopCommandReport,
    DevelopDecisionReport,
    DevelopInspectReport,
)

_ACTIVE_STATUSES = {"active", "in_progress"}
_DONE_STATUSES = {"completed", "done", "resolved"}
_DEVELOP_HANDOFFS = {"$develop", "pydex develop"}
_GIT_STATUS_UNAVAILABLE_NOTE = (
    "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
)
_SYSTEM_IGNORED_PATTERNS = (
    ".codex/**",
    ".codex-memory/**",
    ".pydex/**",
    ".cache/**",
    ".pytest_cache/**",
    ".mypy_cache/**",
    ".ruff_cache/**",
    "__pycache__/**",
    "**/__pycache__/**",
    ".coverage",
    ".coverage.*",
    "htmlcov/**",
)
_VALIDATION_COMMAND_TIMEOUT_SECONDS = 30 * 60
_VALIDATION_OUTPUT_LIMIT = 4000


@dataclass(frozen=True)
class DevelopExecutionContext:
    """Resolved develop packet plus any guardrail findings."""

    snapshot: StateSnapshot
    packet: WorkPacketRecord | None
    blocked_reasons: list[str]
    notes: list[str]
    changed_paths: list[str]


@dataclass(frozen=True)
class ValidationExecution:
    """One executed validation command."""

    name: str
    display: str
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    evidence_id: str | None = None
    reused_from_evidence_id: str | None = None
    evidence_status: str | None = None


class DevelopWorkflowService:
    """Inspect and mutate the native PyDex develop workflow."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        self.validation_reuse_enabled = True
        self.explain_reuse = False
        self.reuse_explanations: list[str] = []

    def inspect_current_work(self, work_id: str | None = None) -> DevelopInspectReport:
        """Inspect the current or requested develop packet."""

        context = self._resolve_context(work_id, read_only=True)
        packet = context.packet
        blocked_reasons = list(context.blocked_reasons)
        if packet is not None and packet.status in _DONE_STATUSES:
            blocked_reasons.append(f"{packet.work_id} is already complete.")
        if blocked_reasons or (packet is not None and packet.status == "blocked"):
            status = "blocked"
        elif packet is not None and packet.status in _ACTIVE_STATUSES:
            status = "active"
        else:
            status = "ready"
        posture = _evidence_posture(self.runtime.layout.project_root, packet)
        return DevelopInspectReport(
            status=status,
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            active_work_ids=list(context.snapshot.work.active_work_ids),
            target_work_id=packet.work_id if packet is not None else None,
            title=packet.title if packet is not None else None,
            packet_status=packet.status if packet is not None else None,
            objective=packet.objective if packet is not None else None,
            handoff_target=packet.handoff_target if packet is not None else None,
            branch_policy=packet.branch_policy if packet is not None else None,
            worktree_policy=packet.worktree_policy if packet is not None else None,
            parallel_safe=packet.parallel_safe if packet is not None else False,
            dependencies=list(packet.dependencies) if packet is not None else [],
            acceptance_criteria=(
                list(packet.acceptance_criteria) if packet is not None else []
            ),
            allowed_write_paths=list(packet.allowed_write_paths) if packet is not None else [],
            forbidden_write_paths=(
                list(packet.forbidden_write_paths) if packet is not None else []
            ),
            validation_commands=list(packet.validation_commands) if packet is not None else [],
            stop_conditions=list(packet.stop_conditions) if packet is not None else [],
            escalation_questions=(
                list(packet.escalation_questions) if packet is not None else []
            ),
            changed_paths=context.changed_paths,
            blocked_reasons=blocked_reasons,
            notes=context.notes,
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def start_current_work(self, work_id: str | None = None) -> DevelopActionReport:
        """Mark the current or requested develop packet as active."""

        context = self._resolve_context(work_id)
        if context.packet is None or context.blocked_reasons:
            return self._blocked_report(context, summary="Develop start is blocked.")

        packet = context.packet
        notes = list(context.notes)
        if packet.status in _DONE_STATUSES:
            return self._blocked_report(
                context,
                summary=f"{packet.work_id} is already complete.",
            )
        if packet.status in _ACTIVE_STATUSES:
            notes.append(f"{packet.work_id} is already active.")
            return DevelopActionReport(
                status="in_progress",
                project_root=str(self.runtime.layout.project_root),
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=packet.work_id,
                packet_status=packet.status,
                summary=f"{packet.work_id} is already active.",
                validation_state="pending",
                next_ready_work_id=context.snapshot.work.next_ready_work_id,
                notes=notes,
            )

        timestamp = _utc_now()
        progress_record = WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id=packet.work_id,
            status="in_progress",
            summary=f"Started {packet.work_id}: {packet.objective}",
            plan_revision=context.snapshot.plan.plan_revision,
            validation_state="pending",
            next_step="Implement within the packet guardrails, then rerun validation.",
            actor="pydex",
        )
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="develop_start",
            mode="develop",
            status="in_progress",
            summary=f"Started {packet.work_id}.",
            next_step="Implement within the packet guardrails, then validate.",
            cwd=str(self.runtime.layout.project_root),
            objective=packet.objective,
        )
        snapshot = self._append_state_updates(
            progress_records=[progress_record],
            session_records=[session_record],
        )
        notes.append(
            "Serial execution remains the active lane even if other packets are dependency-ready."
        )
        return DevelopActionReport(
            status="in_progress",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=snapshot.plan.plan_revision,
            work_id=packet.work_id,
            packet_status="in_progress",
            summary=f"Started {packet.work_id}.",
            validation_state="pending",
            next_ready_work_id=snapshot.work.next_ready_work_id,
            notes=notes,
        )

    def validate_current_work(
        self,
        work_id: str | None = None,
        *,
        reuse: bool = True,
        explain_reuse: bool = False,
    ) -> DevelopActionReport:
        """Run the packet validation commands without changing the progress status."""

        self.validation_reuse_enabled = reuse
        self.explain_reuse = explain_reuse
        context = self._resolve_context(work_id, require_owned_checkout=True)
        if context.packet is None or context.blocked_reasons:
            return self._blocked_report(context, summary="Develop validation is blocked.")

        packet = context.packet
        if packet.status in _DONE_STATUSES:
            return self._blocked_report(
                DevelopExecutionContext(
                    snapshot=context.snapshot,
                    packet=packet,
                    blocked_reasons=[f"{packet.work_id} is already complete."],
                    notes=context.notes,
                    changed_paths=context.changed_paths,
                ),
                summary=f"{packet.work_id} is already complete.",
            )
        results, blocked_reasons = self._run_validation_commands(packet)
        blocked_reasons.extend(
            _readiness_completion_blockers(
                packet,
                results,
                summary=None,
                done_evidence=[],
                project_root=self.runtime.layout.project_root,
                changed_paths=context.changed_paths,
            )
        )
        posture = _evidence_posture(self.runtime.layout.project_root, packet)
        timestamp = _utc_now()
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="develop_validate",
            mode="develop",
            status="failed" if blocked_reasons else "passed",
            summary=(
                f"Validation failed for {packet.work_id}."
                if blocked_reasons
                else f"Validation passed for {packet.work_id}."
            ),
            next_step=(
                "Fix the failed validation and rerun the packet harness."
                if blocked_reasons
                else "The packet is ready for completion or review."
            ),
            cwd=str(self.runtime.layout.project_root),
            objective=packet.objective,
        )
        self._append_state_updates(session_records=[session_record])
        return DevelopActionReport(
            status="blocked" if blocked_reasons else "validated",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=packet.work_id,
            packet_status=packet.status,
            summary=(
                f"Validation failed for {packet.work_id}."
                if blocked_reasons
                else f"Validation passed for {packet.work_id}."
            ),
            validation_state="failed" if blocked_reasons else "passed",
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            blocked_reasons=blocked_reasons,
            notes=[
                *context.notes,
                *_quality_gate_notes(results),
                *_reuse_notes(results),
                *self.reuse_explanations,
            ],
            validation_results=[_command_report(result) for result in results],
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def complete_current_work(
        self,
        *,
        summary: str,
        work_id: str | None = None,
        done_evidence: list[str] | None = None,
        reuse: bool = True,
        explain_reuse: bool = False,
    ) -> DevelopActionReport:
        """Complete the current or requested develop packet after validation passes."""

        self.validation_reuse_enabled = reuse
        self.explain_reuse = explain_reuse
        context = self._resolve_context(work_id, require_owned_checkout=True)
        if context.packet is None or context.blocked_reasons:
            return self._blocked_report(context, summary="Develop completion is blocked.")

        packet = context.packet
        if packet.status in _DONE_STATUSES:
            return self._blocked_report(
                context,
                summary=f"{packet.work_id} is already complete.",
            )

        progress_records: list[WorkStatusRecord] = []
        notes = list(context.notes)
        if packet.status not in _ACTIVE_STATUSES:
            scope_violations = self._scope_violations(packet, context.changed_paths)
            if scope_violations:
                return self._blocked_report(
                    DevelopExecutionContext(
                        snapshot=context.snapshot,
                        packet=packet,
                        blocked_reasons=[
                            "Changed files fall outside the selected packet scope: "
                            + ", ".join(sorted(scope_violations))
                        ],
                        notes=list(context.notes),
                        changed_paths=context.changed_paths,
                    ),
                    summary="Develop completion is blocked.",
                )
            progress_records.append(
                WorkStatusRecord(
                    timestamp=_utc_now(),
                    record_type="work_status",
                    work_id=packet.work_id,
                    status="in_progress",
                    summary=f"Implicitly started {packet.work_id} during completion.",
                    plan_revision=context.snapshot.plan.plan_revision,
                    validation_state="pending",
                    next_step="Run the packet validation and finalize the packet.",
                    actor="pydex",
                )
            )
            notes.append(
                "Completion implicitly activated the packet because it was not active yet."
            )

        results, blocked_reasons = self._run_validation_commands(packet)
        blocked_reasons.extend(
            _readiness_completion_blockers(
                packet,
                results,
                summary=summary,
                done_evidence=list(done_evidence or []),
                project_root=self.runtime.layout.project_root,
                changed_paths=context.changed_paths,
            )
        )
        posture = _evidence_posture(self.runtime.layout.project_root, packet)
        if blocked_reasons:
            timestamp = _utc_now()
            progress_records.append(
                WorkStatusRecord(
                    timestamp=timestamp,
                    record_type="work_status",
                    work_id=packet.work_id,
                    status="blocked",
                    summary=f"Validation failed while completing {packet.work_id}.",
                    plan_revision=context.snapshot.plan.plan_revision,
                    validation_state="failed",
                    next_step="Fix the failed validation commands before retrying completion.",
                    actor="pydex",
                    validation_notes=blocked_reasons,
                )
            )
            session_record = SessionRecord(
                timestamp=timestamp,
                session_id=_session_id(packet.work_id),
                event="develop_complete",
                mode="develop",
                status="blocked",
                summary=f"Completion blocked for {packet.work_id}.",
                next_step="Fix the failed validation commands before retrying completion.",
                cwd=str(self.runtime.layout.project_root),
                objective=packet.objective,
            )
            snapshot = self._append_state_updates(
                progress_records=progress_records,
                session_records=[session_record],
            )
            return DevelopActionReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                plan_revision=snapshot.plan.plan_revision,
                work_id=packet.work_id,
                packet_status="blocked",
                summary=f"Completion blocked for {packet.work_id}.",
                validation_state="failed",
                next_ready_work_id=snapshot.work.next_ready_work_id,
                blocked_reasons=blocked_reasons,
                notes=[
                    *notes,
                    *_quality_gate_notes(results),
                    *_reuse_notes(results),
                    *self.reuse_explanations,
                ],
                validation_results=[_command_report(result) for result in results],
                evidence_ready=posture.evidence_ready,
                missing_evidence=posture.missing_evidence,
                stale_evidence=posture.stale_evidence,
                reusable_evidence=posture.reusable_evidence,
            )

        evidence = list(done_evidence or [])
        evidence.extend(
            f"Passed validation: {result.display}" for result in results if result.returncode == 0
        )
        evidence.extend(
            f"Reused validation evidence: {result.reused_from_evidence_id} -> {result.display}"
            for result in results
            if result.reused_from_evidence_id is not None
        )
        timestamp = _utc_now()
        progress_records.append(
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id=packet.work_id,
                status="done",
                summary=summary,
                plan_revision=context.snapshot.plan.plan_revision,
                validation_state="passed",
                next_step="Advance to the next ready packet or review handoff.",
                actor="pydex",
                done_evidence=evidence,
            )
        )
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="develop_complete",
            mode="develop",
            status="done",
            summary=summary,
            next_step="Advance to the next ready packet or review handoff.",
            cwd=str(self.runtime.layout.project_root),
            objective=packet.objective,
        )
        snapshot = self._append_state_updates(
            progress_records=progress_records,
            session_records=[session_record],
        )
        return DevelopActionReport(
            status="done",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=snapshot.plan.plan_revision,
            work_id=packet.work_id,
            packet_status="done",
            summary=summary,
            validation_state="passed",
            next_ready_work_id=snapshot.work.next_ready_work_id,
            notes=[
                *notes,
                *_quality_gate_notes(results),
                *_reuse_notes(results),
                *self.reuse_explanations,
            ],
            done_evidence=evidence,
            validation_results=[_command_report(result) for result in results],
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def block_current_work(
        self,
        *,
        summary: str,
        reasons: list[str] | None = None,
        work_id: str | None = None,
    ) -> DevelopActionReport:
        """Append a blocked status for the current or requested develop packet."""

        context = self._resolve_context(work_id, require_owned_checkout=True)
        if context.packet is None:
            return self._blocked_report(context, summary="No develop packet is available to block.")
        if context.blocked_reasons:
            return self._blocked_report(context, summary="Develop block is blocked.")

        packet = context.packet
        if packet.status in _DONE_STATUSES:
            return self._blocked_report(
                context,
                summary=f"{packet.work_id} is already complete.",
            )
        blocked_reasons = [*context.blocked_reasons, *(reasons or [])]
        timestamp = _utc_now()
        progress_record = WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id=packet.work_id,
            status="blocked",
            summary=summary,
            plan_revision=context.snapshot.plan.plan_revision,
            validation_state="blocked",
            next_step="Resolve the blocker before resuming the packet.",
            actor="pydex",
            validation_notes=blocked_reasons,
        )
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="develop_block",
            mode="develop",
            status="blocked",
            summary=summary,
            next_step="Resolve the blocker before resuming the packet.",
            cwd=str(self.runtime.layout.project_root),
            objective=packet.objective,
        )
        snapshot = self._append_state_updates(
            progress_records=[progress_record],
            session_records=[session_record],
        )
        return DevelopActionReport(
            status="blocked",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=snapshot.plan.plan_revision,
            work_id=packet.work_id,
            packet_status="blocked",
            summary=summary,
            validation_state="blocked",
            next_ready_work_id=snapshot.work.next_ready_work_id,
            blocked_reasons=blocked_reasons,
            notes=list(context.notes),
        )

    def record_decision(
        self,
        *,
        kind: str,
        summary: str,
        rationale: list[str],
        consequences: list[str] | None = None,
        work_id: str | None = None,
    ) -> DevelopDecisionReport:
        """Append a durable decision-log row scoped to the active develop context."""

        context = self._resolve_context(work_id)
        packet = context.packet
        if packet is None:
            return DevelopDecisionReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=packet.work_id if packet is not None else None,
                kind=kind,
                summary="Develop decision is blocked.",
                rationale=list(rationale),
                consequences=list(consequences or []),
                blocked_reasons=list(context.blocked_reasons),
                notes=list(context.notes),
            )
        worktree_blocker = self._worktree_checkout_blocker(packet)
        if context.blocked_reasons or worktree_blocker is not None:
            blocked_reasons = list(context.blocked_reasons)
            if worktree_blocker is not None:
                blocked_reasons.append(worktree_blocker)
            return DevelopDecisionReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=packet.work_id,
                kind=kind,
                summary="Develop decision is blocked.",
                rationale=list(rationale),
                consequences=list(consequences or []),
                blocked_reasons=blocked_reasons,
                notes=list(context.notes),
            )
        if packet.status in _DONE_STATUSES:
            return DevelopDecisionReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=packet.work_id,
                kind=kind,
                summary=f"{packet.work_id} is already complete.",
                rationale=list(rationale),
                consequences=list(consequences or []),
                blocked_reasons=[f"{packet.work_id} is already complete."],
                notes=list(context.notes),
            )
        decision_id = _decision_id(kind)
        timestamp = _utc_now()
        decision_record = DecisionRecord(
            timestamp=timestamp,
            decision_id=decision_id,
            status="accepted",
            kind=kind,
            plan_revision=context.snapshot.plan.plan_revision,
            intent_id=context.snapshot.intent.intent_id,
            summary=summary,
            rationale=list(rationale),
            consequences=list(consequences or []),
            target_outcome=context.snapshot.intent.target_outcome,
            desired_final_output=context.snapshot.intent.desired_final_output,
            purpose=context.snapshot.intent.purpose,
        )
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="develop_decision",
            mode="develop",
            status="recorded",
            summary=summary,
            next_step="Continue the active packet using the recorded decision.",
            cwd=str(self.runtime.layout.project_root),
            objective=packet.objective,
        )
        self._append_state_updates(
            decision_records=[decision_record],
            session_records=[session_record],
        )
        return DevelopDecisionReport(
            status="recorded",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=packet.work_id,
            decision_id=decision_id,
            kind=kind,
            summary=summary,
            rationale=list(rationale),
            consequences=list(consequences or []),
            notes=list(context.notes),
        )

    def _resolve_context(
        self,
        work_id: str | None,
        *,
        require_develop_packet: bool = True,
        require_owned_checkout: bool = False,
        read_only: bool = False,
    ) -> DevelopExecutionContext:
        snapshot = (
            self.runtime.derive_current_views_read_only()
            if read_only
            else self.runtime.derive_current_views()
        )
        progress = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        packets = self._current_packets(snapshot, progress)
        blocked_reasons: list[str] = []
        notes: list[str] = []

        if len(snapshot.work.active_work_ids) > 1:
            blocked_reasons.append(
                "Multiple active work packets exist. Resolve packet authority ambiguity first."
            )
        target_packet = self._select_packet(work_id, snapshot, packets, blocked_reasons)
        changed_paths, change_notes = self._collect_changed_paths()
        notes.extend(change_notes)
        if _GIT_STATUS_UNAVAILABLE_NOTE in change_notes:
            blocked_reasons.append(
                "Git status is unavailable, so PyDex cannot enforce packet write boundaries safely."
            )

        if target_packet is None:
            if not blocked_reasons:
                blocked_reasons.append("No develop-target packet is currently active or ready.")
            return DevelopExecutionContext(
                snapshot=snapshot,
                packet=None,
                blocked_reasons=blocked_reasons,
                notes=notes,
                changed_paths=changed_paths,
            )

        if require_develop_packet and target_packet.handoff_target not in _DEVELOP_HANDOFFS:
            blocked_reasons.append(
                f"{target_packet.work_id} does not hand off through the native develop workflow."
            )
        blocked_reasons.extend(intent_ambiguity_blockers(snapshot.intent))
        if not self._dependencies_satisfied(target_packet, snapshot):
            blocked_reasons.append(
                f"{target_packet.work_id} has unresolved dependencies and cannot start yet."
            )
        if require_owned_checkout:
            worktree_blocker = self._worktree_checkout_blocker(target_packet)
            if worktree_blocker is not None:
                blocked_reasons.append(worktree_blocker)

        changed_paths = self._scope_candidate_paths(
            progress=progress,
            packet=target_packet,
            changed_paths=changed_paths,
            selected_revision=snapshot.plan.plan_revision,
            notes=notes,
        )

        if target_packet.status in _ACTIVE_STATUSES:
            violations = [
                path
                for path in changed_paths
                if not _is_ignored_system_path(path)
                and (
                    _matches_any(
                        path,
                        target_packet.forbidden_write_paths,
                        self.runtime.layout.project_root,
                    )
                    or not _matches_any(
                        path,
                        target_packet.allowed_write_paths,
                        self.runtime.layout.project_root,
                    )
                )
            ]
            if violations:
                blocked_reasons.append(
                    "Changed files fall outside the selected packet scope: "
                    + ", ".join(sorted(violations))
                )
        elif any(not _is_ignored_system_path(path) for path in changed_paths):
            notes.append(
                "Pre-existing dirty files do not block a ready packet; scope checks tighten "
                "after the packet becomes active."
            )

        if target_packet.worktree_policy == "recommended":
            notes.append("This packet recommends worktree isolation if the repo becomes crowded.")

        return DevelopExecutionContext(
            snapshot=snapshot,
            packet=target_packet,
            blocked_reasons=blocked_reasons,
            notes=notes,
            changed_paths=changed_paths,
        )

    def _scope_violations(
        self,
        packet: WorkPacketRecord,
        changed_paths: Sequence[str],
    ) -> list[str]:
        """Return the changed paths that violate the packet write scope."""

        return [
            path
            for path in changed_paths
            if not _is_ignored_system_path(path)
            and (
                _matches_any(
                    path,
                    packet.forbidden_write_paths,
                    self.runtime.layout.project_root,
                )
                or not _matches_any(
                    path,
                    packet.allowed_write_paths,
                    self.runtime.layout.project_root,
                )
            )
        ]

    def _scope_candidate_paths(
        self,
        *,
        progress: Sequence[object],
        packet: WorkPacketRecord,
        changed_paths: list[str],
        selected_revision: str | None,
        notes: list[str],
    ) -> list[str]:
        if packet.status not in _ACTIVE_STATUSES:
            return changed_paths
        active_since = self._latest_active_timestamp(
            progress,
            work_id=packet.work_id,
            selected_revision=selected_revision,
        )
        if active_since is None:
            return changed_paths
        filtered = [
            path
            for path in changed_paths
            if _path_changed_after_marker(
                self.runtime.layout.project_root,
                path,
                active_since,
            )
        ]
        ignored_count = len(changed_paths) - len(filtered)
        if ignored_count > 0:
            notes.append(
                "Scope checks ignored pre-existing dirty files that predate the active packet."
            )
        return filtered

    def _current_packets(
        self,
        snapshot: StateSnapshot,
        progress: Sequence[ProgressRecord],
    ) -> list[WorkPacketRecord]:
        return materialize_current_packets(snapshot, progress)

    def _updates_by_work_id(
        self,
        progress: Sequence[object],
        *,
        current_work_ids: set[str],
        selected_revision: str | None,
    ) -> dict[str, list[WorkPacketUpdateRecord]]:
        updates_by_work_id: dict[str, list[WorkPacketUpdateRecord]] = {}
        for record in progress:
            if not isinstance(record, WorkPacketUpdateRecord):
                continue
            if record.work_id not in current_work_ids:
                continue
            priority = _revision_priority(record.plan_revision, selected_revision)
            if priority == 0:
                continue
            updates_by_work_id.setdefault(record.work_id, []).append(record)
        return updates_by_work_id

    def _latest_active_timestamp(
        self,
        progress: Sequence[object],
        *,
        work_id: str,
        selected_revision: str | None,
    ) -> datetime | None:
        latest: datetime | None = None
        latest_priority = -1
        for record in progress:
            if not isinstance(record, WorkStatusRecord):
                continue
            if record.work_id != work_id or record.status not in _ACTIVE_STATUSES:
                continue
            priority = _revision_priority(record.plan_revision, selected_revision)
            if priority == 0:
                continue
            if priority < latest_priority:
                continue
            latest = record.timestamp
            latest_priority = priority
        return latest

    def _select_packet(
        self,
        work_id: str | None,
        snapshot: StateSnapshot,
        packets: list[WorkPacketRecord],
        blocked_reasons: list[str],
    ) -> WorkPacketRecord | None:
        packets_by_id = {packet.work_id: packet for packet in packets}
        if work_id is not None:
            packet = packets_by_id.get(work_id)
            if packet is None:
                blocked_reasons.append(
                    f"{work_id} is not part of the current executable packet set."
                )
                return None
            if (
                snapshot.work.active_work_ids
                and packet.work_id not in snapshot.work.active_work_ids
            ):
                blocked_reasons.append(
                    "Another packet is already active. Resolve or finish the active lane first."
                )
            return packet
        if len(snapshot.work.active_work_ids) == 1:
            return packets_by_id.get(snapshot.work.active_work_ids[0])
        if snapshot.work.active_work_ids:
            return None
        if snapshot.work.next_ready_work_id is not None:
            return packets_by_id.get(snapshot.work.next_ready_work_id)
        return None

    def _worktree_checkout_blocker(self, packet: WorkPacketRecord) -> str | None:
        """Block mutating packet actions when a worktree-owned lane runs from the wrong root."""

        active_entry = self._active_worktree_entry(packet.work_id)
        if active_entry is None:
            return None
        expected_root = Path(active_entry.path).resolve()
        current_root = self.runtime.layout.project_root.resolve()
        if current_root == expected_root:
            return None
        return (
            f"{packet.work_id} is assigned to an active worktree at {expected_root}. "
            "Run the develop command from that checkout instead of the current repo root."
        )

    def _active_worktree_entry(self, work_id: str) -> WorktreeRecord | None:
        """Return the latest active worktree ledger entry for one packet."""

        latest_by_id: dict[str, WorktreeRecord] = {}
        for entry in read_worktree_ledger(self.runtime.layout.ledger_path("worktree-ledger")):
            if not isinstance(entry, WorktreeRecord):
                continue
            latest_by_id[entry.work_id] = entry
        latest_entry = latest_by_id.get(work_id)
        if latest_entry is None or latest_entry.status != "active":
            return None
        return latest_entry

    def _dependencies_satisfied(
        self,
        packet: WorkPacketRecord,
        snapshot: StateSnapshot,
    ) -> bool:
        done_work_ids = set(snapshot.work.done_work_ids)
        return all(dependency in done_work_ids for dependency in packet.dependencies)

    def _run_validation_commands(
        self,
        packet: WorkPacketRecord,
    ) -> tuple[list[ValidationExecution], list[str]]:
        self.reuse_explanations = []
        if not packet.validation_commands:
            return [], [f"{packet.work_id} has no validation commands to run."]

        results: list[ValidationExecution] = []
        blocked_reasons: list[str] = []
        uv_command_prefix = _resolve_uv_command_prefix(self.runtime.layout.project_root)
        evidence_service = ValidationEvidenceService(self.runtime.layout.project_root)
        for index, display in enumerate(packet.validation_commands, start=1):
            argv = _materialize_validation_command(
                _split_command(display),
                uv_command_prefix=uv_command_prefix,
            )
            if argv is None:
                return results, ["uv is not installed locally. Install it before validating."]
            command_name = _validation_name(argv, index)
            spec = build_validation_command_spec(
                work_id=packet.work_id,
                plan_revision=packet.plan_revision,
                tier="packet",
                command_name=command_name,
                display=display,
                argv=argv,
                cwd=self.runtime.layout.project_root,
                allowed_write_paths=list(packet.allowed_write_paths),
                forbidden_write_paths=list(packet.forbidden_write_paths),
                artifact_paths=_artifact_paths_for_command(command_name),
            )
            if self.validation_reuse_enabled:
                decision = evidence_service.find_reusable(spec)
                if self.explain_reuse:
                    self.reuse_explanations.append(
                        _reuse_decision_note(display=display, decision=decision)
                    )
                if decision.reusable:
                    record = evidence_service.record_reuse(spec, decision)
                    results.append(
                        ValidationExecution(
                            name=command_name,
                            display=display,
                            argv=argv,
                            returncode=0,
                            stdout="",
                            stderr="",
                            evidence_id=record.evidence_id,
                            reused_from_evidence_id=record.reused_from_evidence_id,
                            evidence_status=record.status,
                        )
                    )
                    continue
            started_at = time.monotonic()
            try:
                completed = subprocess.run(
                    argv,
                    cwd=self.runtime.layout.project_root,
                    capture_output=True,
                    text=True,
                    check=False,
                    shell=False,
                    timeout=_VALIDATION_COMMAND_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired as exc:
                result = ValidationExecution(
                    name=command_name,
                    display=display,
                    argv=argv,
                    returncode=-9,
                    stdout=_command_output_text(exc.stdout),
                    stderr=f"Timed out after {_VALIDATION_COMMAND_TIMEOUT_SECONDS} seconds.",
                )
                record = evidence_service.record_execution(
                    spec,
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                    duration_seconds=time.monotonic() - started_at,
                    status="blocked",
                )
                result = replace(
                    result,
                    evidence_id=record.evidence_id,
                    evidence_status=record.status,
                )
                results.append(result)
                blocked_reasons.append(_validation_failure_reason(result, display))
                break
            except OSError as exc:
                result = ValidationExecution(
                    name=command_name,
                    display=display,
                    argv=argv,
                    returncode=-127,
                    stdout="",
                    stderr=f"Could not start validation command `{display}`: {exc}",
                )
                record = evidence_service.record_execution(
                    spec,
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                    duration_seconds=time.monotonic() - started_at,
                    status="blocked",
                )
                result = replace(
                    result,
                    evidence_id=record.evidence_id,
                    evidence_status=record.status,
                )
                results.append(result)
                blocked_reasons.append(result.stderr)
                break
            result = ValidationExecution(
                name=command_name,
                display=display,
                argv=argv,
                returncode=completed.returncode,
                stdout=completed.stdout[-_VALIDATION_OUTPUT_LIMIT:],
                stderr=completed.stderr[-_VALIDATION_OUTPUT_LIMIT:],
            )
            record = evidence_service.record_execution(
                spec,
                returncode=result.returncode,
                stdout=result.stdout,
                stderr=result.stderr,
                duration_seconds=time.monotonic() - started_at,
            )
            result = replace(
                result,
                evidence_id=record.evidence_id,
                evidence_status=record.status,
            )
            results.append(result)
            if record.status == "blocked":
                blocked_reasons.append(_validation_evidence_blocked_reason(display))
                break
            if completed.returncode != 0:
                blocked_reasons.append(_validation_failure_reason(result, display))
                break
        return results, blocked_reasons

    def _collect_changed_paths(self) -> tuple[list[str], list[str]]:
        git_command = [
            "git",
            "status",
            "--porcelain=v1",
            "--untracked-files=all",
            "--no-renames",
            "-z",
        ]
        try:
            completed = subprocess.run(
                git_command,
                cwd=self.runtime.layout.project_root,
                capture_output=True,
                text=False,
                check=False,
                shell=False,
            )
        except OSError:
            return [], [_GIT_STATUS_UNAVAILABLE_NOTE]
        if completed.returncode != 0 or completed.stderr:
            return [], [
                _GIT_STATUS_UNAVAILABLE_NOTE
            ]
        raw_entries = completed.stdout.decode("utf-8", errors="surrogateescape").split("\0")
        changed_paths: list[str] = []
        for entry in raw_entries:
            if not entry or len(entry) < 4:
                continue
            changed_paths.append(_normalize_relative_path(entry[3:]))
        return changed_paths, []

    def _append_state_updates(
        self,
        *,
        progress_records: list[WorkStatusRecord] | None = None,
        session_records: list[SessionRecord] | None = None,
        decision_records: list[DecisionRecord] | None = None,
    ) -> StateSnapshot:
        progress_path = self.runtime.layout.ledger_path("progress-ledger")
        session_path = self.runtime.layout.ledger_path("session-ledger")
        decision_path = self.runtime.layout.ledger_path("decision-log")

        progress_ledger = read_progress_ledger(progress_path)
        session_ledger = read_session_ledger(session_path)
        decision_ledger = read_decision_ledger(decision_path)

        if progress_records:
            progress_ledger.extend(progress_records)
        if session_records:
            session_ledger.extend(session_records)
        if decision_records:
            decision_ledger.extend(decision_records)

        write_model_ledgers_atomically(
            [
                (progress_path, progress_ledger),
                (session_path, session_ledger),
                (decision_path, decision_ledger),
            ]
        )
        return self.runtime.write_current_views()

    def _blocked_report(
        self,
        context: DevelopExecutionContext,
        *,
        summary: str,
    ) -> DevelopActionReport:
        posture = _evidence_posture(self.runtime.layout.project_root, context.packet)
        return DevelopActionReport(
            status="blocked",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=context.packet.work_id if context.packet is not None else None,
            packet_status=context.packet.status if context.packet is not None else None,
            summary=summary,
            validation_state="blocked",
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            blocked_reasons=context.blocked_reasons,
            notes=context.notes,
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )


def _command_report(result: ValidationExecution) -> DevelopCommandReport:
    """Convert a validation execution into a public report model."""

    return DevelopCommandReport(
        name=result.name,
        display=result.display,
        argv=list(result.argv),
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        evidence_id=result.evidence_id,
        reused_from_evidence_id=result.reused_from_evidence_id,
        evidence_status=result.evidence_status,
    )


def _quality_gate_notes(results: Sequence[ValidationExecution]) -> list[str]:
    """Return artifact notes for PyPlexity validation when it ran."""

    if any(result.name == "quality_gate" for result in results):
        return ["PyPlexity JSON artifact: .pydex/artifacts/pyplexity.json"]
    return []


def _reuse_notes(results: Sequence[ValidationExecution]) -> list[str]:
    """Return evidence reuse notes for public workflow reports."""

    return [
        f"Reused validation evidence {result.reused_from_evidence_id} for {result.display}."
        for result in results
        if result.reused_from_evidence_id is not None
    ]


def _reuse_decision_note(*, display: str, decision: ReuseDecision) -> str:
    """Return one public explanation for a validation reuse decision."""

    reason = "; ".join(decision.reasons) if decision.reasons else "No reason recorded."
    prefix = "Reuse available" if decision.reusable else "Reuse unavailable"
    return f"{prefix} for {display}: {reason}"


def _evidence_posture(project_root: Path, packet: WorkPacketRecord | None) -> EvidencePosture:
    """Return compact evidence posture for one optional develop packet."""

    if packet is None:
        return ValidationEvidenceService(project_root).posture_for_packets([])
    return ValidationEvidenceService(project_root).posture_for_packets([packet])


def _artifact_paths_for_command(command_name: str) -> list[str]:
    """Return known artifact paths for validation commands that produce files."""

    if command_name == "quality_gate":
        return [".pydex/artifacts/pyplexity.json"]
    return []


def _readiness_completion_blockers(
    packet: WorkPacketRecord,
    results: Sequence[ValidationExecution],
    *,
    summary: str | None,
    done_evidence: Sequence[str],
    project_root: Path,
    changed_paths: Sequence[str],
) -> list[str]:
    """Return readiness blockers for develop validation or completion."""

    contract = packet.readiness_contract
    summary_text = " ".join([summary or "", *done_evidence]).casefold()
    if contract is None:
        if readiness_claimed(summary_text):
            return [
                (
                    f"{packet.work_id} has no readiness contract but the completion summary "
                    "claims QA-ready, production-ready, business-ready, or guided UX status."
                )
            ]
        return []
    if contract.production_tier == "prototype" and readiness_claimed(summary_text):
        return [
            (
                f"{packet.work_id} is marked prototype but the completion summary claims "
                "QA-ready, production-ready, business-ready, or guided UX status."
            )
        ]
    if contract.production_tier == "prototype":
        return []

    blockers: list[str] = []
    satisfied_evidence_ids: set[str] = set()
    missing_evidence_ids: set[str] = set()
    evidence_ids = {requirement.evidence_id for requirement in contract.evidence_requirements}
    if not contract.evidence_requirements:
        blockers.append(f"{packet.work_id} has no mapped readiness evidence requirements.")
    if not contract.journeys:
        blockers.append(f"{packet.work_id} has no mapped readiness journeys.")
    for requirement in contract.evidence_requirements:
        command_ok = (
            bool(requirement.validation_commands)
            and any(
                result.returncode == 0
                and result.evidence_status in {"passed", "reused"}
                and any(
                    command_matches_requirement(command, result.display)
                    for command in requirement.validation_commands
                )
                for result in results
            )
        )
        artifact_ok = (
            bool(requirement.artifact_paths)
            and any(
                _readiness_artifact_exists(
                    project_root,
                    path,
                    changed_paths=changed_paths,
                )
                for path in requirement.artifact_paths
            )
        )
        if not command_ok and not artifact_ok:
            missing_evidence_ids.add(requirement.evidence_id)
            blockers.append(
                "Readiness evidence is missing or stale for "
                f"{packet.work_id}:{requirement.evidence_id}."
            )
        else:
            satisfied_evidence_ids.add(requirement.evidence_id)
    if "ui" in contract.product_surfaces and not contract.journeys:
        blockers.append(f"{packet.work_id} has UI readiness scope without journey evidence.")
    for journey in contract.journeys:
        if not journey.evidence_refs:
            blockers.append(
                f"{packet.work_id}:{journey.journey_id} has no mapped journey evidence."
            )
            continue
        missing_refs = [ref for ref in journey.evidence_refs if ref not in evidence_ids]
        if missing_refs:
            blockers.append(
                f"{packet.work_id}:{journey.journey_id} references unknown evidence "
                f"{', '.join(missing_refs)}."
            )
            continue
        stale_refs = [
            ref
            for ref in journey.evidence_refs
            if ref not in satisfied_evidence_ids and ref not in missing_evidence_ids
        ]
        if stale_refs:
            blockers.append(
                f"{packet.work_id}:{journey.journey_id} references missing or stale "
                f"evidence {', '.join(stale_refs)}."
            )
    if _requires_recovery_proof(contract) and not _has_recovery_proof(
        contract,
        results,
        project_root=project_root,
        changed_paths=changed_paths,
    ):
        blockers.append(f"{packet.work_id} has no mapped readiness recovery proof.")
    return blockers


def _readiness_artifact_exists(
    project_root: Path,
    path: str,
    *,
    changed_paths: Sequence[str],
) -> bool:
    """Return whether a readiness artifact exists and belongs to the packet changes."""

    normalized = path.strip().replace("\\", "/")
    artifact_path = Path(normalized)
    if artifact_path.is_absolute() or ".." in artifact_path.parts:
        return False
    changed = {entry.replace("\\", "/") for entry in changed_paths}
    if any(marker in normalized for marker in ("*", "?", "[")):
        for match in project_root.glob(normalized):
            resolved_match = match.resolve(strict=False)
            try:
                resolved_match.relative_to(project_root.resolve(strict=False))
            except ValueError:
                continue
            relative_match = match.relative_to(project_root).as_posix()
            if match.is_file() and relative_match in changed:
                return True
        return False
    resolved = (project_root / artifact_path).resolve(strict=False)
    root = project_root.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError:
        return False
    return resolved.is_file() and normalized in changed


def _requires_recovery_proof(contract: ReadinessContract) -> bool:
    """Return whether a readiness contract names error or recovery failure modes."""

    text = " ".join(contract.failure_modes).casefold()
    return "error" in text or "recover" in text or "recovery" in text


def _has_recovery_proof(
    contract: ReadinessContract,
    results: Sequence[ValidationExecution],
    *,
    project_root: Path,
    changed_paths: Sequence[str],
) -> bool:
    """Return whether mapped evidence appears to prove recovery behavior."""

    for requirement in contract.evidence_requirements:
        lowered = requirement.requirement.casefold()
        if "error" not in lowered and "recover" not in lowered and "recovery" not in lowered:
            continue
        command_ok = any(
            result.returncode == 0
            and result.evidence_status in {"passed", "reused"}
            and any(
                command_matches_requirement(command, result.display)
                for command in requirement.validation_commands
            )
            for result in results
        )
        artifact_ok = any(
            _readiness_artifact_exists(
                project_root,
                path,
                changed_paths=changed_paths,
            )
            for path in requirement.artifact_paths
        )
        if command_ok or artifact_ok:
            return True
    return False


def _validation_evidence_blocked_reason(display: str) -> str:
    """Return a fail-closed message for incomplete validation evidence."""

    return (
        f"Validation evidence for `{display}` could not be fingerprinted completely; "
        "rerun after all required inputs and artifacts are available."
    )


def _revision_priority(record_revision: str | None, selected_revision: str | None) -> int:
    """Return revision-match priority for packet updates."""

    if selected_revision is None:
        return 1
    if record_revision == selected_revision:
        return 2
    if record_revision is None:
        return 1
    return 0


def _validation_name(argv: list[str], index: int) -> str:
    """Infer a stable validation label from an argv vector."""

    lowered = [part.lower() for part in argv]
    if "pytest" in lowered:
        return "tests"
    if "pyright" in lowered:
        return "typecheck"
    if "ruff" in lowered and "check" in lowered:
        return "lint"
    if "pip-audit" in lowered:
        return "dependency_audit"
    if "pyplexity" in lowered and "check" in lowered:
        return "quality_gate"
    return f"validation_{index}"


def _validation_failure_reason(result: ValidationExecution, display: str) -> str:
    """Return a public blocker message for a failed validation command."""

    if result.returncode == -9:
        return (
            f"{result.name} timed out after {_VALIDATION_COMMAND_TIMEOUT_SECONDS} seconds: "
            f"{display}"
        )
    if result.name == "quality_gate":
        if result.returncode == 1:
            return f"quality_gate failed with exit code 1: {display}"
        if result.returncode == 2:
            return f"quality_gate config/runtime error with exit code 2: {display}"
    return f"{result.name} failed with exit code {result.returncode}: {display}"


def _command_output_text(value: bytes | str | None) -> str:
    """Return a bounded text representation of subprocess timeout output."""

    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")[-_VALIDATION_OUTPUT_LIMIT:]
    return value[-_VALIDATION_OUTPUT_LIMIT:]


def _split_command(command: str) -> list[str]:
    """Split a packet validation command into a subprocess argv vector."""

    if os.name != "nt":
        return shlex.split(command)

    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    shell32.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    argc = ctypes.c_int()
    argv_pointer = shell32.CommandLineToArgvW(
        command,
        ctypes.byref(argc),
    )
    if not argv_pointer:
        message = f"Could not parse validation command on Windows: {command}"
        raise ValueError(message)
    try:
        return [argv_pointer[index] for index in range(argc.value)]
    finally:
        kernel32.LocalFree(argv_pointer)


def _resolve_uv_command_prefix(project_root: Path | None = None) -> tuple[str, ...] | None:
    """Resolve the executable prefix that should own `uv` commands."""

    return _shared_resolve_uv_command_prefix(untrusted_root=project_root)


def _materialize_validation_command(
    argv: list[str],
    *,
    uv_command_prefix: tuple[str, ...] | None,
) -> list[str] | None:
    """Translate `uv ...` commands into the locally resolved executable prefix."""

    if not argv or argv[0] != "uv":
        return argv
    if uv_command_prefix is None:
        return None
    return [*uv_command_prefix, *argv[1:]]


def _matches_any(relative_path: str, patterns: list[str], project_root: Path) -> bool:
    """Return whether a path matches any packet pattern."""

    absolute_path = (project_root / relative_path).resolve().as_posix()
    for pattern in patterns:
        normalized = pattern.replace("\\", "/")
        candidate = absolute_path if _is_absolute_pattern(normalized) else relative_path
        if fnmatchcase(candidate, normalized):
            return True
    return False


def _is_absolute_pattern(pattern: str) -> bool:
    """Return whether a packet pattern is absolute."""

    return ":" in pattern[:3] or pattern.startswith("/")


def _is_ignored_system_path(relative_path: str) -> bool:
    """Return whether a changed path belongs to runtime or tool byproducts."""

    return any(fnmatchcase(relative_path, pattern) for pattern in _SYSTEM_IGNORED_PATTERNS)


def _normalize_relative_path(path: str) -> str:
    """Normalize a repository-relative path for glob checks."""

    return path.replace("\\", "/")


def _path_changed_after_marker(project_root: Path, relative_path: str, marker: datetime) -> bool:
    """Return whether a changed path should count for the current active packet."""

    target_path = project_root / relative_path
    if not target_path.exists():
        return True
    tolerance_seconds = 1.0
    return target_path.stat().st_mtime >= (marker.timestamp() - tolerance_seconds)


def _session_id(work_id: str) -> str:
    """Build a stable-enough session identifier for a develop action."""

    return (
        f"sess-develop-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _decision_id(kind: str) -> str:
    """Build a durable decision identifier."""

    normalized_kind = "".join(
        character if character.isalnum() else "-"
        for character in kind.lower().strip()
    ).strip("-")
    return (
        f"dec-{normalized_kind}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%SZ').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
