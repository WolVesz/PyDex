"""Conservative packet-based team orchestration for PyDex."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4

from pydex.models.state import (
    SessionRecord,
    StateSnapshot,
    WorkPacketRecord,
    WorkStatusRecord,
    WorktreeRecord,
)
from pydex.orchestration.models import (
    TeamCloseReport,
    TeamPacketCandidate,
    TeamPlanReport,
    TeamProvisionReport,
    TeamStatusReport,
    WorktreeAssignment,
)
from pydex.state.ledger import (
    read_progress_ledger,
    read_session_ledger,
    read_worktree_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.replay import materialize_current_packets
from pydex.state.service import RuntimeStateService
from pydex.worktrees import ProvisionedWorktree, WorktreeService

_DEVELOP_HANDOFFS = {"$develop", "pydex develop"}
_ACTIVE_STATUSES = {"active", "in_progress"}
_DONE_STATUSES = {"completed", "done", "resolved"}
_SYSTEM_SCOPE_IGNORES = (
    ".pydex/**",
    ".codex-memory/**",
    ".pytest_cache/**",
    ".ruff_cache/**",
    ".mypy_cache/**",
    "__pycache__/**",
    "**/__pycache__/**",
)


@dataclass(frozen=True)
class PacketSelection:
    """Internal candidate state for one packet in a worker-wave plan."""

    packet: WorkPacketRecord
    packet_status: str
    allowed_scope_roots: list[str]
    selection_reasons: list[str]


@dataclass(frozen=True)
class TeamPlanningContext:
    """Internal orchestration planning result."""

    snapshot: StateSnapshot
    selected: list[PacketSelection]
    rejected: list[PacketSelection]
    blocked_reasons: list[str]
    notes: list[str]
    base_branch: str | None


class TeamOrchestrationService:
    """Inspect, provision, and close conservative packet-based worktree waves."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        self.worktrees = WorktreeService(start)

    def inspect_current_wave(
        self,
        *,
        requested_work_ids: list[str] | None = None,
        max_workers: int | None = None,
    ) -> TeamPlanReport:
        """Inspect the current orchestration posture without mutating state."""

        return self._plan_report(
            requested_work_ids=requested_work_ids or [],
            max_workers=max_workers,
        )

    def plan_current_wave(
        self,
        *,
        requested_work_ids: list[str] | None = None,
        max_workers: int | None = None,
    ) -> TeamPlanReport:
        """Return the next conservative worker-wave plan."""

        return self._plan_report(
            requested_work_ids=requested_work_ids or [],
            max_workers=max_workers,
        )

    def provision_current_wave(
        self,
        *,
        requested_work_ids: list[str] | None = None,
        max_workers: int | None = None,
    ) -> TeamProvisionReport:
        """Provision worktrees for the currently selected worker wave."""

        context = self._plan_context(
            requested_work_ids=requested_work_ids or [],
            max_workers=max_workers,
        )
        plan = self._report_from_context(context)
        if plan.status != "ready":
            return TeamProvisionReport(
                status=plan.status,
                project_root=plan.project_root,
                runtime_owner_root=plan.runtime_owner_root,
                plan_revision=plan.plan_revision,
                wave_id=plan.wave_id,
                base_branch=plan.base_branch,
                worktree_root=plan.worktree_root,
                serial_fallback_work_id=plan.serial_fallback_work_id,
                provisioned_worktrees=[],
                blocked_reasons=list(plan.blocked_reasons),
                notes=list(plan.notes),
            )

        wave_id = _wave_id()
        created_records: list[WorktreeRecord] = []
        created_assignments: list[ProvisionedWorktree] = []
        try:
            for selection in context.selected:
                record, assignment = self.worktrees.provision(
                    packet=selection.packet,
                    wave_id=wave_id,
                )
                created_records.append(record)
                created_assignments.append(assignment)
        except (OSError, ValueError) as exc:
            blocked_reasons = [str(exc)]
            notes = list(context.notes)
            cleanup_records: list[WorktreeRecord] = []
            residual_records: list[WorktreeRecord] = []
            if created_records:
                notes.append(
                    "Provisioning failed after partial creation. PyDex attempted forced cleanup."
                )
                for record in reversed(created_records):
                    try:
                        close_record, _assignment = self.worktrees.close(
                            active_entry=record,
                            force=True,
                        )
                        cleanup_records.append(close_record)
                    except (OSError, ValueError) as cleanup_exc:
                        blocked_reasons.append(str(cleanup_exc))
                        residual_records.append(record)
                progress_records = [
                    WorkStatusRecord(
                        timestamp=_utc_now(),
                        record_type="work_status",
                        work_id=record.work_id,
                        status="blocked",
                        summary=f"Team provisioning failed for {record.work_id}.",
                        plan_revision=context.snapshot.plan.plan_revision,
                        validation_state="blocked",
                        next_step=(
                            "Inspect the residual worktree state before retrying team "
                            "orchestration."
                        ),
                        actor="pydex",
                        validation_notes=blocked_reasons,
                    )
                    for record in residual_records
                ]
                session_records = [
                    SessionRecord(
                        timestamp=_utc_now(),
                        session_id=_session_id(record.work_id),
                        event="team_provision_failed",
                        mode="team",
                        status="blocked",
                        summary=f"Provisioning failed for {record.work_id}.",
                        next_step=(
                            "Inspect the residual worktree state before retrying team "
                            "orchestration."
                        ),
                        cwd=str(self.runtime.layout.project_root),
                        objective=record.summary or f"Provision worktree for {record.work_id}",
                    )
                    for record in created_records
                ]
                self._append_state_updates(
                    worktree_records=[*created_records, *cleanup_records],
                    progress_records=progress_records or None,
                    session_records=session_records,
                )
            return TeamProvisionReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
                plan_revision=context.snapshot.plan.plan_revision,
                wave_id=wave_id,
                base_branch=context.base_branch,
                worktree_root=str(self.worktrees.derive_worktree_root()),
                serial_fallback_work_id=None,
                provisioned_worktrees=[],
                blocked_reasons=blocked_reasons,
                notes=notes,
            )

        timestamp = _utc_now()
        progress_records = [
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id=selection.packet.work_id,
                status="in_progress",
                summary=f"Provisioned team worktree for {selection.packet.work_id}.",
                plan_revision=context.snapshot.plan.plan_revision,
                validation_state="pending",
                next_step="Develop inside the provisioned worktree and keep scope bounded.",
                actor="pydex",
                validation_notes=[f"worktree={assignment.path}"],
            )
            for selection, assignment in zip(context.selected, created_assignments, strict=True)
        ]
        session_records = [
            SessionRecord(
                timestamp=timestamp,
                session_id=_session_id(selection.packet.work_id),
                event="team_provision",
                mode="team",
                status="in_progress",
                summary=f"Provisioned worktree for {selection.packet.work_id}.",
                next_step="Develop inside the provisioned worktree and preserve packet scope.",
                cwd=str(self.runtime.layout.project_root),
                objective=selection.packet.objective,
            )
            for selection in context.selected
        ]
        self._append_state_updates(
            worktree_records=created_records,
            progress_records=progress_records,
            session_records=session_records,
        )

        return TeamProvisionReport(
            status="provisioned",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            plan_revision=context.snapshot.plan.plan_revision,
            wave_id=wave_id,
            base_branch=context.base_branch,
            worktree_root=str(self.worktrees.derive_worktree_root()),
            serial_fallback_work_id=None,
            provisioned_worktrees=[
                _assignment_model(assignment) for assignment in created_assignments
            ],
            blocked_reasons=[],
            notes=[
                *context.notes,
                "Selected packets were marked in-progress in canonical runtime state.",
            ],
        )

    def worktree_status(self) -> TeamStatusReport:
        """Return the current observed status of provisioned worktrees."""

        blocked_reasons: list[str] = []
        notes: list[str] = []
        try:
            latest_entries = [
                entry for entry in self._latest_worktree_entries() if entry.status == "active"
            ]
            assignments = [
                _assignment_model(entry)
                for entry in self.worktrees.observe_assignments(entries=latest_entries)
            ]
        except (OSError, ValueError) as exc:
            blocked_reasons.append(str(exc))
            assignments = []
        if not assignments and not blocked_reasons:
            notes.append("No provisioned worktrees are currently recorded.")
        return TeamStatusReport(
            status="blocked" if blocked_reasons else "ready",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            worktree_root=str(self.worktrees.derive_worktree_root()),
            entries=assignments,
            blocked_reasons=blocked_reasons,
            notes=notes,
        )

    def close_worktree(
        self,
        *,
        work_id: str,
        force: bool = False,
    ) -> TeamCloseReport:
        """Close one provisioned worktree and persist its lifecycle record."""

        snapshot = self.runtime.derive_current_views()
        active_entry = self._active_worktree_entry(work_id)
        if active_entry is None:
            return TeamCloseReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
                plan_revision=snapshot.plan.plan_revision,
                blocked_reasons=[f"No active worktree is recorded for {work_id}."],
                notes=[],
            )

        packet_is_active = work_id in snapshot.work.active_work_ids
        if packet_is_active and not force:
            return TeamCloseReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
                plan_revision=snapshot.plan.plan_revision,
                blocked_reasons=[
                    f"{work_id} is still active. Complete or block the packet first, or rerun "
                    "with --force."
                ],
                notes=[],
            )

        try:
            close_record, assignment = self.worktrees.close(
                active_entry=active_entry,
                force=force,
            )
        except (OSError, ValueError) as exc:
            return TeamCloseReport(
                status="blocked",
                project_root=str(self.runtime.layout.project_root),
                runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
                plan_revision=snapshot.plan.plan_revision,
                blocked_reasons=[str(exc)],
                notes=[],
            )

        progress_records: list[WorkStatusRecord] = []
        notes = list(assignment.notes)
        if force and packet_is_active:
            progress_records.append(
                WorkStatusRecord(
                    timestamp=_utc_now(),
                    record_type="work_status",
                    work_id=work_id,
                    status="blocked",
                    summary=f"Force-closed active worktree for {work_id}.",
                    plan_revision=snapshot.plan.plan_revision,
                    validation_state="blocked",
                    next_step=(
                        "Decide whether to reprovision the worktree or resume the "
                        "packet serially."
                    ),
                    actor="pydex",
                    validation_notes=[
                        "The worktree was removed with --force while the packet was active."
                    ],
                )
            )
            notes.append(
                "The packet was moved to blocked because the active worktree was "
                "force-closed."
            )

        session_record = SessionRecord(
            timestamp=_utc_now(),
            session_id=_session_id(work_id),
            event="team_close",
            mode="team",
            status="done",
            summary=f"Closed worktree for {work_id}.",
            next_step="Advance to merge supervision or reopen the packet if more work is needed.",
            cwd=str(self.runtime.layout.project_root),
            objective=f"Close worktree for {work_id}",
        )
        self._append_state_updates(
            worktree_records=[close_record],
            progress_records=progress_records,
            session_records=[session_record],
        )
        return TeamCloseReport(
            status="closed",
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            plan_revision=snapshot.plan.plan_revision,
            closed_worktree=_assignment_model(assignment),
            blocked_reasons=[],
            notes=notes,
        )

    def _plan_report(
        self,
        *,
        requested_work_ids: list[str],
        max_workers: int | None,
    ) -> TeamPlanReport:
        context = self._plan_context(
            requested_work_ids=requested_work_ids,
            max_workers=max_workers,
        )
        return self._report_from_context(context)

    def _report_from_context(self, context: TeamPlanningContext) -> TeamPlanReport:
        """Render a public team-plan report from one planning context."""

        status = "blocked" if context.blocked_reasons else "ready"
        if status == "ready" and context.selected and context.base_branch is None:
            status = "blocked"
        serial_fallback_work_id: str | None = None
        if not context.blocked_reasons and not context.selected:
            status = "serial_fallback"
            serial_fallback_work_id = context.snapshot.work.next_ready_work_id
        return TeamPlanReport(
            status=status,
            project_root=str(self.runtime.layout.project_root),
            runtime_owner_root=str(self.runtime.layout.runtime_owner_root),
            runtime_state_root=str(self.runtime.layout.runtime_root),
            plan_revision=context.snapshot.plan.plan_revision,
            next_ready_work_id=context.snapshot.work.next_ready_work_id,
            worktree_root=str(self.worktrees.derive_worktree_root()),
            base_branch=context.base_branch,
            wave_id=_wave_id() if status == "ready" else None,
            selected_packets=[_candidate_model(entry) for entry in context.selected],
            rejected_packets=[_candidate_model(entry) for entry in context.rejected],
            serial_fallback_work_id=serial_fallback_work_id,
            blocked_reasons=list(context.blocked_reasons),
            notes=list(context.notes),
        )

    def _plan_context(
        self,
        *,
        requested_work_ids: list[str],
        max_workers: int | None,
    ) -> TeamPlanningContext:
        if max_workers is not None and max_workers < 1:
            snapshot = self.runtime.derive_current_views()
            return TeamPlanningContext(
                snapshot=snapshot,
                selected=[],
                rejected=[],
                blocked_reasons=["--max-workers must be at least 1 when provided."],
                notes=[],
                base_branch=None,
            )

        snapshot = self.runtime.derive_current_views()
        progress = read_progress_ledger(self.runtime.layout.ledger_path("progress-ledger"))
        packets = materialize_current_packets(snapshot, progress)
        ready_packets = [
            packet for packet in packets if packet.work_id in snapshot.work.ready_work_ids
        ]
        blocked_reasons: list[str] = []
        notes = [
            "Serial execution remains the default; PyDex only selects explicitly "
            "parallel-safe packets.",
        ]

        if snapshot.work.active_work_ids:
            blocked_reasons.append(
                "An active packet already exists. Resolve the active lane before "
                "provisioning a worker wave."
            )
        if requested_work_ids:
            ready_by_id = {packet.work_id: packet for packet in ready_packets}
            missing = [work_id for work_id in requested_work_ids if work_id not in ready_by_id]
            if missing:
                blocked_reasons.append(
                    "Requested work packets are not dependency-ready: " + ", ".join(missing)
                )
            ready_packets = [
                ready_by_id[work_id]
                for work_id in requested_work_ids
                if work_id in ready_by_id
            ]

        selected: list[PacketSelection] = []
        rejected: list[PacketSelection] = []
        selected_roots: list[list[str]] = []
        for packet in ready_packets:
            reasons: list[str] = []
            roots = _allowed_scope_roots(packet, project_root=self.runtime.layout.project_root)
            if packet.handoff_target not in _DEVELOP_HANDOFFS:
                reasons.append("Only develop-handoff packets can enter a team wave.")
            if not packet.parallel_safe:
                reasons.append("Packet is not marked parallel-safe.")
            if packet.worker_count_limit is None or packet.worker_count_limit < 1:
                reasons.append("Packet is missing a valid worker_count_limit.")
            if packet.worktree_policy != "required":
                reasons.append("Packet must require worktree isolation before team provisioning.")
            if not packet.branch_policy:
                reasons.append("Packet is missing a branch policy.")
            if not packet.integration_strategy:
                reasons.append("Packet is missing an integration strategy.")
            if not packet.merge_priority:
                reasons.append("Packet is missing a merge priority.")
            if not roots:
                reasons.append(
                    "Packet has no concrete allowed write-scope roots for overlap checks."
                )
            if not self._dependencies_satisfied(packet, snapshot):
                reasons.append("Packet dependencies are not all complete.")
            if max_workers is not None and len(selected) >= max_workers:
                reasons.append("Selection hit the requested --max-workers limit.")
            if roots and any(_roots_overlap(roots, prior_roots) for prior_roots in selected_roots):
                reasons.append("Allowed write scopes overlap with another selected packet.")

            selection = PacketSelection(
                packet=packet,
                packet_status="ready",
                allowed_scope_roots=roots,
                selection_reasons=reasons,
            )
            if reasons:
                rejected.append(selection)
                continue
            selected.append(selection)
            selected_roots.append(roots)

        if requested_work_ids and rejected:
            blocked_reasons.extend(
                f"{entry.packet.work_id}: {'; '.join(entry.selection_reasons)}"
                for entry in rejected
            )

        base_branch: str | None = None
        if not blocked_reasons and selected:
            try:
                base_branch = self.worktrees.current_branch()
            except (OSError, ValueError) as exc:
                blocked_reasons.append(str(exc))

        if not blocked_reasons and not selected:
            fallback = snapshot.work.next_ready_work_id
            if fallback is not None:
                notes.append(
                    f"No safe worker wave was selected. Fall back to serial execution on "
                    f"{fallback}."
                )
            else:
                notes.append("No dependency-ready packet is currently available for orchestration.")

        return TeamPlanningContext(
            snapshot=snapshot,
            selected=selected,
            rejected=rejected,
            blocked_reasons=blocked_reasons,
            notes=notes,
            base_branch=base_branch,
        )

    def _dependencies_satisfied(
        self,
        packet: WorkPacketRecord,
        snapshot: StateSnapshot,
    ) -> bool:
        done_work_ids = set(snapshot.work.done_work_ids)
        return all(dependency in done_work_ids for dependency in packet.dependencies)

    def _latest_worktree_entries(self) -> list[WorktreeRecord]:
        records = read_worktree_ledger(self.runtime.layout.ledger_path("worktree-ledger"))
        latest_by_work_id: dict[str, WorktreeRecord] = {}
        for record in records:
            if not isinstance(record, WorktreeRecord):
                continue
            latest_by_work_id[record.work_id] = record
        return sorted(latest_by_work_id.values(), key=lambda entry: entry.work_id)

    def _active_worktree_entry(self, work_id: str) -> WorktreeRecord | None:
        latest_by_work_id = {
            entry.work_id: entry for entry in self._latest_worktree_entries()
        }
        entry = latest_by_work_id.get(work_id)
        if entry is None or entry.status != "active":
            return None
        return entry

    def _append_state_updates(
        self,
        *,
        worktree_records: list[WorktreeRecord],
        progress_records: list[WorkStatusRecord] | None = None,
        session_records: list[SessionRecord] | None = None,
    ) -> StateSnapshot:
        progress_path = self.runtime.layout.ledger_path("progress-ledger")
        session_path = self.runtime.layout.ledger_path("session-ledger")
        worktree_path = self.runtime.layout.ledger_path("worktree-ledger")

        progress_ledger = read_progress_ledger(progress_path)
        session_ledger = read_session_ledger(session_path)
        worktree_ledger = read_worktree_ledger(worktree_path)

        if progress_records:
            progress_ledger.extend(progress_records)
        if session_records:
            session_ledger.extend(session_records)
        worktree_ledger.extend(worktree_records)

        write_model_ledgers_atomically(
            [
                (progress_path, progress_ledger),
                (session_path, session_ledger),
                (worktree_path, worktree_ledger),
            ]
        )
        return self.runtime.write_current_views()


def _candidate_model(selection: PacketSelection) -> TeamPacketCandidate:
    """Convert an internal packet selection into a public candidate model."""

    packet = selection.packet
    return TeamPacketCandidate(
        work_id=packet.work_id,
        title=packet.title,
        packet_status=selection.packet_status,
        handoff_target=packet.handoff_target,
        parallel_safe=packet.parallel_safe,
        worktree_policy=packet.worktree_policy,
        branch_policy=packet.branch_policy,
        worker_count_limit=packet.worker_count_limit,
        merge_priority=packet.merge_priority,
        integration_strategy=packet.integration_strategy,
        allowed_scope_roots=list(selection.allowed_scope_roots),
        selection_reasons=list(selection.selection_reasons),
    )


def _assignment_model(assignment: ProvisionedWorktree) -> WorktreeAssignment:
    """Convert an observed worktree assignment into a public report model."""

    return WorktreeAssignment(
        worktree_id=assignment.worktree_id,
        work_id=assignment.work_id,
        branch=assignment.branch,
        base_branch=assignment.base_branch,
        path=str(assignment.path),
        status=assignment.status,
        wave_id=assignment.wave_id,
        notes=list(assignment.notes),
        dirty=assignment.dirty,
        git_registered=assignment.git_registered,
    )


def _allowed_scope_roots(packet: WorkPacketRecord, *, project_root: Path) -> list[str]:
    """Return normalized non-overlapping scope roots for a packet."""

    roots: list[str] = []
    for pattern in packet.allowed_write_paths:
        normalized = pattern.replace("\\", "/")
        if any(fnmatchcase(normalized, ignored) for ignored in _SYSTEM_SCOPE_IGNORES):
            continue
        root = _scope_root(normalized, project_root=project_root)
        if root is None or _is_system_scope_root(root) or root in roots:
            continue
        roots.append(root)
    return roots


def _scope_root(pattern: str, *, project_root: Path) -> str | None:
    """Return the comparable non-glob root for one allowed write pattern."""

    wildcard_index = len(pattern)
    for marker in ("*", "?", "["):
        marker_index = pattern.find(marker)
        if marker_index != -1:
            wildcard_index = min(wildcard_index, marker_index)
    prefix = pattern[:wildcard_index].rstrip("/\\")
    if not prefix:
        return None
    candidate = Path(prefix)
    resolved_project_root = project_root.resolve()
    if candidate.is_absolute():
        resolved_candidate = candidate.resolve()
    else:
        resolved_candidate = (resolved_project_root / candidate).resolve()
    try:
        return resolved_candidate.relative_to(resolved_project_root).as_posix()
    except ValueError:
        return None


def _roots_overlap(left: list[str], right: list[str]) -> bool:
    """Return whether two packet scope-root sets overlap conservatively."""

    for left_root in left:
        for right_root in right:
            if left_root == "." or right_root == ".":
                return True
            if left_root == right_root:
                return True
            if left_root.startswith(right_root + "/") or right_root.startswith(left_root + "/"):
                return True
    return False


def _is_system_scope_root(root: str) -> bool:
    """Return whether a normalized scope root targets canonical/system-managed state."""

    path_parts = Path(root).parts
    if any(part == "__pycache__" for part in path_parts):
        return True
    if not path_parts:
        return False
    return path_parts[0] in {
        ".pydex",
        ".codex-memory",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }

def _wave_id() -> str:
    """Return a durable-enough wave identifier."""

    return (
        "wave-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _session_id(work_id: str) -> str:
    """Build a durable team session identifier."""

    return (
        f"sess-team-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
