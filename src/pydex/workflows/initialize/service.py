"""Workflow service for the PyDex initialize engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydex.evidence import (
    EvidencePosture,
    ReuseDecision,
    ValidationCommandSpec,
    ValidationEvidenceService,
    build_validation_command_spec,
)
from pydex.initialize import (
    CommandExecution,
    InitializeCommand,
    InitializeContext,
    InitializeExecution,
    InitializeInspection,
    InitializeRuntimeService,
)
from pydex.models.state import (
    ProgressRecord,
    SessionRecord,
    StateSnapshot,
    ValidationEvidenceRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.readiness import intent_ambiguity_blockers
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


class InitializeWorkflowService:
    """Inspect and apply the native PyDex initialize workflow."""

    def __init__(self, start: Path | None = None):
        self.start = (start or Path.cwd()).resolve()
        self.runtime = RuntimeStateService(self.start)
        project_root = self.runtime.layout.project_root
        self.initializer = InitializeRuntimeService(project_root)

    def inspect_current_project(self) -> InitializeInspectReport:
        """Inspect the active project and report the resolved initialize posture."""

        snapshot = self.runtime.derive_current_views_read_only()
        context = self._build_context(
            snapshot.plan.plan_revision,
            snapshot.work.next_ready_work_id,
            snapshot=snapshot,
        )
        packet = self._packet_for_context(
            snapshot.plan.plan_revision,
            snapshot.work.next_ready_work_id,
        )
        inspection = self.initializer.inspect(context)
        inspection = _inspection_with_additional_blockers(
            inspection,
            intent_ambiguity_blockers(snapshot.intent),
        )
        posture = _evidence_posture(
            self.runtime.layout.project_root,
            packet,
            inspection,
            snapshot.plan.plan_revision,
        )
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
            evidence_ready=posture.evidence_ready,
            missing_evidence=posture.missing_evidence,
            stale_evidence=posture.stale_evidence,
            reusable_evidence=posture.reusable_evidence,
        )

    def apply_current_project(
        self,
        *,
        allow_toolchain_install: bool = False,
        reuse: bool = True,
        explain_reuse: bool = False,
    ) -> InitializeRunReport:
        """Apply initialization for the active project and validate the harness."""

        snapshot = self.runtime.derive_current_views()
        plan_revision = snapshot.plan.plan_revision
        packet = self._packet_for_context(plan_revision, snapshot.work.next_ready_work_id)
        context = self._build_context(
            plan_revision,
            snapshot.work.next_ready_work_id,
            snapshot=snapshot,
        )
        intent_blockers = intent_ambiguity_blockers(snapshot.intent)
        if intent_blockers:
            inspection = _inspection_with_additional_blockers(
                self.initializer.inspect(context),
                intent_blockers,
            )
            execution = InitializeExecution(
                inspection=inspection,
                created_files=tuple(),
                updated_files=tuple(),
                preserved_files=tuple(),
                toolchain_results=tuple(),
                validation_results=tuple(),
                notes=inspection.notes,
                blocked_reasons=inspection.blocked_reasons,
            )
            posture = _evidence_posture(
                self.runtime.layout.project_root,
                packet,
                execution.inspection,
                plan_revision,
            )
            return _initialize_run_report_from_execution(
                execution=execution,
                updated_snapshot=snapshot,
                next_ready_work_id=execution.inspection.next_ready_work_id,
                evidence_by_display={},
                posture=posture,
            )
        updated_snapshot = snapshot
        reuse_probe: InitializeReuseProbe | None = None
        evidence_by_display: dict[str, ValidationEvidenceRecord] = {}
        if reuse:
            inspection = self.initializer.inspect(context)
            reuse_probe = _probe_initialize_reuse(
                self.runtime.layout.project_root,
                packet,
                inspection,
                plan_revision,
            )
        execution = self.initializer.apply(
            context,
            allow_toolchain_install=allow_toolchain_install,
            validation_results_override=(
                reuse_probe.validation_results if reuse_probe is not None else None
            ),
        )
        if reuse_probe is not None and _validation_results_match_reuse(
            execution.validation_results,
            reuse_probe.validation_results,
        ):
            evidence_by_display = _record_initialize_reuse(reuse_probe)
        else:
            evidence_by_display = _record_initialize_evidence(
                self.runtime.layout.project_root,
                packet,
                execution,
                plan_revision,
            )
        evidence_blockers = _blocked_evidence_reasons(evidence_by_display)
        if evidence_blockers:
            execution = InitializeExecution(
                inspection=execution.inspection,
                created_files=execution.created_files,
                updated_files=execution.updated_files,
                preserved_files=execution.preserved_files,
                toolchain_results=execution.toolchain_results,
                validation_results=execution.validation_results,
                notes=execution.notes,
                blocked_reasons=(*execution.blocked_reasons, *evidence_blockers),
            )
        if reuse_probe is not None and explain_reuse and evidence_by_display:
            execution = InitializeExecution(
                inspection=execution.inspection,
                created_files=execution.created_files,
                updated_files=execution.updated_files,
                preserved_files=execution.preserved_files,
                toolchain_results=execution.toolchain_results,
                validation_results=execution.validation_results,
                notes=(
                    *execution.notes,
                    "Initialize validation reused matching baseline evidence.",
                ),
                blocked_reasons=execution.blocked_reasons,
            )
        next_ready_work_id = execution.inspection.next_ready_work_id
        if not execution.blocked_reasons and packet is not None:
            updated_snapshot = self._append_completion_records(
                packet=packet,
                execution=execution,
                plan_revision=plan_revision,
            )
            next_ready_work_id = updated_snapshot.work.next_ready_work_id
        posture = _evidence_posture(
            self.runtime.layout.project_root,
            packet,
            execution.inspection,
            plan_revision,
        )
        return _initialize_run_report_from_execution(
            execution=execution,
            updated_snapshot=updated_snapshot,
            next_ready_work_id=next_ready_work_id,
            evidence_by_display=evidence_by_display,
            posture=posture,
        )

    def _build_context(
        self,
        plan_revision: str | None,
        next_ready_work_id: str | None,
        *,
        snapshot: StateSnapshot | None = None,
    ) -> InitializeContext:
        runtime = self.runtime
        assert runtime is not None
        resolved_snapshot = snapshot or runtime.derive_current_views()
        packet = self._packet_for_context(plan_revision, next_ready_work_id)
        return InitializeContext(
            plan_revision=plan_revision,
            next_ready_work_id=next_ready_work_id,
            target_outcome=resolved_snapshot.intent.target_outcome,
            desired_final_output=resolved_snapshot.intent.desired_final_output,
            purpose=resolved_snapshot.intent.purpose,
            accepted_defaults=tuple(resolved_snapshot.intent.accepted_defaults),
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


def _inspection_with_additional_blockers(
    inspection: InitializeInspection,
    blockers: list[str],
) -> InitializeInspection:
    """Return an inspection with extra blockers appended without mutating it."""

    if not blockers:
        return inspection
    return InitializeInspection(
        project_root=inspection.project_root,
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
        missing_paths=inspection.missing_paths,
        scaffold_targets=inspection.scaffold_targets,
        notes=inspection.notes,
        blocked_reasons=tuple([*inspection.blocked_reasons, *blockers]),
        validation_commands=inspection.validation_commands,
        target_outcome=inspection.target_outcome,
        uv_command_prefix=inspection.uv_command_prefix,
    )


def _initialize_run_report_from_execution(
    *,
    execution: InitializeExecution,
    updated_snapshot: StateSnapshot,
    next_ready_work_id: str | None,
    evidence_by_display: dict[str, ValidationEvidenceRecord],
    posture: EvidencePosture,
) -> InitializeRunReport:
    """Render one initialize execution into the public workflow report."""

    return InitializeRunReport(
        status="blocked" if execution.blocked_reasons else "initialized",
        project_root=str(execution.inspection.project_root),
        plan_revision=updated_snapshot.plan.plan_revision,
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
                evidence_id=(
                    evidence_by_display[result.display].evidence_id
                    if result.display in evidence_by_display
                    else None
                ),
                evidence_status=(
                    evidence_by_display[result.display].status
                    if result.display in evidence_by_display
                    else None
                ),
                reused_from_evidence_id=(
                    evidence_by_display[result.display].reused_from_evidence_id
                    if result.display in evidence_by_display
                    else None
                ),
            )
            for result in execution.validation_results
        ],
        evidence_ready=posture.evidence_ready,
        missing_evidence=posture.missing_evidence,
        stale_evidence=posture.stale_evidence,
        reusable_evidence=posture.reusable_evidence,
    )


@dataclass(frozen=True)
class InitializeReuseProbe:
    """Reusable initialize validation decisions that have not yet been recorded."""

    reusable_commands: tuple[
        tuple[InitializeCommand, tuple[str, ...], ValidationCommandSpec, ReuseDecision],
        ...
    ]
    validation_results: tuple[CommandExecution, ...]


def _probe_initialize_reuse(
    project_root: Path,
    packet: WorkPacketRecord | None,
    inspection: InitializeInspection,
    plan_revision: str | None,
) -> InitializeReuseProbe | None:
    """Return reusable initialize validation decisions when all evidence is fresh."""

    if packet is None or inspection.blocked_reasons or inspection.missing_paths:
        return None
    service = ValidationEvidenceService(project_root)
    validation_results: list[CommandExecution] = []
    reusable_commands: list[
        tuple[InitializeCommand, tuple[str, ...], ValidationCommandSpec, ReuseDecision]
    ] = []
    for command in inspection.validation_commands:
        argv = _materialize_initialize_argv(command.argv, inspection.uv_command_prefix)
        spec = _initialize_command_spec(
            project_root=project_root,
            packet=packet,
            plan_revision=plan_revision,
            command=command,
            uv_command_prefix=inspection.uv_command_prefix,
        )
        decision = service.find_reusable(spec)
        if not decision.reusable:
            return None
        reusable_commands.append((command, argv, spec, decision))
    for command, argv, _spec, _decision in reusable_commands:
        validation_results.append(
            CommandExecution(
                name=command.name,
                argv=tuple(argv),
                display=command.display,
                returncode=0,
                stdout="",
                stderr="",
            )
        )
    return InitializeReuseProbe(
        reusable_commands=tuple(reusable_commands),
        validation_results=tuple(validation_results),
    )


def _record_initialize_reuse(
    probe: InitializeReuseProbe,
) -> dict[str, ValidationEvidenceRecord]:
    """Append reuse markers after initialize side effects have been applied safely."""

    service_by_root: dict[Path, ValidationEvidenceService] = {}
    records: dict[str, ValidationEvidenceRecord] = {}
    for command, _argv, spec, decision in probe.reusable_commands:
        service = service_by_root.setdefault(spec.cwd, ValidationEvidenceService(spec.cwd))
        records[command.display] = service.record_reuse(spec, decision)
    return records


def _validation_results_match_reuse(
    actual: tuple[CommandExecution, ...],
    expected: tuple[CommandExecution, ...],
) -> bool:
    """Return whether initialize used the probed reusable validation results."""

    return [
        (result.name, result.display, result.argv, result.returncode, result.stdout, result.stderr)
        for result in actual
    ] == [
        (result.name, result.display, result.argv, result.returncode, result.stdout, result.stderr)
        for result in expected
    ]


def _record_initialize_evidence(
    project_root: Path,
    packet: WorkPacketRecord | None,
    execution: InitializeExecution,
    plan_revision: str | None,
) -> dict[str, ValidationEvidenceRecord]:
    """Record initialize validation results in the shared evidence ledger."""

    service = ValidationEvidenceService(project_root)
    records: dict[str, ValidationEvidenceRecord] = {}
    for result in execution.validation_results:
        spec = build_validation_command_spec(
            work_id=packet.work_id if packet is not None else None,
            plan_revision=plan_revision,
            tier="baseline",
            command_name=result.name,
            display=result.display,
            argv=list(result.argv),
            cwd=project_root,
            allowed_write_paths=list(packet.allowed_write_paths) if packet is not None else [],
            forbidden_write_paths=list(packet.forbidden_write_paths) if packet is not None else [],
            artifact_paths=_artifact_paths_for_command(result.name),
        )
        records[result.display] = service.record_execution(
            spec,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_seconds=result.duration_seconds,
            status="blocked" if result.returncode < 0 else None,
        )
    return records


def _blocked_evidence_reasons(
    records_by_display: dict[str, ValidationEvidenceRecord],
) -> tuple[str, ...]:
    """Return blockers for validation evidence that failed closed."""

    return tuple(
        (
            f"Validation evidence for `{display}` could not be fingerprinted completely; "
            "rerun after all required inputs and artifacts are available."
        )
        for display, record in records_by_display.items()
        if record.status == "blocked" and record.returncode == 0
    )


def _materialize_initialize_argv(
    argv: tuple[str, ...],
    uv_command_prefix: tuple[str, ...] | None,
) -> tuple[str, ...]:
    """Return argv with the same uv prefix shape used during initialize execution."""

    if not argv or argv[0] != "uv" or uv_command_prefix is None:
        return argv
    return (*uv_command_prefix, *argv[1:])


def _evidence_posture(
    project_root: Path,
    packet: WorkPacketRecord | None,
    inspection: InitializeInspection | None = None,
    plan_revision: str | None = None,
) -> EvidencePosture:
    """Return compact evidence posture for the initialize packet."""

    if packet is None or inspection is None:
        return ValidationEvidenceService(project_root).posture_for_packets([])
    specs = [
        _initialize_command_spec(
            project_root=project_root,
            packet=packet,
            plan_revision=plan_revision,
            command=command,
            uv_command_prefix=inspection.uv_command_prefix,
        )
        for command in inspection.validation_commands
    ]
    return ValidationEvidenceService(project_root).posture_for_specs(specs)


def _initialize_command_spec(
    *,
    project_root: Path,
    packet: WorkPacketRecord,
    plan_revision: str | None,
    command: InitializeCommand,
    uv_command_prefix: tuple[str, ...] | None,
) -> ValidationCommandSpec:
    """Build the shared initialize evidence spec from runtime inspection commands."""

    argv = _materialize_initialize_argv(command.argv, uv_command_prefix)
    return build_validation_command_spec(
        work_id=packet.work_id,
        plan_revision=plan_revision,
        tier="baseline",
        command_name=command.name,
        display=command.display,
        argv=list(argv),
        cwd=project_root,
        allowed_write_paths=list(packet.allowed_write_paths),
        forbidden_write_paths=list(packet.forbidden_write_paths),
        artifact_paths=_artifact_paths_for_command(command.name),
    )


def _artifact_paths_for_command(command_name: str) -> list[str]:
    """Return known artifact paths for initialize validation commands."""

    if command_name == "quality_gate":
        return [".pydex/artifacts/pyplexity.json"]
    return []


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
