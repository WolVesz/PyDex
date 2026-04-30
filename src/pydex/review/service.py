"""Workflow service for the native PyDex review runtime."""

from __future__ import annotations

import ast
import ctypes
import glob
import os
import re
import shlex
import subprocess
import time
import tokenize
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from io import StringIO
from pathlib import Path
from typing import cast
from uuid import uuid4

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    try:
        import tomli as tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:  # pragma: no cover - optional fallback
        tomllib = None  # type: ignore[assignment]

from pydex.evidence import (
    EvidencePosture,
    ReuseDecision,
    ValidationCommandSpec,
    ValidationEvidenceService,
    build_validation_command_spec,
)
from pydex.models.state import (
    AcceptanceEvidenceSpec,
    ProgressRecord,
    ReadinessContract,
    SessionRecord,
    StateSnapshot,
    ValidationTier,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.readiness import (
    command_matches_requirement,
    intent_ambiguity_blockers,
    readiness_claimed,
)
from pydex.review.models import (
    ReviewCommandReport,
    ReviewerOutcome,
    ReviewFinding,
    ReviewHistoryReport,
    ReviewInspectReport,
    ReviewPassRecord,
    ReviewPrepareReport,
    ReviewRunReport,
)
from pydex.state.ledger import (
    read_model_ledger,
    read_progress_ledger,
    read_session_ledger,
    serialize_model_ledger,
    write_json_document,
    write_model_ledgers_atomically,
    write_text_documents_atomically,
)
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService
from pydex.toolchain import resolve_uv_command_prefix as _shared_resolve_uv_command_prefix

_REVIEW_HANDOFFS = {"$recursive-review-qa", "pydex review"}
_DONE_STATUSES = {"completed", "done", "resolved"}
_ACTIVE_STATUSES = {"active", "in_progress"}
_BASE_MANDATORY_VALIDATION_MARKERS = ("pytest", "pyright", "ruff", "pip-audit")
_VALIDATION_COMMAND_TIMEOUT_SECONDS = 30 * 60
_VALIDATION_OUTPUT_LIMIT = 4000
_GIT_STATUS_UNAVAILABLE_NOTE = (
    "Git status was unavailable; artifact-only readiness evidence cannot be treated as "
    "fresh unless a validation command produced it."
)
_REVIEWER_ROLES = (
    "Plan Scope Guard",
    "Solution Architect",
    "Software Engineer",
    "Development Engineer",
    "Testing Expert",
    "Code Optimization Expert",
    "Python Expert",
)
_REVIEW_BLOCKING_CLASSIFICATIONS = {"in_scope", "scope_creep", "needs_user_decision"}
_SCOPE_GUARD_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
_SCOPE_GUARD_STOPWORDS = {
    "a",
    "and",
    "app",
    "accepted",
    "behavior",
    "build",
    "complete",
    "deliver",
    "durable",
    "encode",
    "engine",
    "final",
    "for",
    "implement",
    "native",
    "packet",
    "pydex",
    "repo",
    "runtime",
    "service",
    "ship",
    "surface",
    "the",
    "to",
    "workflow",
}
_SYSTEM_SCOPE_IGNORES = (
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


@dataclass(frozen=True)
class ReviewValidationExecution:
    """One executed validation command for review harness gating."""

    name: str
    display: str
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    evidence_id: str | None = None
    reused_from_evidence_id: str | None = None
    evidence_status: str | None = None


@dataclass(frozen=True)
class ReviewExecutionContext:
    """Resolved review packet and its dependency-backed review scope."""

    snapshot: StateSnapshot
    packet: WorkPacketRecord | None
    scope_packets: list[WorkPacketRecord]
    release_signoff_scope: bool
    blocked_reasons: list[str]
    notes: list[str]
    artifact_patterns: list[str]


class ReviewWorkflowService:
    """Inspect, prepare, run, and replay the native PyDex review workflow."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        self.validation_reuse_enabled = True
        self.explain_reuse = False
        self.reuse_explanations: list[str] = []

    def inspect_current_review(self, work_id: str | None = None) -> ReviewInspectReport:
        """Inspect the active or next-ready review packet and its derived scope."""

        context = self._resolve_context(work_id, read_only=True)
        packet = context.packet
        status = "blocked" if context.blocked_reasons or packet is None else "ready"
        posture = _evidence_posture(self.runtime.layout.project_root, context.scope_packets)
        return ReviewInspectReport(
            status=status,
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            target_work_id=packet.work_id if packet is not None else None,
            title=packet.title if packet is not None else None,
            packet_status=packet.status if packet is not None else None,
            objective=packet.objective if packet is not None else None,
            handoff_target=packet.handoff_target if packet is not None else None,
            dependencies=list(packet.dependencies) if packet is not None else [],
            acceptance_criteria=list(packet.acceptance_criteria) if packet is not None else [],
            validation_commands=list(packet.validation_commands) if packet is not None else [],
            reviewer_roles=list(_REVIEWER_ROLES),
            blocked_reasons=list(context.blocked_reasons),
            notes=[
                *context.notes,
                *[f"scope_packet={entry.work_id}" for entry in context.scope_packets],
            ],
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def prepare_current_review(
        self,
        work_id: str | None = None,
        *,
        reuse: bool = True,
        explain_reuse: bool = False,
    ) -> ReviewPrepareReport:
        """Run the harness gate and persist the current review bundle."""

        self.validation_reuse_enabled = reuse
        self.explain_reuse = explain_reuse
        context = self._resolve_context(work_id)
        return self._prepare_from_context(context)

    def _prepare_from_context(self, context: ReviewExecutionContext) -> ReviewPrepareReport:
        """Run the harness gate for one already-resolved review context."""

        if context.packet is None or context.blocked_reasons:
            return self._persist_prepare(self._blocked_prepare(context))

        packet = context.packet
        forbidden_patterns = self._review_forbidden_patterns(context)
        target_artifact_paths = self._resolve_artifact_paths(
            self._target_artifact_patterns(context),
            forbidden_patterns=self._target_forbidden_patterns(context),
        )
        changed_artifact_paths, changed_path_notes = self._collect_changed_paths()
        results, blocked_reasons = self._run_validation_commands(
            packet,
            scope_packets=context.scope_packets,
        )
        posture = _evidence_posture(self.runtime.layout.project_root, context.scope_packets)
        if blocked_reasons:
            return self._persist_prepare(
                ReviewPrepareReport(
                    status="blocked",
                    project_root=str(self.runtime.layout.project_root),
                    plan_revision=context.snapshot.plan.plan_revision,
                    work_id=packet.work_id,
                    title=packet.title,
                    objective=packet.objective,
                    scope_statement=self._scope_statement(
                        context.scope_packets,
                        release_signoff_scope=context.release_signoff_scope,
                    ),
                    goals=self._review_goals(context),
                    non_goals=self._review_non_goals(context),
                    decision_rule=self._decision_rule(),
                    reviewer_roles=list(_REVIEWER_ROLES),
                    artifact_paths=self._resolve_artifact_paths(
                        context.artifact_patterns,
                        forbidden_patterns=forbidden_patterns,
                    ),
                    target_artifact_paths=target_artifact_paths,
                    changed_artifact_paths=changed_artifact_paths,
                    readiness_contract=packet.readiness_contract,
                    scope_readiness_contracts=_scope_readiness_contracts(
                        context.scope_packets
                    ),
                    pass_number=self._next_pass_number(packet.work_id),
                    blocked_reasons=blocked_reasons,
                    notes=[
                        *context.notes,
                        *changed_path_notes,
                        *_quality_gate_notes(results),
                        *_reuse_notes(results),
                        *self.reuse_explanations,
                    ],
                    validation_results=[_command_report(entry) for entry in results],
                    evidence_ready=posture.evidence_ready,
                    missing_evidence=posture.missing_evidence,
                    stale_evidence=posture.stale_evidence,
                    reusable_evidence=posture.reusable_evidence,
                )
            )

        report = ReviewPrepareReport(
            status="ready",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=packet.work_id,
            title=packet.title,
            objective=packet.objective,
            scope_statement=self._scope_statement(
                context.scope_packets,
                release_signoff_scope=context.release_signoff_scope,
            ),
            goals=self._review_goals(context),
            non_goals=self._review_non_goals(context),
            decision_rule=self._decision_rule(),
            reviewer_roles=list(_REVIEWER_ROLES),
            artifact_paths=self._resolve_artifact_paths(
                context.artifact_patterns,
                forbidden_patterns=forbidden_patterns,
            ),
            target_artifact_paths=target_artifact_paths,
            changed_artifact_paths=changed_artifact_paths,
            readiness_contract=packet.readiness_contract,
            scope_readiness_contracts=_scope_readiness_contracts(context.scope_packets),
            pass_number=self._next_pass_number(packet.work_id),
            blocked_reasons=[],
            notes=[
                *context.notes,
                *changed_path_notes,
                *_quality_gate_notes(results),
                *_reuse_notes(results),
                *self.reuse_explanations,
                *[f"scope_packet={entry.work_id}" for entry in context.scope_packets],
            ],
            validation_results=[_command_report(entry) for entry in results],
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )
        return self._persist_prepare(report)

    def run_current_review(
        self,
        work_id: str | None = None,
        *,
        reuse: bool = True,
        explain_reuse: bool = False,
    ) -> ReviewRunReport:
        """Run one deterministic review pass and persist pass history."""

        self.validation_reuse_enabled = reuse
        self.explain_reuse = explain_reuse
        context = self._resolve_context(work_id)
        prepared = self._prepare_from_context(context)
        if prepared.status == "blocked":
            report = ReviewRunReport(
                status="blocked",
                project_root=prepared.project_root,
                plan_revision=prepared.plan_revision,
                work_id=prepared.work_id,
                pass_number=prepared.pass_number,
                summary="Review is blocked.",
                next_action="Resolve the blocked harness or packet state before rerunning review.",
                blocked_reasons=list(prepared.blocked_reasons),
                notes=list(prepared.notes),
                validation_results=list(prepared.validation_results),
                latest_pass_path=self._latest_pass_path().as_posix(),
                evidence_ready=prepared.evidence_ready,
                missing_evidence=prepared.missing_evidence,
                stale_evidence=prepared.stale_evidence,
                reusable_evidence=prepared.reusable_evidence,
            )
            self._persist_run(report)
            return report

        findings = self._local_findings(prepared)
        in_scope_findings = [
            finding
            for finding in findings
            if finding.classification in _REVIEW_BLOCKING_CLASSIFICATIONS
        ]
        out_of_scope_findings = [
            finding for finding in findings if finding.classification == "out_of_scope"
        ]
        status = "needs_fixes" if in_scope_findings else "clean"
        report = ReviewRunReport(
            status=status,
            project_root=prepared.project_root,
            plan_revision=prepared.plan_revision,
            work_id=prepared.work_id,
            pass_number=prepared.pass_number,
            summary=self._summary(prepared, in_scope_findings, out_of_scope_findings),
            next_action=(
                "Fix the in-scope findings and rerun `pydex review run`."
                if in_scope_findings
                else "Review is clean. The packet can advance to its next handoff."
            ),
            in_scope_findings=in_scope_findings,
            out_of_scope_findings=out_of_scope_findings,
            reviewer_outcomes=self._reviewer_outcomes(
                prepared=prepared,
                in_scope_findings=in_scope_findings,
                out_of_scope_findings=out_of_scope_findings,
            ),
            blocked_reasons=[],
            notes=list(prepared.notes),
            validation_results=list(prepared.validation_results),
            latest_pass_path=self._latest_pass_path().as_posix(),
            evidence_ready=prepared.evidence_ready,
            missing_evidence=prepared.missing_evidence,
            stale_evidence=prepared.stale_evidence,
            reusable_evidence=prepared.reusable_evidence,
        )
        persist_release_signoff = False
        if status == "clean" and context.packet is not None:
            self._append_clean_completion(
                packet=context.packet,
                prepared=prepared,
                report=report,
            )
            persist_release_signoff = self._release_ready_for_signoff(
                reviewed_work_id=context.packet.work_id,
            )
        self._persist_run(report, persist_release_signoff=persist_release_signoff)
        return report

    def review_history(self, limit: int = 10) -> ReviewHistoryReport:
        """Return the most recent persisted review passes."""

        entries = self._read_history()
        sliced_entries = list(reversed(entries))[:limit]
        return ReviewHistoryReport(
            project_root=str(self.runtime.layout.project_root),
            entries=sliced_entries,
        )

    def _resolve_context(
        self,
        work_id: str | None,
        *,
        read_only: bool = False,
    ) -> ReviewExecutionContext:
        explicit_selection = work_id is not None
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
                "Multiple active work packets exist. Resolve active-lane ambiguity first."
            )

        packet = self._select_review_packet(work_id, snapshot, packets, blocked_reasons)
        if packet is None:
            if not blocked_reasons:
                blocked_reasons.append("No review-target packet is currently active or ready.")
            return ReviewExecutionContext(
                snapshot=snapshot,
                packet=None,
                scope_packets=[],
                release_signoff_scope=False,
                blocked_reasons=blocked_reasons,
                notes=notes,
                artifact_patterns=[],
            )

        explicit_completed_recheck = explicit_selection and packet.status in _DONE_STATUSES
        if packet.handoff_target not in _REVIEW_HANDOFFS and not explicit_completed_recheck:
            blocked_reasons.append(
                f"{packet.work_id} does not hand off through the native review workflow."
            )
        elif explicit_completed_recheck and packet.handoff_target not in _REVIEW_HANDOFFS:
            notes.append(
                "Explicit completed-packet recheck bypassed the current handoff target."
            )
        if snapshot.work.active_work_ids and packet.work_id not in snapshot.work.active_work_ids:
            blocked_reasons.append(
                "Another packet is already active. Finish or resolve the active lane before "
                "running review."
            )
        if packet.status == "blocked":
            blocked_reasons.append(
                f"{packet.work_id} is currently blocked and cannot enter review."
            )
        if packet.status in _DONE_STATUSES and not explicit_selection:
            blocked_reasons.append(f"{packet.work_id} is already complete.")
        blocked_reasons.extend(intent_ambiguity_blockers(snapshot.intent))
        if not self._dependencies_satisfied(packet, snapshot):
            blocked_reasons.append(
                f"{packet.work_id} has unresolved dependencies and cannot enter review yet."
            )

        release_signoff_scope = self._uses_release_signoff_scope(
            snapshot=snapshot,
            reviewed_work_id=packet.work_id,
        )
        if release_signoff_scope:
            scope_packets = self._release_scope_packets(
                snapshot=snapshot,
                packets=packets,
                target_work_id=packet.work_id,
            )
            notes.append(
                "Repo-level release sign-off widened the review scope to the completed "
                "authoritative packet set plus the terminal target packet."
            )
        else:
            scope_packets = self._scope_packets(packet, packets, set(snapshot.work.done_work_ids))
        artifact_patterns = self._artifact_patterns(scope_packets)
        blocked_reasons.extend(self._scope_boundary_violations(scope_packets))
        if not artifact_patterns:
            notes.append("The derived review scope does not currently point at any concrete files.")

        return ReviewExecutionContext(
            snapshot=snapshot,
            packet=packet,
            scope_packets=scope_packets,
            release_signoff_scope=release_signoff_scope,
            blocked_reasons=blocked_reasons,
            notes=notes,
            artifact_patterns=artifact_patterns,
        )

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

    def _select_review_packet(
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
            return packet
        if len(snapshot.work.active_work_ids) == 1:
            packet = packets_by_id.get(snapshot.work.active_work_ids[0])
            if packet is not None and packet.handoff_target in _REVIEW_HANDOFFS:
                return packet
        if snapshot.work.next_ready_work_id is not None:
            packet = packets_by_id.get(snapshot.work.next_ready_work_id)
            if packet is not None and packet.handoff_target in _REVIEW_HANDOFFS:
                return packet
        return None

    def _dependencies_satisfied(
        self,
        packet: WorkPacketRecord,
        snapshot: StateSnapshot,
    ) -> bool:
        done_work_ids = set(snapshot.work.done_work_ids)
        return all(dependency in done_work_ids for dependency in packet.dependencies)

    def _scope_packets(
        self,
        packet: WorkPacketRecord,
        packets: Sequence[WorkPacketRecord],
        done_work_ids: set[str],
    ) -> list[WorkPacketRecord]:
        packets_by_id = {entry.work_id: entry for entry in packets}
        ordered_ids = [entry.work_id for entry in packets]
        selected_ids: set[str] = set()

        def walk(work_id: str) -> None:
            if work_id in selected_ids:
                return
            scope_packet = packets_by_id.get(work_id)
            if scope_packet is None:
                return
            selected_ids.add(work_id)
            for dependency in scope_packet.dependencies:
                if dependency in done_work_ids:
                    walk(dependency)

        walk(packet.work_id)
        return [packets_by_id[work_id] for work_id in ordered_ids if work_id in selected_ids]

    def _release_scope_packets(
        self,
        *,
        snapshot: StateSnapshot,
        packets: Sequence[WorkPacketRecord],
        target_work_id: str,
    ) -> list[WorkPacketRecord]:
        """Return the full completed authoritative packet set for repo-level sign-off."""

        ordered_ids = [entry.work_id for entry in packets]
        packets_by_id = {entry.work_id: entry for entry in packets}
        selected_ids = set(snapshot.work.done_work_ids)
        selected_ids.add(target_work_id)
        return [packets_by_id[work_id] for work_id in ordered_ids if work_id in selected_ids]

    def _artifact_patterns(self, packets: Sequence[WorkPacketRecord]) -> list[str]:
        patterns: list[str] = []
        for packet in packets:
            for pattern in packet.allowed_write_paths:
                normalized = pattern.replace("\\", "/")
                if normalized in patterns:
                    continue
                if any(
                    fnmatchcase(normalized, ignored_pattern)
                    for ignored_pattern in _SYSTEM_SCOPE_IGNORES
                ):
                    continue
                patterns.append(normalized)
        return patterns

    def _forbidden_patterns(self, packets: Sequence[WorkPacketRecord]) -> list[str]:
        patterns: list[str] = []
        for packet in packets:
            for pattern in packet.forbidden_write_paths:
                normalized = pattern.replace("\\", "/")
                if normalized in patterns:
                    continue
                patterns.append(normalized)
        return patterns

    def _scope_boundary_violations(self, packets: Sequence[WorkPacketRecord]) -> list[str]:
        project_root = self.runtime.layout.project_root.resolve()
        violations: list[str] = []
        seen: set[str] = set()
        for packet in packets:
            for pattern in packet.allowed_write_paths:
                normalized = pattern.replace("\\", "/")
                pattern_root = _pattern_root(normalized, project_root=project_root)
                if pattern_root is None:
                    continue
                try:
                    pattern_root.relative_to(project_root)
                except ValueError:
                    message = (
                        f"{packet.work_id} includes an out-of-repo allowed "
                        f"scope pattern: {normalized}"
                    )
                    if message not in seen:
                        seen.add(message)
                        violations.append(message)
        return violations

    def _resolve_artifact_paths(
        self,
        patterns: Sequence[str],
        *,
        forbidden_patterns: Sequence[str],
    ) -> list[str]:
        project_root = self.runtime.layout.project_root
        resolved_paths: list[str] = []
        for pattern in patterns:
            normalized = pattern.replace("\\", "/")
            if _is_absolute_pattern(normalized):
                matches = glob.glob(normalized, recursive=True)
                for match in matches:
                    match_path = Path(match).resolve()
                    if not match_path.is_file():
                        continue
                    if match_path.is_relative_to(project_root):
                        candidate = match_path.relative_to(project_root).as_posix()
                    else:
                        continue
                    if _is_ignored_scope_path(candidate) or _matches_scope_patterns(
                        candidate,
                        match_path.as_posix(),
                        forbidden_patterns,
                    ):
                        continue
                    if candidate not in resolved_paths:
                        resolved_paths.append(candidate)
                continue
            matches = glob.glob(normalized, root_dir=project_root, recursive=True)
            for match in matches:
                relative_match = Path(match)
                absolute_match = (project_root / relative_match).resolve()
                if not absolute_match.is_relative_to(project_root.resolve()):
                    continue
                if not absolute_match.is_file():
                    continue
                candidate = relative_match.as_posix()
                if _is_ignored_scope_path(candidate) or _matches_scope_patterns(
                    candidate,
                    absolute_match.as_posix(),
                    forbidden_patterns,
                ):
                    continue
                if candidate not in resolved_paths:
                    resolved_paths.append(candidate)
        resolved_paths.sort()
        return resolved_paths

    def _review_goals(self, context: ReviewExecutionContext) -> list[str]:
        goals: list[str] = []
        goal_packets = (
            context.scope_packets if context.release_signoff_scope else [context.packet]
        )
        for packet in goal_packets:
            if packet is None:
                continue
            goals.extend(packet.acceptance_criteria)
            goals.append(packet.objective)
        desired_final_output = context.snapshot.intent.desired_final_output
        if desired_final_output:
            goals.append(f"Preserve the accepted final-output target: {desired_final_output}")
        goals.append(
            "Verify the review scope stays inside the accepted plan, intent contract, "
            "packet boundaries, and allowed write paths."
        )
        return _dedupe_preserve_order(goals)

    def _review_non_goals(self, context: ReviewExecutionContext) -> list[str]:
        non_goals: list[str] = []
        if context.release_signoff_scope:
            non_goals.append(
                "Do not widen beyond the completed authoritative packet set or runtime byproducts."
            )
        else:
            for packet in context.scope_packets:
                non_goals.extend(
                    f"Do not widen scope into {path}" for path in packet.forbidden_write_paths
                )
        non_goals.append("Do not bypass the pre-review validation gate.")
        non_goals.append("Do not stop the loop while in-scope issues remain.")
        non_goals.append(
            "Do not accept valuable but unplanned scope creep without a user-approved "
            "plan revision."
        )
        return _dedupe_preserve_order(non_goals)

    def _scope_statement(
        self,
        packets: Sequence[WorkPacketRecord],
        *,
        release_signoff_scope: bool,
    ) -> str:
        packet_ids = ", ".join(packet.work_id for packet in packets)
        if release_signoff_scope:
            return (
                "Review the full completed authoritative packet set plus the terminal target "
                f"packet for repo-level sign-off: {packet_ids}"
            )
        return (
            "Review the target packet and its done dependency chain without widening beyond "
            f"that bounded scope: {packet_ids}"
        )

    def _decision_rule(self) -> str:
        return (
            "Issues that affect acceptance criteria, explicit packet guardrails, "
            "plan scope, or the required Python-first harness block the pass. "
            "Out-of-scope findings do not block a clean pass."
        )

    def _local_findings(self, prepared: ReviewPrepareReport) -> list[ReviewFinding]:
        findings: list[ReviewFinding] = []
        scope_artifact_paths = list(prepared.artifact_paths)
        has_source = any(_is_source_artifact(path) for path in scope_artifact_paths)
        has_tests = any(path.startswith("tests/") for path in scope_artifact_paths)
        has_docs = any(
            path.startswith("docs/") or path == "README.md" for path in scope_artifact_paths
        )
        missing_markers = [
            marker
            for marker in _mandatory_validation_markers(Path(prepared.project_root))
            if not any(marker in result.display for result in prepared.validation_results)
        ]

        if not scope_artifact_paths:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-ARTIFACT-001",
                    severity="high",
                    classification="in_scope",
                    title="Review scope did not resolve any concrete artifacts",
                    rationale=(
                        "The review loop cannot be trusted when the derived review scope does "
                        "not point at any real files."
                    ),
                    recommendation=(
                        "Expand or repair the review scope so the target packet resolves to real "
                        "source, test, or documentation artifacts."
                    ),
                    source_roles=["Solution Architect", "Development Engineer"],
                    artifact_paths=[],
                )
            )
        if has_source and not has_tests:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-TEST-001",
                    severity="medium",
                    classification="in_scope",
                    title="Review scope includes source artifacts without matching tests",
                    rationale=(
                        "Source-bearing review scopes should include explicit regression or unit "
                        "tests so the harness and review loop anchor to runnable evidence."
                    ),
                    recommendation=(
                        "Add or include the relevant tests before declaring the review clean."
                    ),
                    source_roles=["Testing Expert", "Software Engineer"],
                    artifact_paths=[
                        path for path in scope_artifact_paths if _is_source_artifact(path)
                    ],
                )
            )
        if has_source and not has_docs:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-DOC-001",
                    severity="low",
                    classification="in_scope",
                    title="Behavioral review scope lacks matching documentation artifacts",
                    rationale=(
                        "PyDex requires operator-facing documentation updates when behavior "
                        "changes, even when the code and tests are already present."
                    ),
                    recommendation=(
                        "Add or refresh the packet-facing docs or README coverage for the "
                        "reviewed behavior."
                    ),
                    source_roles=["Solution Architect", "Software Engineer"],
                    artifact_paths=[
                        path for path in scope_artifact_paths if _is_source_artifact(path)
                    ],
                )
            )
        if missing_markers:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-HARNESS-001",
                    severity="medium",
                    classification="in_scope",
                    title="Review bundle does not encode the full Python-first harness baseline",
                    rationale=(
                        "The review runtime should preserve tests, type checking, lint, and "
                        "dependency audit as first-class evidence."
                    ),
                    recommendation=(
                        "Add missing validation markers to the packet or runtime harness: "
                        + ", ".join(missing_markers)
                        + "."
                    ),
                    source_roles=["Development Engineer", "Python Expert"],
                    artifact_paths=list(prepared.artifact_paths),
                )
            )
        findings.extend(
            _python_semantic_findings(
                prepared.project_root,
                [path for path in scope_artifact_paths if _is_source_artifact(path)],
            )
        )
        findings.extend(_readiness_review_findings(prepared))
        findings.extend(_plan_scope_guard_findings(prepared))
        excluded_scopes = [
            entry.removeprefix("Do not widen scope into ")
            for entry in prepared.non_goals
            if entry.startswith("Do not widen scope into ")
        ]
        if excluded_scopes:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-SCOPE-001",
                    severity="low",
                    classification="out_of_scope",
                    title="Explicitly forbidden scope stayed outside this review pass",
                    rationale=(
                        "The packet contract intentionally excluded adjacent paths so the "
                        "current review stayed bounded."
                    ),
                    recommendation=(
                        "Review the excluded paths in their own packet or follow-up pass if "
                        "they need attention."
                    ),
                    source_roles=["Solution Architect"],
                    artifact_paths=excluded_scopes,
                )
            )
        return findings

    def _reviewer_outcomes(
        self,
        *,
        prepared: ReviewPrepareReport,
        in_scope_findings: Sequence[ReviewFinding],
        out_of_scope_findings: Sequence[ReviewFinding],
    ) -> list[ReviewerOutcome]:
        outcomes: list[ReviewerOutcome] = []
        for role in _REVIEWER_ROLES:
            role_findings = [
                entry for entry in in_scope_findings if role in entry.source_roles
            ]
            role_out_of_scope = [
                entry for entry in out_of_scope_findings if role in entry.source_roles
            ]
            quality_penalty = sum(
                _severity_penalty(entry.severity) for entry in role_findings
            )
            complexity_penalty = (
                len(role_findings) * 0.8
                + len(role_out_of_scope) * 0.2
                + (
                    0.4
                    if role == "Code Optimization Expert"
                    and len(prepared.artifact_paths) > 25
                    else 0.0
                )
            )
            simplifications: list[str] = []
            if (
                role == "Code Optimization Expert"
                and len(prepared.artifact_paths) > 25
            ):
                simplifications.append(
                    "Keep the review bundle scoped to the target packet and its done dependencies."
                )
            if role == "Solution Architect" and not role_findings:
                simplifications.append(
                    "Preserve the current bounded review scope instead of widening "
                    "to the full repo."
                )
            if role == "Plan Scope Guard" and not role_findings:
                simplifications.append(
                    "Keep QA tied to the accepted plan, target packet, and allowed paths."
                )
            outcomes.append(
                ReviewerOutcome(
                    role=role,
                    quality_score=round(max(0.0, 10.0 - quality_penalty), 1),
                    complexity_score=round(max(0.0, 10.0 - complexity_penalty), 1),
                    confidence=0.94 if not role_findings else 0.9,
                    verdict="clean" if not role_findings else "needs_fixes",
                    findings=[entry.finding_id for entry in role_findings],
                    missing_or_weak_tests=[
                        entry.title
                        for entry in role_findings
                        if entry.finding_id == "REVIEW-TEST-001"
                    ],
                    safe_simplifications=list(simplifications),
                )
            )
        return outcomes

    def _summary(
        self,
        prepared: ReviewPrepareReport,
        in_scope_findings: Sequence[ReviewFinding],
        out_of_scope_findings: Sequence[ReviewFinding],
    ) -> str:
        if in_scope_findings:
            return (
                f"Review pass {prepared.pass_number} found {len(in_scope_findings)} blocking "
                f"issue(s) for {prepared.work_id}."
            )
        if out_of_scope_findings:
            return (
                f"Review pass {prepared.pass_number} is clean for in-scope work and logged "
                f"{len(out_of_scope_findings)} out-of-scope observation(s)."
            )
        return f"Review pass {prepared.pass_number} is clean for {prepared.work_id}."

    def _persist_run(
        self,
        report: ReviewRunReport,
        *,
        persist_release_signoff: bool = False,
    ) -> None:
        self._ensure_review_root()
        history = self._read_history()
        history.append(
            ReviewPassRecord(
                timestamp=_utc_now(),
                pass_id=_pass_id(report.work_id or "review"),
                work_id=report.work_id or "unknown-work-id",
                plan_revision=report.plan_revision,
                status=report.status,
                pass_number=report.pass_number,
                summary=report.summary,
                in_scope_finding_ids=[entry.finding_id for entry in report.in_scope_findings],
                out_of_scope_finding_ids=[
                    entry.finding_id for entry in report.out_of_scope_findings
                ],
                reviewer_roles=[entry.role for entry in report.reviewer_outcomes],
                latest_pass_path=self._latest_pass_path().as_posix(),
            )
        )
        documents: list[tuple[Path, str]] = [
            (self._latest_pass_path(), report.model_dump_json(indent=2)),
            (self._history_path(), serialize_model_ledger(history)),
        ]
        if persist_release_signoff:
            documents.append(
                (
                    self._latest_release_pass_path(),
                    report.model_dump_json(indent=2),
                )
            )
        write_text_documents_atomically(documents)

    def _append_clean_completion(
        self,
        *,
        packet: WorkPacketRecord,
        prepared: ReviewPrepareReport,
        report: ReviewRunReport,
    ) -> None:
        """Close a clean review packet and refresh current state."""

        if packet.status in _DONE_STATUSES:
            return

        timestamp = _utc_now()
        progress_path = self.runtime.layout.ledger_path("progress-ledger")
        session_path = self.runtime.layout.ledger_path("session-ledger")
        progress_ledger = read_progress_ledger(progress_path)
        session_ledger = read_session_ledger(session_path)

        progress_ledger.append(
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id=packet.work_id,
                status="done",
                summary=f"Review closed {packet.work_id}: {packet.objective}",
                plan_revision=prepared.plan_revision,
                validation_state="passed",
                next_step="Advance to the next dependency-ready packet.",
                actor="pydex",
                done_evidence=[
                    f"Review pass {prepared.pass_number} returned clean.",
                    *[
                        f"Passed validation: {entry.display}"
                        for entry in prepared.validation_results
                        if entry.returncode == 0
                    ],
                ],
            )
        )
        session_ledger.append(
            SessionRecord(
                timestamp=timestamp,
                session_id=_session_id(packet.work_id),
                event="review_run",
                mode="review",
                status="done",
                summary=report.summary,
                next_step="Advance to the next dependency-ready packet.",
                cwd=str(self.runtime.layout.project_root),
                objective=packet.objective,
            )
        )
        write_model_ledgers_atomically(
            [
                (progress_path, progress_ledger),
                (session_path, session_ledger),
            ]
        )
        self.runtime.write_current_views()

    def _read_history(self) -> list[ReviewPassRecord]:
        return read_model_ledger(self._history_path(), ReviewPassRecord)

    def _next_pass_number(self, work_id: str) -> int:
        relevant = [entry for entry in self._read_history() if entry.work_id == work_id]
        if not relevant:
            return 1
        return max(entry.pass_number for entry in relevant) + 1

    def _blocked_prepare(self, context: ReviewExecutionContext) -> ReviewPrepareReport:
        forbidden_patterns = self._review_forbidden_patterns(context)
        posture = _evidence_posture(self.runtime.layout.project_root, context.scope_packets)
        return ReviewPrepareReport(
            status="blocked",
            project_root=str(self.runtime.layout.project_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=context.packet.work_id if context.packet is not None else None,
            title=context.packet.title if context.packet is not None else None,
            objective=context.packet.objective if context.packet is not None else None,
            scope_statement=(
                self._scope_statement(
                    context.scope_packets,
                    release_signoff_scope=context.release_signoff_scope,
                )
                if context.scope_packets
                else None
            ),
            goals=self._review_goals(context),
            non_goals=self._review_non_goals(context),
            decision_rule=self._decision_rule(),
            reviewer_roles=list(_REVIEWER_ROLES),
            artifact_paths=self._resolve_artifact_paths(
                context.artifact_patterns,
                forbidden_patterns=forbidden_patterns,
            ),
            target_artifact_paths=(
                self._resolve_artifact_paths(
                    self._target_artifact_patterns(context),
                    forbidden_patterns=self._target_forbidden_patterns(context),
                )
                if context.packet is not None
                else []
            ),
            readiness_contract=(
                context.packet.readiness_contract if context.packet is not None else None
            ),
            scope_readiness_contracts=_scope_readiness_contracts(context.scope_packets),
            pass_number=(
                self._next_pass_number(context.packet.work_id) if context.packet is not None else 1
            ),
            blocked_reasons=list(context.blocked_reasons),
            notes=list(context.notes),
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def _persist_prepare(self, report: ReviewPrepareReport) -> ReviewPrepareReport:
        self._ensure_review_root()
        persisted = report.model_copy(update={"bundle_path": str(self._current_review_path())})
        write_json_document(self._current_review_path(), persisted)
        return persisted

    def _ensure_review_root(self) -> Path:
        review_root = self.runtime.layout.runtime_root / "review"
        review_root.mkdir(parents=True, exist_ok=True)
        self._history_path().touch(exist_ok=True)
        return review_root

    def _current_review_path(self) -> Path:
        return self.runtime.layout.runtime_root / "review" / "current-review.json"

    def _latest_pass_path(self) -> Path:
        return self.runtime.layout.runtime_root / "review" / "latest-pass.json"

    def _latest_release_pass_path(self) -> Path:
        return self.runtime.layout.runtime_root / "review" / "latest-release-pass.json"

    def _history_path(self) -> Path:
        return self.runtime.layout.runtime_root / "review" / "pass-history.jsonl"

    def _review_forbidden_patterns(self, context: ReviewExecutionContext) -> list[str]:
        """Return artifact exclusions for the current review scope."""

        if context.release_signoff_scope:
            return []
        return self._forbidden_patterns(context.scope_packets)

    def _target_artifact_patterns(self, context: ReviewExecutionContext) -> list[str]:
        """Return the target artifact pattern set for the persisted review bundle."""

        if context.release_signoff_scope:
            return list(context.artifact_patterns)
        if context.packet is None:
            return []
        return self._artifact_patterns([context.packet])

    def _target_forbidden_patterns(self, context: ReviewExecutionContext) -> list[str]:
        """Return the target artifact exclusions for the persisted review bundle."""

        if context.release_signoff_scope:
            return []
        if context.packet is None:
            return []
        return self._forbidden_patterns([context.packet])

    def _uses_release_signoff_scope(
        self,
        *,
        snapshot: StateSnapshot,
        reviewed_work_id: str,
    ) -> bool:
        """Return whether the current review should widen into repo-level sign-off scope."""

        target_work_id = self._terminal_release_review_work_id(snapshot)
        ready_work_ids = set(snapshot.work.ready_work_ids)
        return (
            target_work_id is not None
            and reviewed_work_id == target_work_id
            and not snapshot.work.active_work_ids
            and not snapshot.work.blocked_work_ids
            and (not ready_work_ids or ready_work_ids == {reviewed_work_id})
        )

    def _release_ready_for_signoff(self, *, reviewed_work_id: str) -> bool:
        """Return whether canonical state is quiescent enough for repo-level sign-off."""

        snapshot = self.runtime.derive_current_views_read_only()
        target_work_id = self._terminal_release_review_work_id(snapshot)
        return (
            target_work_id is not None
            and reviewed_work_id == target_work_id
            and snapshot.work.next_ready_work_id is None
            and not snapshot.work.active_work_ids
            and not snapshot.work.ready_work_ids
            and not snapshot.work.blocked_work_ids
        )

    def _terminal_release_review_work_id(self, snapshot: StateSnapshot) -> str | None:
        """Return the terminal review-handoff packet id for repo-level release sign-off."""

        packet_by_work_id = {
            packet.work_id: packet
            for packet in snapshot.plan.packets
            if packet.authoritative_packet
        }
        for work_id in reversed(snapshot.plan.packet_order):
            packet = packet_by_work_id.get(work_id)
            if packet is None:
                continue
            if packet.handoff_target in _REVIEW_HANDOFFS:
                return packet.work_id
        return None

    def _review_handoff_packet_ids(self, snapshot: StateSnapshot) -> list[str]:
        """Return the authoritative review-handoff packet ids in plan order."""

        packet_by_work_id = {
            packet.work_id: packet
            for packet in snapshot.plan.packets
            if packet.authoritative_packet
        }
        review_work_ids: list[str] = []
        for work_id in snapshot.plan.packet_order:
            packet = packet_by_work_id.get(work_id)
            if packet is None:
                continue
            if packet.handoff_target in _REVIEW_HANDOFFS:
                review_work_ids.append(packet.work_id)
        return review_work_ids

    def _run_validation_commands(
        self,
        packet: WorkPacketRecord,
        *,
        scope_packets: Sequence[WorkPacketRecord] | None = None,
    ) -> tuple[list[ReviewValidationExecution], list[str]]:
        self.reuse_explanations = []
        if not packet.validation_commands:
            return [], [f"{packet.work_id} has no validation commands to run before review."]

        results: list[ReviewValidationExecution] = []
        blocked_reasons: list[str] = []
        uv_command_prefix = _resolve_uv_command_prefix(self.runtime.layout.project_root)
        evidence_service = ValidationEvidenceService(self.runtime.layout.project_root)
        allowed_write_paths, forbidden_write_paths = _validation_scope_paths(
            scope_packets or [packet]
        )
        for index, display in enumerate(packet.validation_commands, start=1):
            argv = _materialize_validation_command(
                _split_command(display),
                uv_command_prefix=uv_command_prefix,
            )
            if argv is None:
                return results, ["uv is not installed locally. Install it before review."]
            command_name = _validation_name(argv, index)
            spec = build_validation_command_spec(
                work_id=packet.work_id,
                plan_revision=packet.plan_revision,
                tier=_review_validation_tier(packet),
                command_name=command_name,
                display=display,
                argv=argv,
                cwd=self.runtime.layout.project_root,
                allowed_write_paths=allowed_write_paths,
                forbidden_write_paths=forbidden_write_paths,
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
                        ReviewValidationExecution(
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
                result = ReviewValidationExecution(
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
                result = ReviewValidationExecution(
                    name=command_name,
                    display=display,
                    argv=argv,
                    returncode=-127,
                    stdout="",
                    stderr=f"Could not start review validation command `{display}`: {exc}",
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
            result = ReviewValidationExecution(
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
            return [], [_GIT_STATUS_UNAVAILABLE_NOTE]
        raw_entries = completed.stdout.decode("utf-8", errors="surrogateescape").split("\0")
        changed_paths = [
            _normalize_relative_path(entry[3:])
            for entry in raw_entries
            if entry and len(entry) >= 4
        ]
        return changed_paths, []


def _command_report(result: ReviewValidationExecution) -> ReviewCommandReport:
    """Convert a validation execution into a public review command report."""

    return ReviewCommandReport(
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


def _quality_gate_notes(results: Sequence[ReviewValidationExecution]) -> list[str]:
    """Return artifact notes for PyPlexity validation when it ran."""

    if any(result.name == "quality_gate" for result in results):
        return ["PyPlexity JSON artifact: .pydex/artifacts/pyplexity.json"]
    return []


def _reuse_notes(results: Sequence[ReviewValidationExecution]) -> list[str]:
    """Return evidence reuse notes for review reports."""

    return [
        f"Reused validation evidence {result.reused_from_evidence_id} for {result.display}."
        for result in results
        if result.reused_from_evidence_id is not None
    ]


def _reuse_decision_note(*, display: str, decision: ReuseDecision) -> str:
    """Return one public explanation for a review validation reuse decision."""

    reason = "; ".join(decision.reasons) if decision.reasons else "No reason recorded."
    prefix = "Reuse available" if decision.reusable else "Reuse unavailable"
    return f"{prefix} for {display}: {reason}"


def _evidence_posture(
    project_root: Path,
    packets: Sequence[WorkPacketRecord],
) -> EvidencePosture:
    """Return compact validation evidence posture for a review scope."""

    service = ValidationEvidenceService(project_root)
    if not packets:
        return service.posture_for_packets([])
    allowed_write_paths, forbidden_write_paths = _validation_scope_paths(packets)
    uv_command_prefix = _resolve_uv_command_prefix(project_root)
    specs: list[ValidationCommandSpec] = []
    for packet in packets:
        if packet.handoff_target not in _REVIEW_HANDOFFS:
            continue
        for index, display in enumerate(packet.validation_commands, start=1):
            parsed_argv = _split_command(display)
            argv = _materialize_validation_command(
                parsed_argv,
                uv_command_prefix=uv_command_prefix,
            )
            if argv is None:
                argv = parsed_argv
            command_name = _validation_name(argv, index)
            specs.append(
                build_validation_command_spec(
                    work_id=packet.work_id,
                    plan_revision=packet.plan_revision,
                    tier=_review_validation_tier(packet),
                    command_name=command_name,
                    display=display,
                    argv=argv,
                    cwd=project_root,
                    allowed_write_paths=allowed_write_paths,
                    forbidden_write_paths=forbidden_write_paths,
                    artifact_paths=_artifact_paths_for_command(command_name),
                )
            )
    return service.posture_for_specs(specs)


def _validation_scope_paths(
    packets: Sequence[WorkPacketRecord],
) -> tuple[list[str], list[str]]:
    """Return validation fingerprint paths for the full reviewed packet scope."""

    allowed: list[str] = []
    forbidden: list[str] = []
    for packet in packets:
        allowed.extend(packet.allowed_write_paths)
        forbidden.extend(packet.forbidden_write_paths)
    return list(dict.fromkeys(allowed)), list(dict.fromkeys(forbidden))


def _scope_readiness_contracts(
    packets: Sequence[WorkPacketRecord],
) -> dict[str, ReadinessContract]:
    """Return readiness contracts keyed by every packet in the reviewed scope."""

    return {
        packet.work_id: packet.readiness_contract
        for packet in packets
        if packet.readiness_contract is not None
    }


def _artifact_paths_for_command(command_name: str) -> list[str]:
    """Return known artifact paths for validation commands that produce files."""

    if command_name == "quality_gate":
        return [".pydex/artifacts/pyplexity.json"]
    return []


def _review_validation_tier(packet: WorkPacketRecord) -> ValidationTier:
    """Return the evidence tier for one review packet."""

    text = " ".join([packet.work_id, packet.title, packet.objective]).casefold()
    if "release" in text or "signoff" in text or "sign-off" in text:
        return "release"
    return "full"


def _revision_priority(record_revision: str | None, selected_revision: str | None) -> int:
    """Return revision-match priority for packet updates."""

    if selected_revision is None:
        return 1
    if record_revision == selected_revision:
        return 2
    if record_revision is None:
        return 1
    return 0


def _severity_penalty(severity: str) -> float:
    """Return a deterministic score penalty for one finding severity."""

    return {"high": 2.0, "medium": 1.0, "low": 0.5}[severity]


def _dedupe_preserve_order(entries: Sequence[str]) -> list[str]:
    """Return the unique entries in first-seen order."""

    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        if entry in seen or not entry:
            continue
        seen.add(entry)
        ordered.append(entry)
    return ordered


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


def _validation_failure_reason(result: ReviewValidationExecution, display: str) -> str:
    """Return a public blocker message for a failed review validation command."""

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


def _validation_evidence_blocked_reason(display: str) -> str:
    """Return a fail-closed message for incomplete validation evidence."""

    return (
        f"Validation evidence for `{display}` could not be fingerprinted completely; "
        "rerun after all required inputs and artifacts are available."
    )


def _mandatory_validation_markers(project_root: Path) -> tuple[str, ...]:
    """Return mandatory validation markers for the active project."""

    if _pyplexity_enabled(project_root):
        return (*_BASE_MANDATORY_VALIDATION_MARKERS, "pyplexity")
    return _BASE_MANDATORY_VALIDATION_MARKERS


def _pyplexity_enabled(project_root: Path) -> bool:
    """Return whether the project has enabled the generated PyPlexity gate."""

    if tomllib is None:
        return False
    pyproject_path = project_root / "pyproject.toml"
    try:
        with pyproject_path.open("rb") as handle:
            payload = cast(dict[str, object], tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    tool_config = payload.get("tool")
    if not isinstance(tool_config, dict):
        return False
    typed_tool_config = cast(dict[str, object], tool_config)
    return isinstance(typed_tool_config.get("pyplexity"), dict)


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
        message = f"Could not parse review validation command on Windows: {command}"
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


def _is_absolute_pattern(pattern: str) -> bool:
    """Return whether a packet pattern is absolute."""

    return ":" in pattern[:3] or pattern.startswith("/")


def _is_ignored_scope_path(relative_path: str) -> bool:
    """Return whether a path belongs to runtime state or tool byproducts."""

    return any(fnmatchcase(relative_path, pattern) for pattern in _SYSTEM_SCOPE_IGNORES)


def _normalize_relative_path(path: str) -> str:
    """Normalize a git-reported relative path for scope matching."""

    return path.replace("\\", "/").lstrip("./")


def _is_source_artifact(relative_path: str) -> bool:
    """Return whether a resolved artifact should count as source-bearing code."""

    if not relative_path.endswith(".py"):
        return False
    return not (
        relative_path.startswith("tests/")
        or relative_path.startswith("docs/")
        or relative_path.startswith("config/")
    )


def _plan_scope_guard_findings(prepared: ReviewPrepareReport) -> list[ReviewFinding]:
    """Detect source artifacts that appear outside the accepted packet intent."""

    if _is_release_signoff_scope(prepared.scope_statement):
        return []
    source_paths = [
        path for path in prepared.target_artifact_paths if _is_source_artifact(path)
    ]
    if not source_paths:
        return []

    tokens = _scope_guard_tokens(prepared)
    if not tokens:
        return [
            ReviewFinding(
                finding_id="REVIEW-SCOPE-CREEP-001",
                severity="high",
                classification="needs_user_decision",
                title="Reviewed source artifacts lack a concrete accepted packet intent",
                rationale=(
                    "QA cannot prove the target source changes are inside scope because "
                    "the accepted packet does not provide concrete intent tokens."
                ),
                recommendation="Clarify the accepted plan before accepting these source changes.",
                source_roles=["Plan Scope Guard", "Solution Architect"],
                artifact_paths=sorted(set(source_paths)),
            )
        ]
    matching_paths = [
        path for path in source_paths if _path_matches_scope_guard_tokens(path, tokens)
    ]
    suspicious_paths = [path for path in source_paths if path not in matching_paths]
    if not suspicious_paths:
        return []

    return [
        ReviewFinding(
            finding_id="REVIEW-SCOPE-CREEP-001",
            severity="high",
            classification="scope_creep",
            title="Reviewed source artifacts extend beyond the accepted packet scope",
            rationale=(
                "QA must reject changes that add behavior, abstractions, dependencies, "
                "or source surfaces outside the accepted plan unless the user approves a "
                "plan revision."
            ),
            recommendation=(
                "Remove the out-of-scope source changes from this packet or revise the "
                "accepted plan before accepting them."
            ),
            source_roles=["Plan Scope Guard", "Solution Architect"],
            artifact_paths=sorted(set(suspicious_paths)),
        )
    ]


def _readiness_review_findings(prepared: ReviewPrepareReport) -> list[ReviewFinding]:
    """Return readiness-specific findings for QA and production claims."""

    findings: list[ReviewFinding] = []
    readiness_text = " ".join([prepared.title or "", *prepared.goals])
    has_readiness_claim = readiness_claimed(readiness_text)
    contracts = dict(prepared.scope_readiness_contracts)
    if not contracts and prepared.readiness_contract is not None and prepared.work_id is not None:
        contracts[prepared.work_id] = prepared.readiness_contract
    if not contracts:
        if has_readiness_claim:
            findings.append(
                ReviewFinding(
                    finding_id="REVIEW-READINESS-001",
                    severity="high",
                    classification="in_scope",
                    title="Readiness claim lacks a readiness contract",
                    rationale=(
                        "Review cannot accept QA-ready, production-ready, business-ready, "
                        "or guided UX claims from generic validation alone."
                    ),
                    recommendation=(
                        "Add a readiness contract with journeys and mapped evidence, or "
                        "relabel the packet as prototype."
                    ),
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(prepared.target_artifact_paths),
                )
            )
        return findings
    if has_readiness_claim and prepared.work_id is not None and prepared.work_id not in contracts:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-READINESS-001",
                severity="high",
                classification="in_scope",
                title="Readiness claim lacks a readiness contract",
                rationale=(
                    "Review cannot accept QA-ready, production-ready, business-ready, "
                    "or guided UX claims from generic validation alone."
                ),
                recommendation=(
                    "Add a readiness contract with journeys and mapped evidence, or "
                    "relabel the packet as prototype."
                ),
                source_roles=["Plan Scope Guard", "Testing Expert"],
                artifact_paths=list(prepared.target_artifact_paths),
            )
        )
    if has_readiness_claim:
        for work_id, contract in contracts.items():
            if contract.production_tier != "prototype":
                continue
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        "REVIEW-READINESS-PROTOTYPE-001",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="Prototype packet claims readiness status",
                    rationale=(
                        "Prototype packets must not be accepted with QA-ready, product-ready, "
                        "business-ready, guided UX, or production-ready labels."
                    ),
                    recommendation=(
                        "Remove the readiness claim or revise the packet readiness contract "
                        "to qa_ready with mapped evidence and journeys."
                    ),
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(prepared.target_artifact_paths),
                )
            )

    for work_id, contract in contracts.items():
        findings.extend(
            _readiness_contract_findings(
                prepared,
                work_id=work_id,
                contract=contract,
            )
        )
    return findings


def _readiness_contract_findings(
    prepared: ReviewPrepareReport,
    *,
    work_id: str,
    contract: ReadinessContract,
) -> list[ReviewFinding]:
    """Return findings for one readiness contract in the reviewed scope."""

    findings: list[ReviewFinding] = []
    if contract.production_tier == "prototype":
        return findings

    evidence_ids = {requirement.evidence_id for requirement in contract.evidence_requirements}
    satisfied_evidence_ids: set[str] = set()
    if not contract.evidence_requirements:
        findings.append(
            ReviewFinding(
                finding_id=_scoped_readiness_id("REVIEW-READINESS-002", prepared, work_id),
                severity="high",
                classification="in_scope",
                title="QA-ready packet has no mapped evidence requirements",
                rationale=(
                    "QA-ready and production-ready packets must point at concrete commands "
                    "or artifacts that prove user-facing acceptance."
                ),
                recommendation="Map each readiness requirement to validation or artifacts.",
                source_roles=["Plan Scope Guard", "Testing Expert"],
                artifact_paths=list(prepared.target_artifact_paths),
            )
        )
    if not contract.journeys:
        findings.append(
            ReviewFinding(
                finding_id=_scoped_readiness_id(
                    "REVIEW-READINESS-JOURNEY-001",
                    prepared,
                    work_id,
                ),
                severity="high",
                classification="in_scope",
                title="Readiness contract has no user journeys",
                rationale=(
                    "QA-ready and production-ready packets need observable user journeys; "
                    "generic command success is not enough to prove user readiness."
                ),
                recommendation="Add user journeys mapped to concrete readiness evidence.",
                source_roles=["Plan Scope Guard", "Testing Expert"],
                artifact_paths=list(prepared.target_artifact_paths),
            )
        )
    if "ui" in contract.product_surfaces and not contract.journeys:
        findings.append(
            ReviewFinding(
                finding_id=_scoped_readiness_id(
                    "REVIEW-READINESS-UI-001",
                    prepared,
                    work_id,
                ),
                severity="high",
                classification="in_scope",
                title="UI readiness is unproven by user journeys",
                rationale=(
                    "UI readiness needs project-provided journey proof so decorative or "
                    "nonfunctional interactions do not pass review."
                ),
                recommendation="Add journey evidence for the UI flows claimed ready.",
                source_roles=["Plan Scope Guard", "Testing Expert"],
                artifact_paths=list(prepared.target_artifact_paths),
            )
        )
    for requirement in contract.evidence_requirements:
        command_ok, artifact_ok = _readiness_requirement_satisfied(requirement, prepared)
        if not command_ok and not artifact_ok:
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        f"REVIEW-READINESS-MISSING-{requirement.evidence_id}",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="Mapped readiness evidence is missing or stale",
                    rationale=(
                        "Passing unrelated validation does not satisfy readiness; the mapped "
                        "command or artifact must be present and current."
                    ),
                    recommendation=(
                        "Run or add the mapped proof before accepting the readiness claim."
                    ),
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(requirement.artifact_paths),
                )
            )
        else:
            satisfied_evidence_ids.add(requirement.evidence_id)
        if "visual" in requirement.requirement.casefold() and not artifact_ok:
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        f"REVIEW-READINESS-VISUAL-{requirement.evidence_id}",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="Visual evidence required by readiness contract is missing",
                    rationale=(
                        "A visual readiness requirement cannot be satisfied by nonvisual "
                        "validation output alone."
                    ),
                    recommendation="Attach or generate the required visual artifact.",
                    source_roles=["Testing Expert"],
                    artifact_paths=list(requirement.artifact_paths),
                )
            )
    for journey in contract.journeys:
        if not journey.evidence_refs:
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        f"REVIEW-READINESS-JOURNEY-{journey.journey_id}",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="User journey has no mapped evidence",
                    rationale=(
                        "A named user journey does not prove readiness unless it references "
                        "specific evidence requirements."
                    ),
                    recommendation="Map the journey to concrete satisfied evidence refs.",
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(prepared.target_artifact_paths),
                )
            )
            continue
        unknown_refs = [ref for ref in journey.evidence_refs if ref not in evidence_ids]
        stale_refs = [ref for ref in journey.evidence_refs if ref not in satisfied_evidence_ids]
        if unknown_refs:
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        f"REVIEW-READINESS-JOURNEY-UNKNOWN-{journey.journey_id}",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="User journey references unknown evidence",
                    rationale=(
                        "Journey evidence refs must point to evidence requirements in the "
                        "same readiness contract."
                    ),
                    recommendation="Correct the journey evidence refs before accepting QA.",
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(prepared.target_artifact_paths),
                )
            )
        elif stale_refs:
            findings.append(
                ReviewFinding(
                    finding_id=_scoped_readiness_id(
                        f"REVIEW-READINESS-JOURNEY-STALE-{journey.journey_id}",
                        prepared,
                        work_id,
                    ),
                    severity="high",
                    classification="in_scope",
                    title="User journey evidence is missing or stale",
                    rationale=(
                        "The journey references mapped evidence, but that evidence is not "
                        "satisfied by current validation results or artifacts."
                    ),
                    recommendation="Run or provide the mapped journey proof before accepting QA.",
                    source_roles=["Plan Scope Guard", "Testing Expert"],
                    artifact_paths=list(prepared.target_artifact_paths),
                )
            )
    if _requires_recovery_proof(contract) and not _has_recovery_proof(contract, prepared):
        findings.append(
            ReviewFinding(
                finding_id=_scoped_readiness_id(
                    "REVIEW-READINESS-RECOVERY-001",
                    prepared,
                    work_id,
                ),
                severity="high",
                classification="in_scope",
                title="Error recovery path is unproven",
                rationale=(
                    "QA-ready work must prove recovery behavior for claimed user-facing "
                    "failure modes instead of exposing raw errors."
                ),
                recommendation="Add mapped validation or artifacts for the recovery path.",
                source_roles=["Testing Expert", "Software Engineer"],
                artifact_paths=list(prepared.target_artifact_paths),
            )
        )
    return findings


def _readiness_requirement_satisfied(
    requirement: AcceptanceEvidenceSpec,
    prepared: ReviewPrepareReport,
) -> tuple[bool, bool]:
    """Return whether a readiness requirement has command or artifact proof."""

    validation_commands = requirement.validation_commands
    artifact_paths = requirement.artifact_paths
    command_ok = (
        bool(validation_commands)
        and any(
            result.returncode == 0
            and result.evidence_status in {"passed", "reused"}
            and any(
                command_matches_requirement(command, result.display)
                for command in validation_commands
            )
            for result in prepared.validation_results
        )
    )
    artifact_ok = bool(artifact_paths) and any(
        _artifact_requirement_satisfied(path, prepared) for path in artifact_paths
    )
    return command_ok, artifact_ok


def _scoped_readiness_id(base: str, prepared: ReviewPrepareReport, work_id: str) -> str:
    """Keep historical target finding ids while making scope findings unique."""

    if prepared.work_id == work_id:
        return base
    safe_work_id = "".join(
        character.upper() if character.isalnum() else "-"
        for character in work_id
    ).strip("-")
    return f"{base}-{safe_work_id}"


def _artifact_requirement_satisfied(path: str, prepared: ReviewPrepareReport) -> bool:
    """Return whether a readiness artifact path is fresh enough for QA proof."""

    normalized = path.replace("\\", "/")
    requirement_path = Path(normalized)
    if requirement_path.is_absolute() or ".." in requirement_path.parts:
        return False
    if _artifact_requirement_satisfied_by_validation(normalized, prepared):
        return True
    scoped_paths = set(prepared.artifact_paths) | set(prepared.target_artifact_paths)
    changed_paths = set(prepared.changed_artifact_paths)
    if any(marker in normalized for marker in ("*", "?", "[")):
        return any(
            fnmatchcase(candidate, normalized)
            for candidate in scoped_paths & changed_paths
        )
    return normalized in scoped_paths and normalized in changed_paths


def _artifact_requirement_satisfied_by_validation(
    normalized_path: str,
    prepared: ReviewPrepareReport,
) -> bool:
    """Return whether a successful current validation command produced the artifact."""

    for result in prepared.validation_results:
        if result.returncode != 0 or result.evidence_status not in {"passed", "reused"}:
            continue
        for artifact_path in _artifact_paths_for_command(result.name):
            normalized_artifact = artifact_path.replace("\\", "/")
            if any(marker in normalized_path for marker in ("*", "?", "[")):
                if fnmatchcase(normalized_artifact, normalized_path):
                    return True
            elif normalized_artifact == normalized_path:
                return True
    return False


def _requires_recovery_proof(contract: ReadinessContract) -> bool:
    """Return whether a readiness contract names error or recovery failure modes."""

    text = " ".join(contract.failure_modes).casefold()
    return "error" in text or "recover" in text or "recovery" in text


def _has_recovery_proof(
    contract: ReadinessContract,
    prepared: ReviewPrepareReport,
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
            for result in prepared.validation_results
        )
        artifact_ok = any(
            _artifact_requirement_satisfied(path, prepared)
            for path in requirement.artifact_paths
        )
        if command_ok or artifact_ok:
            return True
    return False


def _is_release_signoff_scope(scope_statement: str | None) -> bool:
    """Return whether the prepared bundle is the intentionally widened release sign-off."""

    return scope_statement is not None and "repo-level sign-off" in scope_statement


def _scope_guard_tokens(prepared: ReviewPrepareReport) -> set[str]:
    """Return conservative intent tokens for comparing packet scope to source paths."""

    raw_text = " ".join(
        entry
        for entry in [
            prepared.work_id or "",
            prepared.title or "",
            prepared.objective or "",
            prepared.scope_statement or "",
            *prepared.goals,
        ]
        if entry
    )
    return {
        token
        for token in _SCOPE_GUARD_TOKEN_PATTERN.findall(raw_text.casefold())
        if len(token) >= 3 and token not in _SCOPE_GUARD_STOPWORDS
    }


def _path_matches_scope_guard_tokens(relative_path: str, tokens: set[str]) -> bool:
    """Return whether a source path has an intent-bearing token in common."""

    path_tokens = {
        token
        for token in _SCOPE_GUARD_TOKEN_PATTERN.findall(relative_path.casefold())
        if len(token) >= 3 and token not in _SCOPE_GUARD_STOPWORDS
    }
    return bool(path_tokens.intersection(tokens))


def _python_semantic_findings(
    project_root: str,
    source_artifacts: Sequence[str],
) -> list[ReviewFinding]:
    """Derive deterministic semantic findings from the reviewed Python source scope."""

    findings: list[ReviewFinding] = []
    module_docstring_missing: list[str] = []
    public_docstring_missing: list[str] = []
    bare_except_paths: list[str] = []
    print_paths: list[str] = []
    todo_paths: list[str] = []

    root = Path(project_root)
    for relative_path in source_artifacts:
        source_path = root / relative_path
        try:
            source_text = source_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(
                ReviewFinding(
                    finding_id=f"REVIEW-CODE-DECODE-{relative_path}",
                    severity="high",
                    classification="in_scope",
                    title="Reviewed source artifact is not valid UTF-8 text",
                    rationale=(
                        "The review runtime cannot inspect a source artifact that is not "
                        "readable as UTF-8 text."
                    ),
                    recommendation="Repair the file encoding before rerunning review.",
                    source_roles=["Software Engineer", "Python Expert"],
                    artifact_paths=[relative_path],
                )
            )
            continue
        try:
            tree = ast.parse(source_text, filename=relative_path)
        except SyntaxError:
            findings.append(
                ReviewFinding(
                    finding_id=f"REVIEW-CODE-SYNTAX-{relative_path}",
                    severity="high",
                    classification="in_scope",
                    title="Reviewed source artifact does not parse as Python",
                    rationale=(
                        "A clean native review pass requires source artifacts that parse "
                        "cleanly before deeper reasoning or QA can be trusted."
                    ),
                    recommendation="Fix the syntax error before rerunning review.",
                    source_roles=["Software Engineer", "Python Expert"],
                    artifact_paths=[relative_path],
                )
            )
            continue

        if _has_todo_comment_marker(source_text):
            todo_paths.append(relative_path)
        if ast.get_docstring(tree) is None:
            module_docstring_missing.append(relative_path)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name.startswith("_"):
                    continue
                if ast.get_docstring(node) is None:
                    public_docstring_missing.append(relative_path)
                    break
        if any(
            isinstance(node, ast.ExceptHandler) and node.type is None
            for node in ast.walk(tree)
        ):
            bare_except_paths.append(relative_path)
        if any(_is_print_call(node) for node in ast.walk(tree)):
            print_paths.append(relative_path)

    if module_docstring_missing:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-CODE-001",
                severity="low",
                classification="in_scope",
                title="Reviewed source modules should carry module docstrings",
                rationale=(
                    "PyDex favors explicit, maintainable source modules with clear top-level "
                    "intent in reviewed runtime code."
                ),
                recommendation="Add module docstrings to the reviewed source files.",
                source_roles=["Software Engineer", "Python Expert"],
                artifact_paths=sorted(set(module_docstring_missing)),
            )
        )
    if public_docstring_missing:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-CODE-002",
                severity="low",
                classification="in_scope",
                title="Reviewed public symbols should carry docstrings",
                rationale=(
                    "Public classes and functions in the reviewed runtime should describe "
                    "their behavior so the operator surface stays maintainable."
                ),
                recommendation="Add docstrings to the reviewed public symbols.",
                source_roles=["Software Engineer", "Python Expert"],
                artifact_paths=sorted(set(public_docstring_missing)),
            )
        )
    if bare_except_paths:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-CODE-003",
                severity="medium",
                classification="in_scope",
                title="Bare except blocks hide real failure modes",
                rationale=(
                    "Bare `except:` handlers swallow unexpected runtime failures and weaken "
                    "the native review gate."
                ),
                recommendation="Catch explicit exception types and log or re-raise intentionally.",
                source_roles=["Software Engineer", "Python Expert"],
                artifact_paths=sorted(set(bare_except_paths)),
            )
        )
    if print_paths:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-CODE-004",
                severity="medium",
                classification="in_scope",
                title="Reviewed runtime code should not rely on print for diagnostics",
                rationale=(
                    "PyDex standardizes on centralized logging, so `print()` bypasses the "
                    "operator logging contract in reviewed runtime code."
                ),
                recommendation="Replace `print()` calls with the configured logging surface.",
                source_roles=["Development Engineer", "Python Expert"],
                artifact_paths=sorted(set(print_paths)),
            )
        )
    if todo_paths:
        findings.append(
            ReviewFinding(
                finding_id="REVIEW-CODE-005",
                severity="medium",
                classification="in_scope",
                title="Reviewed source still contains TODO-style implementation markers",
                rationale=(
                    "A clean review pass should not rely on unresolved TODO/FIXME/HACK notes "
                    "inside the bounded runtime scope."
                ),
                recommendation=(
                    "Resolve or remove the TODO-style markers before declaring review clean."
                ),
                source_roles=["Testing Expert", "Software Engineer"],
                artifact_paths=sorted(set(todo_paths)),
            )
        )
    return findings


def _is_print_call(node: ast.AST) -> bool:
    """Return whether one AST node is a direct print() call."""

    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "print"
    )


def _has_todo_comment_marker(source_text: str) -> bool:
    """Return whether the source contains TODO-style comment markers."""

    try:
        token_stream = tokenize.generate_tokens(StringIO(source_text).readline)
    except (SyntaxError, tokenize.TokenError):
        return False
    markers = ("TODO", "FIXME", "HACK")
    return any(
        token.type == tokenize.COMMENT and any(marker in token.string for marker in markers)
        for token in token_stream
    )


def _matches_scope_patterns(
    relative_path: str,
    absolute_path: str,
    patterns: Sequence[str],
) -> bool:
    """Return whether a resolved artifact matches any forbidden scope pattern."""

    for pattern in patterns:
        normalized = pattern.replace("\\", "/")
        candidate = absolute_path if _is_absolute_pattern(normalized) else relative_path
        if fnmatchcase(candidate, normalized):
            return True
    return False


def _pattern_root(pattern: str, *, project_root: Path) -> Path | None:
    """Return the non-glob path prefix for a packet pattern."""

    wildcard_index = len(pattern)
    for marker in ("*", "?", "["):
        marker_index = pattern.find(marker)
        if marker_index != -1:
            wildcard_index = min(wildcard_index, marker_index)
    prefix = pattern[:wildcard_index].rstrip("/\\")
    if not prefix:
        return None
    base_path = Path(prefix)
    if not base_path.is_absolute():
        base_path = project_root / base_path
    return base_path.resolve()


def _pass_id(work_id: str) -> str:
    """Build a durable review-pass identifier."""

    return f"review-{work_id}-{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-{uuid4().hex[:8]}"


def _session_id(work_id: str) -> str:
    """Build a durable review session identifier."""

    return (
        f"sess-review-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
