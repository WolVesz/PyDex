"""Workflow service for the PyDex initialize engine."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydex.initialize import InitializeContext, InitializeExecution, InitializeRuntimeService
from pydex.models.state import (
    ProgressRecord,
    SessionRecord,
    StateSnapshot,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import (
    read_progress_ledger,
    read_session_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService
from pydex.workflows.initialize.models import (
    InitializeCommandReport,
    InitializeInspectReport,
    InitializeRunReport,
)

_BOOTSTRAP_ACCEPTED_DEFAULTS = (
    "Use `uv` with a repo-local `.venv/`.",
    "Keep tool configuration in `pyproject.toml` and runtime config in `config/*.yaml`.",
    "Use Pyright, pytest with greater-than-95-percent coverage, Ruff, and `pip-audit`.",
    "Prefer Typer for CLIs and FastAPI for APIs.",
    "Keep raw parameterized SQL in `sql/*.sql` and avoid ORM defaults.",
)


class InitializeWorkflowService:
    """Inspect and apply the native PyDex initialize workflow."""

    def __init__(self, start: Path | None = None):
        self.start = (start or Path.cwd()).resolve()
        try:
            self.runtime = RuntimeStateService(self.start)
        except FileNotFoundError:
            self.runtime = None
            project_root = self.start
        else:
            project_root = self.runtime.layout.project_root
        self.initializer = InitializeRuntimeService(project_root)

    def inspect_current_project(self) -> InitializeInspectReport:
        """Inspect the active project and report the resolved initialize posture."""

        if self.runtime is None:
            context = self._bootstrap_context()
        else:
            snapshot = self.runtime.derive_current_views()
            context = self._build_context(
                snapshot.plan.plan_revision,
                snapshot.work.next_ready_work_id,
            )
        inspection = self.initializer.inspect(context)
        status = "blocked" if inspection.blocked_reasons else "ready"
        return InitializeInspectReport(
            status=status,
            project_root=str(inspection.project_root),
            project_name=inspection.project_name,
            module_name=inspection.module_name,
            profile=inspection.profile,
            python_version=inspection.python_version,
            python_version_source=inspection.python_version_source,
            requires_python=inspection.requires_python,
            plan_revision=inspection.plan_revision,
            next_ready_work_id=inspection.next_ready_work_id,
            worktree_policy=inspection.worktree_policy,
            pydantic_heavy=inspection.pydantic_heavy,
            missing_paths=[str(path) for path in inspection.missing_paths],
            blocked_reasons=list(inspection.blocked_reasons),
            notes=list(inspection.notes),
            validation_commands=[
                InitializeCommandReport(
                    name=command.name,
                    display=command.display,
                    argv=list(command.argv),
                )
                for command in inspection.validation_commands
            ],
        )

    def apply_current_project(
        self,
        *,
        allow_toolchain_install: bool = False,
    ) -> InitializeRunReport:
        """Apply initialization for the active project and validate the harness."""

        if self.runtime is None:
            packet = None
            context = self._bootstrap_context()
            plan_revision = context.plan_revision
            updated_snapshot = None
        else:
            snapshot = self.runtime.derive_current_views()
            plan_revision = snapshot.plan.plan_revision
            packet = self._packet_for_context(plan_revision, snapshot.work.next_ready_work_id)
            context = self._build_context(plan_revision, snapshot.work.next_ready_work_id)
            updated_snapshot = snapshot
        execution = self.initializer.apply(
            context,
            allow_toolchain_install=allow_toolchain_install,
        )
        status = "blocked" if execution.blocked_reasons else "initialized"
        next_ready_work_id = execution.inspection.next_ready_work_id
        if self.runtime is not None and not execution.blocked_reasons and packet is not None:
            updated_snapshot = self._append_completion_records(
                packet=packet,
                execution=execution,
                plan_revision=plan_revision,
            )
            next_ready_work_id = updated_snapshot.work.next_ready_work_id
        return InitializeRunReport(
            status=status,
            project_root=str(execution.inspection.project_root),
            plan_revision=(
                updated_snapshot.plan.plan_revision
                if updated_snapshot is not None
                else execution.inspection.plan_revision
            ),
            next_ready_work_id=next_ready_work_id,
            created_files=[str(path) for path in execution.created_files],
            updated_files=[str(path) for path in execution.updated_files],
            preserved_files=[str(path) for path in execution.preserved_files],
            blocked_reasons=list(execution.blocked_reasons),
            notes=list(execution.notes),
            toolchain_results=[
                InitializeCommandReport(
                    name=result.name,
                    display=result.display,
                    argv=list(result.argv),
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
                for result in execution.toolchain_results
            ],
            validation_results=[
                InitializeCommandReport(
                    name=result.name,
                    display=result.display,
                    argv=list(result.argv),
                    returncode=result.returncode,
                    stdout=result.stdout,
                    stderr=result.stderr,
                )
                for result in execution.validation_results
            ],
        )

    def _bootstrap_context(self) -> InitializeContext:
        """Return a bounded context for greenfield bootstrap outside canonical state."""

        return InitializeContext(
            plan_revision="bootstrap",
            next_ready_work_id=None,
            target_outcome="Bootstrap a Python-first project with PyDex.",
            desired_final_output="A runnable PyDex-managed Python repository.",
            purpose="Initialize the repository for disciplined Python development.",
            accepted_defaults=_BOOTSTRAP_ACCEPTED_DEFAULTS,
            worktree_policy=None,
        )

    def _build_context(
        self,
        plan_revision: str | None,
        next_ready_work_id: str | None,
    ) -> InitializeContext:
        runtime = self.runtime
        assert runtime is not None
        snapshot = runtime.derive_current_views()
        packet = self._packet_for_context(plan_revision, next_ready_work_id)
        return InitializeContext(
            plan_revision=plan_revision,
            next_ready_work_id=next_ready_work_id,
            target_outcome=snapshot.intent.target_outcome,
            desired_final_output=snapshot.intent.desired_final_output,
            purpose=snapshot.intent.purpose,
            accepted_defaults=tuple(snapshot.intent.accepted_defaults),
            worktree_policy=packet.worktree_policy if packet is not None else None,
        )

    def _packet_for_context(
        self,
        plan_revision: str | None,
        next_ready_work_id: str | None,
    ) -> WorkPacketRecord | None:
        runtime = self.runtime
        assert runtime is not None
        progress = read_progress_ledger(runtime.layout.ledger_path("progress-ledger"))
        packets = self._current_packets(progress, plan_revision)
        if next_ready_work_id is not None:
            matched_packet = next(
                (
                    packet
                    for packet in packets
                    if packet.work_id == next_ready_work_id
                    and self._is_initialize_packet(packet)
                ),
                None,
            )
            if matched_packet is not None:
                return matched_packet
        return next(
            (
                packet
                for packet in packets
                if self._is_initialize_packet(packet)
            ),
            None,
        )

    def _current_packets(
        self,
        progress: list[ProgressRecord],
        plan_revision: str | None,
    ) -> list[WorkPacketRecord]:
        packets = [record for record in progress if isinstance(record, WorkPacketRecord)]
        scoped = [
            packet
            for packet in packets
            if plan_revision is None or packet.plan_revision == plan_revision
        ]
        authoritative = [packet for packet in scoped if packet.authoritative_packet]
        return authoritative if authoritative else scoped

    def _append_completion_records(
        self,
        *,
        packet: WorkPacketRecord,
        execution: InitializeExecution,
        plan_revision: str | None,
    ) -> StateSnapshot:
        runtime = self.runtime
        assert runtime is not None
        timestamp = _utc_now()
        evidence = _initialize_done_evidence(execution)
        progress_record = WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id=packet.work_id,
            status="done",
            summary=f"Initialized {packet.work_id}: {packet.objective}",
            plan_revision=plan_revision,
            validation_state="passed",
            next_step="Advance to the next dependency-ready packet.",
            actor="pydex",
            done_evidence=evidence,
        )
        session_record = SessionRecord(
            timestamp=timestamp,
            session_id=_session_id(packet.work_id),
            event="initialize_apply",
            mode="initialize",
            status="done",
            summary=f"Initialized {packet.work_id}.",
            next_step="Advance to the next dependency-ready packet.",
            cwd=str(runtime.layout.project_root),
            objective=packet.objective,
        )

        progress_path = runtime.layout.ledger_path("progress-ledger")
        session_path = runtime.layout.ledger_path("session-ledger")
        progress_ledger = read_progress_ledger(progress_path)
        session_ledger = read_session_ledger(session_path)
        if packet.work_id not in runtime.derive_current_views().work.done_work_ids:
            progress_ledger.append(progress_record)
            session_ledger.append(session_record)
        write_model_ledgers_atomically(
            [
                (progress_path, progress_ledger),
                (session_path, session_ledger),
            ]
        )
        return runtime.write_current_views()

    def _is_initialize_packet(self, packet: WorkPacketRecord) -> bool:
        """Return whether the packet belongs to the initialize workflow."""

        return (
            "initialize" in packet.work_id.lower()
            or "initialize" in packet.title.lower()
            or packet.handoff_target in {"$initialize", "pydex initialize"}
        )


def _initialize_done_evidence(execution: InitializeExecution) -> list[str]:
    """Build durable done evidence from a successful initialize execution."""

    created = [str(path) for path in execution.created_files]
    updated = [str(path) for path in execution.updated_files]
    evidence: list[str] = []
    if created:
        evidence.append("Created files: " + ", ".join(created))
    if updated:
        evidence.append("Updated files: " + ", ".join(updated))
    evidence.extend(
        f"Passed validation: {result.display}"
        for result in execution.validation_results
        if result.returncode == 0
    )
    return evidence


def _session_id(work_id: str) -> str:
    """Build a durable initialize session identifier."""

    return (
        f"sess-initialize-{work_id}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
