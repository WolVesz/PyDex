"""Workflow service for PyDex merge supervision and integration reporting."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4

from pydex.integration.models import (
    IntegrationCandidate,
    IntegrationHistoryReport,
    IntegrationLedgerRecord,
    IntegrationOutcome,
    IntegrationPlanReport,
    IntegrationRecordReport,
)
from pydex.models.state import SessionRecord, StateSnapshot, WorkPacketRecord, WorktreeRecord
from pydex.state.ledger import (
    read_model_ledger,
    read_progress_ledger,
    read_session_ledger,
    read_worktree_ledger,
    write_json_document,
    write_model_ledgers_atomically,
)
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService
from pydex.worktrees import ProvisionedWorktree, WorktreeService

_DONE_STATUSES = {"done", "completed", "resolved"}
_ALLOWED_STRATEGIES = {"merge", "rebase", "cherry-pick", "manual"}
_STATUS_ORDER = {"ready": 0, "conflicted": 1, "blocked": 2, "merged": 3}
_PRIORITY_ORDER = {"high": 0, "normal": 1, "low": 2}
_SYSTEM_DIRTY_IGNORES = (
    ".pydex/**",
    ".codex/pydex/**",
    ".codex-memory/**",
    ".pytest_cache/**",
    ".ruff_cache/**",
    ".mypy_cache/**",
    "__pycache__/**",
    "**/__pycache__/**",
)


@dataclass(frozen=True)
class IntegrationCandidateContext:
    """Internal merge-supervision state for one worktree-backed packet."""

    packet: WorkPacketRecord
    worktree_entry: WorktreeRecord
    assignment: ProvisionedWorktree | None
    latest_record: IntegrationLedgerRecord | None
    candidate: IntegrationCandidate


@dataclass(frozen=True)
class IntegrationContext:
    """Resolved merge-supervision posture for the current owner repo."""

    snapshot: StateSnapshot
    candidates: list[IntegrationCandidateContext]
    blocked_reasons: list[str]
    notes: list[str]


class IntegrationService:
    """Inspect and record merge-supervision outcomes from canonical PyDex state."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        self.worktrees = WorktreeService(start)

    def inspect_current_integration(self) -> IntegrationPlanReport:
        """Inspect current integration readiness without recording an outcome."""

        return self._plan_report()

    def plan_current_integration(self) -> IntegrationPlanReport:
        """Plan the next ordered integration sequence without recording an outcome."""

        return self._build_and_persist_plan()

    def record_integration(
        self,
        *,
        work_id: str,
        outcome: IntegrationOutcome,
        summary: str,
        provenance: list[str],
        conflict_paths: list[str],
    ) -> IntegrationRecordReport:
        """Record one durable merge-supervision outcome for a candidate lane."""

        context = self._build_context(target_work_id=work_id)
        candidate_by_work_id = {
            entry.packet.work_id: entry for entry in context.candidates
        }
        blocked_reasons = list(context.blocked_reasons)
        candidate = candidate_by_work_id.get(work_id)
        if candidate is None:
            blocked_reasons.append(
                f"{work_id} does not have a worktree-backed integration candidate "
                "in canonical state."
            )
            return self._blocked_record(
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=work_id,
                summary="Integration record is blocked.",
                blocked_reasons=blocked_reasons,
            )

        blocked_reasons.extend(candidate.candidate.blocked_reasons)
        if candidate.latest_record is not None and candidate.latest_record.outcome == "merged":
            blocked_reasons.append(
                f"A merged integration outcome is already recorded for {work_id}."
            )
        if not provenance:
            blocked_reasons.append("Integration records require at least one provenance entry.")
        if outcome == "merged" and conflict_paths:
            blocked_reasons.append(
                "Merged outcomes cannot carry conflict paths. Record `conflicted` instead."
            )
        if outcome == "conflicted" and not conflict_paths:
            blocked_reasons.append(
                "Conflicted outcomes require one or more `--conflict-path` values."
            )
        if blocked_reasons:
            return self._blocked_record(
                plan_revision=context.snapshot.plan.plan_revision,
                work_id=work_id,
                summary="Integration record is blocked.",
                blocked_reasons=blocked_reasons,
            )

        timestamp = _utc_now()
        record = IntegrationLedgerRecord(
            timestamp=timestamp,
            integration_id=_integration_id(work_id),
            work_id=work_id,
            outcome=outcome,
            summary=summary,
            branch=candidate.worktree_entry.branch,
            base_branch=candidate.worktree_entry.base_branch,
            merge_priority=candidate.packet.merge_priority or "normal",
            integration_strategy=candidate.packet.integration_strategy or "merge",
            provenance=list(provenance),
            conflict_paths=list(conflict_paths),
            notes=self._record_notes(candidate, outcome),
        )
        integration_path = self.runtime.layout.ledger_path("integration-ledger")
        session_path = self.runtime.layout.ledger_path("session-ledger")
        integration_ledger = read_model_ledger(integration_path, IntegrationLedgerRecord)
        session_ledger = read_session_ledger(session_path)
        integration_ledger.append(record)
        session_ledger.append(
            SessionRecord(
                timestamp=timestamp,
                session_id=_session_id(work_id),
                event="integration_record",
                mode="integration",
                status="done" if outcome == "merged" else "blocked",
                summary=summary,
                next_step=(
                    "Advance to the next ready integration candidate."
                    if outcome == "merged"
                    else "Resolve the merge conflict and record a clean merged outcome later."
                ),
                cwd=str(self.runtime.layout.project_root),
                objective=candidate.packet.objective,
            )
        )
        write_model_ledgers_atomically(
            [
                (integration_path, integration_ledger),
                (session_path, session_ledger),
            ]
        )
        report = IntegrationRecordReport(
            status="recorded",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            plan_revision=context.snapshot.plan.plan_revision,
            work_id=work_id,
            outcome=outcome,
            summary=summary,
            latest_record_path=str(self._latest_record_path()),
            notes=list(record.notes),
        )
        self._persist_record(record, report)
        return report

    def integration_history(self, limit: int = 10) -> IntegrationHistoryReport:
        """Return the most recent durable integration outcome records."""

        entries = self._read_integration_history()
        return IntegrationHistoryReport(
            project_root=str(self.runtime.layout.project_root),
            entries=list(reversed(entries))[:limit],
        )

    def _plan_report(self) -> IntegrationPlanReport:
        context = self._build_context()
        next_ready = next(
            (
                entry.packet.work_id
                for entry in context.candidates
                if entry.candidate.status == "ready"
            ),
            None,
        )
        blocked_reasons = list(context.blocked_reasons)
        notes = list(context.notes)
        if not blocked_reasons and not context.candidates:
            blocked_reasons.append(
                "No worktree-backed packets currently require merge supervision."
            )
        elif not blocked_reasons and next_ready is None:
            blocked_reasons.append(
                "No integration candidate is actionable yet. Resolve the blocked or conflicted "
                "candidates before retrying integration planning."
            )
        return IntegrationPlanReport(
            status="blocked" if blocked_reasons else "ready",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            plan_revision=context.snapshot.plan.plan_revision,
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            next_integration_work_id=next_ready,
            current_plan_path=str(self._current_plan_path()),
            candidates=[entry.candidate for entry in context.candidates],
            blocked_reasons=blocked_reasons,
            notes=notes,
        )

    def _build_context(self, target_work_id: str | None = None) -> IntegrationContext:
        snapshot = self.runtime.derive_current_views()
        blocked_reasons: list[str] = []
        notes = [
            "PyDex merge supervision derives readiness from canonical packet state, "
            "durable worktree provenance, and explicit operator-recorded outcomes.",
            "PyDex does not perform git merges here; it supervises readiness and records results.",
        ]
        if self.runtime.layout.project_root != self.runtime.layout.runtime_owner_root:
            blocked_reasons.append(
                "Run merge supervision from the canonical owner repo, not from a "
                "provisioned worktree."
            )

        all_packets = materialize_current_packets(
            snapshot,
            read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger")),
        )
        packet_index = {
            packet.work_id: index for index, packet in enumerate(all_packets)
        }
        packets = [
            packet
            for packet in all_packets
            if target_work_id is None or packet.work_id == target_work_id
        ]
        worktree_entries = [
            entry
            for entry in self._latest_worktree_entries()
            if target_work_id is None or entry.work_id == target_work_id
        ]
        worktree_by_id = {entry.work_id: entry for entry in worktree_entries}
        integration_records = self._read_integration_history()
        latest_outcomes = self._latest_outcomes(integration_records)
        assignments_by_id: dict[str, ProvisionedWorktree] = {}
        if worktree_entries:
            try:
                observed = self.worktrees.observe_assignments(entries=worktree_entries)
            except (OSError, ValueError) as exc:
                blocked_reasons.append(str(exc))
            else:
                assignments_by_id = {entry.work_id: entry for entry in observed}

        candidates: list[IntegrationCandidateContext] = []
        branch_exists_cache: dict[str, bool] = {}
        dirty_cache: dict[Path, bool] = {}
        for packet in packets:
            worktree_entry = worktree_by_id.get(packet.work_id)
            if worktree_entry is None:
                continue
            assignment = assignments_by_id.get(packet.work_id)
            latest_record = latest_outcomes.get(packet.work_id)
            candidate = self._candidate_model(
                packet=packet,
                worktree_entry=worktree_entry,
                assignment=assignment,
                latest_record=latest_record,
                branch_exists_cache=branch_exists_cache,
                dirty_cache=dirty_cache,
            )
            candidates.append(
                IntegrationCandidateContext(
                    packet=packet,
                    worktree_entry=worktree_entry,
                    assignment=assignment,
                    latest_record=latest_record,
                    candidate=candidate,
                )
            )

        candidates.sort(
            key=lambda entry: (
                _STATUS_ORDER[entry.candidate.status],
                _priority_rank(entry.packet.merge_priority),
                packet_index.get(entry.packet.work_id, len(packet_index)),
            )
        )
        return IntegrationContext(
            snapshot=snapshot,
            candidates=candidates,
            blocked_reasons=blocked_reasons,
            notes=notes,
        )

    def _candidate_model(
        self,
        *,
        packet: WorkPacketRecord,
        worktree_entry: WorktreeRecord,
        assignment: ProvisionedWorktree | None,
        latest_record: IntegrationLedgerRecord | None,
        branch_exists_cache: dict[str, bool],
        dirty_cache: dict[Path, bool],
    ) -> IntegrationCandidate:
        blocked_reasons: list[str] = []
        notes: list[str] = []
        dirty: bool | None = None

        strategy = packet.integration_strategy
        if strategy not in _ALLOWED_STRATEGIES:
            blocked_reasons.append(
                f"Packet integration strategy is missing or unsupported: {strategy!r}."
            )
        if not packet.merge_priority:
            blocked_reasons.append("Packet merge priority is missing.")
        if not self._branch_exists_cached(worktree_entry.branch, branch_exists_cache):
            blocked_reasons.append(f"Integration branch no longer exists: {worktree_entry.branch}")
        if not self._branch_exists_cached(
            worktree_entry.base_branch,
            branch_exists_cache,
        ):
            blocked_reasons.append(f"Base branch no longer exists: {worktree_entry.base_branch}")
        if packet.status not in _DONE_STATUSES:
            blocked_reasons.append(
                f"{packet.work_id} is not complete yet, so merge supervision cannot "
                "mark it terminal."
            )
        if assignment is not None and assignment.status == "active":
            dirty = self._merge_relevant_dirtiness(assignment.path, dirty_cache)
        if dirty:
            blocked_reasons.append(
                f"{packet.work_id} still has uncommitted worktree changes."
            )
        if worktree_entry.status == "closed":
            notes.append(
                "The worktree was already closed; merge supervision will operate "
                "by branch."
            )
        if assignment is not None and assignment.status == "active" and dirty is False:
            notes.append("The observed worktree is clean.")

        latest_outcome = latest_record.outcome if latest_record is not None else None
        if latest_outcome == "merged":
            blocked_reasons = []
            status = "merged"
            notes.append("A terminal merged outcome is already recorded.")
        elif latest_outcome == "conflicted":
            status = "conflicted"
            notes.append("The latest recorded integration outcome is conflicted.")
        elif blocked_reasons:
            status = "blocked"
        else:
            status = "ready"

        return IntegrationCandidate(
            work_id=packet.work_id,
            title=packet.title,
            packet_status=packet.status,
            status=status,
            merge_priority=packet.merge_priority,
            integration_strategy=packet.integration_strategy,
            branch=worktree_entry.branch,
            base_branch=worktree_entry.base_branch,
            worktree_status=worktree_entry.status,
            latest_outcome=latest_outcome,
            dirty=dirty,
            blocked_reasons=blocked_reasons,
            notes=notes,
        )

    def _latest_worktree_entries(self) -> list[WorktreeRecord]:
        worktree_path = self.runtime.layout.ledger_path("worktree-ledger")
        latest_by_work_id: dict[str, WorktreeRecord] = {}
        for record in read_worktree_ledger(worktree_path):
            if not isinstance(record, WorktreeRecord):
                continue
            latest_by_work_id[record.work_id] = record
        return list(latest_by_work_id.values())

    def _read_integration_history(self) -> list[IntegrationLedgerRecord]:
        return read_model_ledger(
            self.runtime.layout.ledger_path("integration-ledger"),
            IntegrationLedgerRecord,
        )

    def _latest_outcomes(
        self,
        records: Sequence[IntegrationLedgerRecord],
    ) -> dict[str, IntegrationLedgerRecord]:
        latest: dict[str, IntegrationLedgerRecord] = {}
        for record in records:
            latest[record.work_id] = record
        return latest

    def _branch_exists(self, branch: str) -> bool:
        try:
            completed = subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                cwd=self.runtime.layout.runtime_owner_root,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
            )
        except OSError as exc:
            raise ValueError(f"Could not inspect git branch `{branch}`: {exc}") from exc
        return completed.returncode == 0

    def _branch_exists_cached(
        self,
        branch: str,
        cache: dict[str, bool],
    ) -> bool:
        """Return cached branch existence within one integration pass."""

        if branch not in cache:
            cache[branch] = self._branch_exists(branch)
        return cache[branch]

    def _record_notes(
        self,
        candidate: IntegrationCandidateContext,
        outcome: IntegrationOutcome,
    ) -> list[str]:
        notes = list(candidate.candidate.notes)
        if outcome == "merged":
            notes.append("Outcome recorded as a terminal merged result.")
        else:
            notes.append("Outcome recorded as an explicit conflict report.")
        return notes

    def _has_merge_relevant_changes(self, worktree_path: Path) -> bool:
        """Return whether a worktree has non-system dirty changes."""

        try:
            completed = subprocess.run(
                [
                    "git",
                    "status",
                    "--porcelain=v1",
                    "--untracked-files=all",
                    "--no-renames",
                    "-z",
                ],
                cwd=worktree_path,
                capture_output=True,
                text=False,
                check=False,
                shell=False,
            )
        except OSError as exc:
            raise ValueError(
                f"Could not inspect worktree dirtiness in {worktree_path}: {exc}"
            ) from exc
        if completed.returncode != 0:
            raise ValueError(
                f"Could not inspect worktree dirtiness in {worktree_path}."
            )
        raw_entries = completed.stdout.decode("utf-8", errors="surrogateescape").split("\0")
        for entry in raw_entries:
            if not entry or len(entry) < 4:
                continue
            relative_path = entry[3:].replace("\\", "/")
            if any(fnmatchcase(relative_path, pattern) for pattern in _SYSTEM_DIRTY_IGNORES):
                continue
            return True
        return False

    def _merge_relevant_dirtiness(
        self,
        worktree_path: Path,
        cache: dict[Path, bool],
    ) -> bool:
        """Return cached merge-relevant dirtiness for one worktree path."""

        if worktree_path not in cache:
            cache[worktree_path] = self._has_merge_relevant_changes(worktree_path)
        return cache[worktree_path]

    def _blocked_record(
        self,
        *,
        plan_revision: str | None,
        work_id: str | None,
        summary: str,
        blocked_reasons: list[str],
    ) -> IntegrationRecordReport:
        return IntegrationRecordReport(
            status="blocked",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            plan_revision=plan_revision,
            work_id=work_id,
            summary=summary,
            latest_record_path=str(self._latest_record_path()),
            blocked_reasons=blocked_reasons,
        )

    def _persist_plan(self, report: IntegrationPlanReport) -> None:
        self._ensure_integration_root()
        write_json_document(self._current_plan_path(), report)

    def _build_and_persist_plan(self) -> IntegrationPlanReport:
        """Build the current plan report and persist it when owner-root policy allows."""

        report = self._plan_report()
        if self._should_persist_plan(report):
            self._persist_plan(report)
        return report

    def _should_persist_plan(self, report: IntegrationPlanReport) -> bool:
        """Return whether the current repo may write the canonical plan artifact."""

        return (
            self.runtime.layout.project_root == self.runtime.layout.runtime_owner_root
            and report.project_root == report.runtime_owner_root
        )

    def _persist_record(
        self,
        record: IntegrationLedgerRecord,
        report: IntegrationRecordReport,
    ) -> None:
        self._ensure_integration_root()
        write_json_document(self._latest_record_path(), record)
        write_json_document(self._last_report_path(), report)

    def _ensure_integration_root(self) -> Path:
        root = self.runtime.layout.runtime_root / "integration"
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _current_plan_path(self) -> Path:
        return self.runtime.layout.runtime_root / "integration" / "current-plan.json"

    def _latest_record_path(self) -> Path:
        return self.runtime.layout.runtime_root / "integration" / "latest-record.json"

    def _last_report_path(self) -> Path:
        return self.runtime.layout.runtime_root / "integration" / "last-report.json"


def _priority_rank(priority: str | None) -> int:
    """Return the deterministic rank for one merge priority."""

    if priority is None:
        return len(_PRIORITY_ORDER)
    return _PRIORITY_ORDER.get(priority, len(_PRIORITY_ORDER))


def _integration_id(work_id: str) -> str:
    """Return a durable-enough integration record identifier."""

    return (
        f"int-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _session_id(work_id: str) -> str:
    """Build a durable integration session identifier."""

    return (
        f"sess-integration-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
