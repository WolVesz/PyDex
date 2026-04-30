"""Operator command helpers for the packaged PyDex CLI."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydex.codex_policy import CodexPolicyService
from pydex.codex_policy.models import policy_summary
from pydex.config import BridgeMode, LoadedOperatorSettings, OperatorScope, load_operator_settings
from pydex.evidence import EvidencePosture, ValidationEvidenceService
from pydex.models.state import CurrentBlocker, StateSnapshot
from pydex.paths import (
    compatibility_state_root,
    logging_config_path,
    operator_command,
    project_python_executable,
    runtime_state_root,
)
from pydex.state import RuntimeStateService, build_runtime_layout
from pydex.state.ledger import read_progress_ledger
from pydex.state.replay import materialize_current_packets
from pydex.toolchain import ToolchainCommandResult, bootstrap_uv_in_active_environment

REQUIRED_COMPATIBILITY_FILES = (
    "session-ledger.jsonl",
    "decision-log.jsonl",
    "repo-map.jsonl",
    "progress-ledger.jsonl",
    "worktree-ledger.jsonl",
)
REQUIRED_CANONICAL_LEDGERS = (
    "session-ledger",
    "decision-log",
    "repo-map",
    "progress-ledger",
)
REQUIRED_CURRENT_VIEWS = (
    "current-intent",
    "current-plan",
    "current-work",
    "current-blockers",
)


@dataclass(frozen=True)
class DoctorReport:
    """A compact view of operator readiness for the active project."""

    project_root: Path
    python_version: str
    logging_config: Path
    runtime_state_root: Path
    config_path: Path
    config_exists: bool
    setup_required: bool
    compatibility_bridge_available: bool
    codex_policy_status: str
    codex_policy_blocked_reasons: list[str]
    evidence_ready: bool
    missing_evidence: int
    stale_evidence: int
    reusable_evidence: int
    next_ready_work_id: str | None
    plan_revision: str | None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the doctor report."""

        return {
            "project_root": str(self.project_root),
            "python_version": self.python_version,
            "logging_config": str(self.logging_config),
            "runtime_state_root": str(self.runtime_state_root),
            "config_path": str(self.config_path),
            "config_exists": self.config_exists,
            "setup_required": self.setup_required,
            "compatibility_bridge_available": self.compatibility_bridge_available,
            "codex_policy_status": self.codex_policy_status,
            "codex_policy_blocked_reasons": self.codex_policy_blocked_reasons,
            "evidence_ready": self.evidence_ready,
            "missing_evidence": self.missing_evidence,
            "stale_evidence": self.stale_evidence,
            "reusable_evidence": self.reusable_evidence,
            "next_ready_work_id": self.next_ready_work_id,
            "plan_revision": self.plan_revision,
        }

    def as_lines(self) -> list[str]:
        """Render the doctor report as plain-text key-value lines."""

        return [
            f"project_root={self.project_root}",
            f"python={self.python_version}",
            f"logging_config={self.logging_config}",
            f"runtime_state_root={self.runtime_state_root}",
            f"config_path={self.config_path}",
            f"setup_required={self.setup_required}",
            f"compatibility_bridge_available={self.compatibility_bridge_available}",
            f"codex_policy_status={self.codex_policy_status}",
            f"evidence_ready={self.evidence_ready}",
            f"missing_evidence={self.missing_evidence}",
            f"stale_evidence={self.stale_evidence}",
            f"reusable_evidence={self.reusable_evidence}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            *[
                f"codex_policy_blocked={reason}"
                for reason in self.codex_policy_blocked_reasons
            ],
        ]


@dataclass(frozen=True)
class StatusReport:
    """Current operator status for a PyDex project."""

    project_root: Path
    runtime_state_root: Path
    compatibility_root: Path
    config_path: Path
    config_exists: bool
    setup_required: bool
    setup_hint: str | None
    plan_revision: str | None
    next_ready_work_id: str | None
    active_work_ids: list[str]
    ready_work_ids: list[str]
    blocked_work_ids: list[str]
    done_work_ids: list[str]
    blocker_summaries: list[dict[str, object]]
    accepted_defaults: list[str]
    evidence_ready: bool
    missing_evidence: int
    stale_evidence: int
    reusable_evidence: int

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the status report."""

        return {
            "project_root": str(self.project_root),
            "runtime_state_root": str(self.runtime_state_root),
            "compatibility_root": str(self.compatibility_root),
            "config_path": str(self.config_path),
            "config_exists": self.config_exists,
            "setup_required": self.setup_required,
            "setup_hint": self.setup_hint,
            "plan_revision": self.plan_revision,
            "next_ready_work_id": self.next_ready_work_id,
            "active_work_ids": self.active_work_ids,
            "ready_work_ids": self.ready_work_ids,
            "blocked_work_ids": self.blocked_work_ids,
            "done_work_ids": self.done_work_ids,
            "blocker_summaries": self.blocker_summaries,
            "accepted_defaults": self.accepted_defaults,
            "evidence_ready": self.evidence_ready,
            "missing_evidence": self.missing_evidence,
            "stale_evidence": self.stale_evidence,
            "reusable_evidence": self.reusable_evidence,
        }

    def as_lines(self) -> list[str]:
        """Render the status report as plain-text key-value lines."""

        lines = [
            f"project_root={self.project_root}",
            f"runtime_state_root={self.runtime_state_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"active_work_ids={','.join(self.active_work_ids)}",
            f"ready_work_ids={','.join(self.ready_work_ids)}",
            f"blocked_work_ids={','.join(self.blocked_work_ids)}",
            f"done_work_ids={','.join(self.done_work_ids)}",
            f"evidence_ready={self.evidence_ready}",
            f"missing_evidence={self.missing_evidence}",
            f"stale_evidence={self.stale_evidence}",
            f"reusable_evidence={self.reusable_evidence}",
        ]
        if self.setup_required and self.setup_hint is not None:
            lines.append(f"setup_hint={self.setup_hint}")
        lines.extend(
            f"blocker={blocker['work_id']}: {blocker['summary']}"
            for blocker in self.blocker_summaries
        )
        return lines


@dataclass(frozen=True)
class ResumeReport:
    """Next-step summary for the active project."""

    project_root: Path
    setup_required: bool
    setup_hint: str | None
    next_ready_work_id: str | None
    title: str | None
    handoff_target: str | None
    blocker_summaries: list[dict[str, object]]
    suggested_next_step: str

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the resume report."""

        return {
            "project_root": str(self.project_root),
            "setup_required": self.setup_required,
            "setup_hint": self.setup_hint,
            "next_ready_work_id": self.next_ready_work_id,
            "title": self.title,
            "handoff_target": self.handoff_target,
            "blocker_summaries": self.blocker_summaries,
            "suggested_next_step": self.suggested_next_step,
        }

    def as_lines(self) -> list[str]:
        """Render the resume report as plain-text key-value lines."""

        lines = [
            f"project_root={self.project_root}",
            f"next_ready_work_id={self.next_ready_work_id}",
            f"title={self.title}",
            f"handoff_target={self.handoff_target}",
            f"suggested_next_step={self.suggested_next_step}",
        ]
        if self.setup_required and self.setup_hint is not None:
            lines.append(f"setup_hint={self.setup_hint}")
        lines.extend(
            f"blocker={blocker['work_id']}: {blocker['summary']}"
            for blocker in self.blocker_summaries
        )
        return lines


@dataclass(frozen=True)
class SetupReport:
    """Result of a project-scope setup run."""

    status: Literal["ready", "blocked"]
    project_root: Path
    scope: OperatorScope
    compatibility_bridge_mode: BridgeMode
    action: str
    toolchain_status: Literal["ready", "installed", "blocked"]
    uv_command: tuple[str, ...] | None
    toolchain_actions: tuple[ToolchainCommandResult, ...]
    blocked_reasons: tuple[str, ...]
    runtime_state_root: Path
    compatibility_root: Path
    config_path: Path
    config_exists: bool
    plan_revision: str | None
    next_ready_work_id: str | None

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the setup report."""

        return {
            "status": self.status,
            "project_root": str(self.project_root),
            "scope": self.scope,
            "compatibility_bridge_mode": self.compatibility_bridge_mode,
            "action": self.action,
            "toolchain_status": self.toolchain_status,
            "uv_command": list(self.uv_command) if self.uv_command is not None else None,
            "toolchain_actions": [action.as_dict() for action in self.toolchain_actions],
            "blocked_reasons": list(self.blocked_reasons),
            "runtime_state_root": str(self.runtime_state_root),
            "compatibility_root": str(self.compatibility_root),
            "config_path": str(self.config_path),
            "config_exists": self.config_exists,
            "plan_revision": self.plan_revision,
            "next_ready_work_id": self.next_ready_work_id,
        }

    def as_lines(self) -> list[str]:
        """Render the setup report as plain-text key-value lines."""

        lines = [
            f"status={self.status}",
            f"project_root={self.project_root}",
            f"scope={self.scope}",
            f"action={self.action}",
            f"toolchain_status={self.toolchain_status}",
            f"compatibility_bridge_mode={self.compatibility_bridge_mode}",
            f"runtime_state_root={self.runtime_state_root}",
            f"plan_revision={self.plan_revision}",
            f"next_ready_work_id={self.next_ready_work_id}",
        ]
        if self.uv_command is not None:
            lines.append("uv_command=" + " ".join(self.uv_command))
        lines.extend(
            f"toolchain_action={action.name}:{action.returncode}:{action.public_display()}"
            for action in self.toolchain_actions
        )
        lines.extend(f"blocked_reason={reason}" for reason in self.blocked_reasons)
        return lines


@dataclass(frozen=True)
class LaunchReport:
    """Resolved child-process launch plan for PyDex."""

    project_root: Path
    scope: OperatorScope
    argv: list[str]
    env_overrides: dict[str, str]

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the launch report."""

        return {
            "project_root": str(self.project_root),
            "scope": self.scope,
            "argv": self.argv,
            "env_overrides": self.env_overrides,
        }

    def as_lines(self) -> list[str]:
        """Render the launch report as plain-text key-value lines."""

        return [
            f"project_root={self.project_root}",
            f"scope={self.scope}",
            "command=" + " ".join(self.argv),
        ]


@dataclass(frozen=True)
class ConfigReport:
    """Resolved project-local operator settings."""

    project_root: Path
    config_path: Path
    config_exists: bool
    compatibility_bridge_mode: BridgeMode
    launch_default_command: list[str]
    logging_profile: str
    codex_policy: dict[str, object]
    codex_policy_status: str
    codex_policy_blocked_reasons: list[str]

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable view of the config report."""

        return {
            "project_root": str(self.project_root),
            "config_path": str(self.config_path),
            "config_exists": self.config_exists,
            "compatibility_bridge_mode": self.compatibility_bridge_mode,
            "launch_default_command": self.launch_default_command,
            "logging_profile": self.logging_profile,
            "codex_policy": self.codex_policy,
            "codex_policy_status": self.codex_policy_status,
            "codex_policy_blocked_reasons": self.codex_policy_blocked_reasons,
        }

    def as_lines(self) -> list[str]:
        """Render the config report as plain-text key-value lines."""

        return [f"{key}={value}" for key, value in self.as_dict().items()]


def build_doctor_report(start: Path | None = None) -> DoctorReport:
    """Build a repository health report without mutating runtime state."""

    loaded = load_operator_settings(start)
    snapshot = _load_snapshot_if_initialized(loaded.project_root)
    status_report = build_status_report(loaded.project_root, loaded=loaded, snapshot=snapshot)
    codex_policy_report = CodexPolicyService(loaded.project_root).inspect()
    evidence = _evidence_posture(loaded.project_root, snapshot)
    return DoctorReport(
        project_root=loaded.project_root,
        python_version=platform.python_version(),
        logging_config=logging_config_path(loaded.project_root),
        runtime_state_root=runtime_state_root(loaded.project_root),
        config_path=loaded.config_path,
        config_exists=loaded.config_exists,
        setup_required=status_report.setup_required,
        compatibility_bridge_available=_compatibility_bridge_available(loaded.project_root),
        codex_policy_status=codex_policy_report.status,
        codex_policy_blocked_reasons=list(codex_policy_report.blocked_reasons),
        evidence_ready=evidence.evidence_ready,
        missing_evidence=evidence.missing_evidence,
        stale_evidence=evidence.stale_evidence,
        reusable_evidence=evidence.reusable_evidence,
        next_ready_work_id=status_report.next_ready_work_id,
        plan_revision=status_report.plan_revision,
    )


def build_config_report(start: Path | None = None) -> ConfigReport:
    """Build the resolved project-local operator config report."""

    loaded = load_operator_settings(start)
    codex_policy_report = CodexPolicyService(loaded.project_root).inspect()
    return ConfigReport(
        project_root=loaded.project_root,
        config_path=loaded.config_path,
        config_exists=loaded.config_exists,
        compatibility_bridge_mode=loaded.settings.compatibility_bridge_mode,
        launch_default_command=loaded.settings.launch_default_command,
        logging_profile=loaded.settings.logging_profile,
        codex_policy=policy_summary(loaded.settings.codex_policy),
        codex_policy_status=codex_policy_report.status,
        codex_policy_blocked_reasons=list(codex_policy_report.blocked_reasons),
    )


def build_status_report(
    start: Path | None = None,
    *,
    loaded: LoadedOperatorSettings | None = None,
    snapshot: StateSnapshot | None = None,
) -> StatusReport:
    """Build an operator status view for the active project."""

    resolved = loaded or load_operator_settings(start)
    current_snapshot = snapshot or _load_snapshot_if_initialized(resolved.project_root)
    setup_required = current_snapshot is None
    setup_hint = _setup_hint(resolved.project_root) if setup_required else None
    blocker_summaries = (
        [_blocker_as_dict(blocker) for blocker in current_snapshot.blockers.blockers]
        if current_snapshot is not None
        else []
    )
    evidence = _evidence_posture(resolved.project_root, current_snapshot)
    return StatusReport(
        project_root=resolved.project_root,
        runtime_state_root=runtime_state_root(resolved.project_root),
        compatibility_root=compatibility_state_root(resolved.project_root),
        config_path=resolved.config_path,
        config_exists=resolved.config_exists,
        setup_required=setup_required,
        setup_hint=setup_hint,
        plan_revision=(
            current_snapshot.plan.plan_revision if current_snapshot is not None else None
        ),
        next_ready_work_id=(
            current_snapshot.work.next_ready_work_id if current_snapshot is not None else None
        ),
        active_work_ids=(
            current_snapshot.work.active_work_ids if current_snapshot is not None else []
        ),
        ready_work_ids=(
            current_snapshot.work.ready_work_ids if current_snapshot is not None else []
        ),
        blocked_work_ids=(
            current_snapshot.work.blocked_work_ids if current_snapshot is not None else []
        ),
        done_work_ids=(current_snapshot.work.done_work_ids if current_snapshot is not None else []),
        blocker_summaries=blocker_summaries,
        accepted_defaults=(
            current_snapshot.intent.accepted_defaults if current_snapshot is not None else []
        ),
        evidence_ready=evidence.evidence_ready,
        missing_evidence=evidence.missing_evidence,
        stale_evidence=evidence.stale_evidence,
        reusable_evidence=evidence.reusable_evidence,
    )


def build_resume_report(start: Path | None = None) -> ResumeReport:
    """Return the next actionable work packet for the active project."""

    loaded = load_operator_settings(start)
    snapshot = _load_snapshot_if_initialized(loaded.project_root)
    status = build_status_report(loaded.project_root, loaded=loaded, snapshot=snapshot)
    if status.setup_required:
        return ResumeReport(
            project_root=loaded.project_root,
            setup_required=True,
            setup_hint=status.setup_hint,
            next_ready_work_id=None,
            title=None,
            handoff_target=None,
            blocker_summaries=[],
            suggested_next_step=status.setup_hint or "Run `pydex setup` first.",
        )

    assert snapshot is not None
    next_ready = snapshot.work.next_ready_work_id
    next_packet = next(
        (packet for packet in snapshot.plan.packets if packet.work_id == next_ready),
        None,
    )
    blocker_summaries = [_blocker_as_dict(blocker) for blocker in snapshot.blockers.blockers]
    if next_packet is not None:
        next_step = f"Next ready packet is {next_packet.work_id} via {next_packet.handoff_target}."
    elif blocker_summaries:
        next_step = "No ready packet is available because the current plan is blocked."
    else:
        next_step = "No ready packet is currently available."

    return ResumeReport(
        project_root=loaded.project_root,
        setup_required=False,
        setup_hint=None,
        next_ready_work_id=next_ready,
        title=next_packet.title if next_packet is not None else None,
        handoff_target=next_packet.handoff_target if next_packet is not None else None,
        blocker_summaries=blocker_summaries,
        suggested_next_step=next_step,
    )


def run_setup(
    *,
    scope: OperatorScope,
    compatibility_bridge_mode: BridgeMode,
    start: Path | None = None,
) -> SetupReport:
    """Initialize or refresh canonical runtime state for the active project."""

    if scope != "project":
        message = "PyDex currently supports only project scope for `pydex setup`."
        raise ValueError(message)
    loaded = load_operator_settings(start, allow_uninitialized=True)
    service = RuntimeStateService(loaded.project_root, allow_uninitialized=True)
    toolchain = bootstrap_uv_in_active_environment(
        cwd=loaded.project_root,
        untrusted_root=loaded.project_root,
    )
    if toolchain.status == "blocked":
        return SetupReport(
            status="blocked",
            project_root=loaded.project_root,
            scope=scope,
            compatibility_bridge_mode=compatibility_bridge_mode,
            action="blocked_toolchain_bootstrap",
            toolchain_status=toolchain.status,
            uv_command=toolchain.uv_command,
            toolchain_actions=toolchain.actions,
            blocked_reasons=toolchain.blocked_reasons,
            runtime_state_root=service.layout.runtime_root,
            compatibility_root=service.layout.compatibility_root,
            config_path=loaded.config_path,
            config_exists=loaded.config_exists,
            plan_revision=None,
            next_ready_work_id=None,
        )
    if compatibility_bridge_mode == "import":
        snapshot = service.bootstrap_from_codex_memory()
        action = "bootstrapped_from_codex_memory"
    else:
        snapshot = service.write_current_views()
        action = "refreshed_current_views"

    if compatibility_bridge_mode == "export":
        service.export_codex_memory_bridge()
        action = "refreshed_current_views_and_exported_codex_memory_bridge"

    return SetupReport(
        status="ready",
        project_root=loaded.project_root,
        scope=scope,
        compatibility_bridge_mode=compatibility_bridge_mode,
        action=action,
        toolchain_status=toolchain.status,
        uv_command=toolchain.uv_command,
        toolchain_actions=toolchain.actions,
        blocked_reasons=toolchain.blocked_reasons,
        runtime_state_root=service.layout.runtime_root,
        compatibility_root=service.layout.compatibility_root,
        config_path=loaded.config_path,
        config_exists=loaded.config_exists,
        plan_revision=snapshot.plan.plan_revision,
        next_ready_work_id=snapshot.work.next_ready_work_id,
    )


def resolve_scope(
    requested_scope: OperatorScope | None,
    loaded: LoadedOperatorSettings,
) -> OperatorScope:
    """Resolve the active operator scope from CLI input plus project settings."""

    _ = loaded
    return requested_scope or "project"


def build_launch_report(
    *,
    forwarded_args: list[str],
    scope: OperatorScope,
    start: Path | None = None,
) -> LaunchReport:
    """Resolve the child-process invocation for `pydex launch`."""

    if scope != "project":
        message = "PyDex currently supports only project scope for `pydex launch`."
        raise ValueError(message)
    loaded = load_operator_settings(start)
    launch_args = list(forwarded_args or loaded.settings.launch_default_command)
    if not launch_args:
        launch_args = ["status"]
    if launch_args[0] == "launch":
        message = "Refusing recursive launch. Pass a concrete command such as `status` or `doctor`."
        raise ValueError(message)

    env_overrides = {"PYDEX_LOGGING_PROFILE": loaded.settings.logging_profile}
    return LaunchReport(
        project_root=loaded.project_root,
        scope=scope,
        argv=_project_pydex_command(loaded.project_root, launch_args),
        env_overrides=env_overrides,
    )


def execute_launch(report: LaunchReport) -> int:
    """Execute the resolved child process and return its exit code."""

    environment = dict(os.environ)
    environment.update(report.env_overrides)
    completed = subprocess.run(
        report.argv,
        cwd=report.project_root,
        env=environment,
        check=False,
        shell=False,
    )
    return completed.returncode


def render_json(payload: Mapping[str, object]) -> str:
    """Serialize a command report for JSON-oriented CLI output."""

    return json.dumps(payload, indent=2, sort_keys=True)


def _load_snapshot_if_initialized(start: Path) -> StateSnapshot | None:
    layout = build_runtime_layout(start)
    ledgers_ready = all(layout.ledger_path(name).exists() for name in REQUIRED_CANONICAL_LEDGERS)
    if not ledgers_ready:
        return None
    return RuntimeStateService(start).derive_current_views_read_only()


def _compatibility_bridge_available(start: Path) -> bool:
    compatibility_root = compatibility_state_root(start)
    return all(
        (compatibility_root / filename).exists() for filename in REQUIRED_COMPATIBILITY_FILES
    )


def _setup_hint(start: Path) -> str:
    if _compatibility_bridge_available(start):
        return (
            "Run `pydex setup --compatibility-bridge import` to seed canonical state "
            "from `.codex-memory`."
        )
    return "Run `pydex setup` to initialize the canonical `.pydex` runtime state."


def _blocker_as_dict(blocker: CurrentBlocker) -> dict[str, object]:
    return {
        "work_id": blocker.work_id,
        "summary": blocker.summary,
        "source_timestamp": blocker.source_timestamp.isoformat(),
    }


def _evidence_posture(
    project_root: Path,
    snapshot: StateSnapshot | None = None,
) -> EvidencePosture:
    """Return compact evidence posture without requiring initialized ledgers."""

    if snapshot is None:
        return ValidationEvidenceService(project_root).posture_for_packets([])
    layout = build_runtime_layout(project_root)
    progress = read_progress_ledger(layout.ledger_path("progress-ledger"))
    packets = materialize_current_packets(snapshot, progress)
    target_work_ids = [*snapshot.work.active_work_ids, *snapshot.work.blocked_work_ids]
    if snapshot.work.next_ready_work_id is not None:
        target_work_ids.append(snapshot.work.next_ready_work_id)
    target_set = set(target_work_ids)
    expected_packets = [packet for packet in packets if packet.work_id in target_set]
    return ValidationEvidenceService(project_root).posture_for_packets(expected_packets)


def _project_python_executable(project_root: Path) -> Path:
    """Prefer the repo-local `.venv` interpreter before falling back to the current process."""

    return project_python_executable(project_root)


def _project_pydex_command(project_root: Path, launch_args: list[str]) -> list[str]:
    """Prefer the packaged project-local operator before falling back to `python -m pydex`."""

    operator_command = _project_operator_command(project_root)
    if operator_command is not None:
        return [*operator_command, *launch_args]
    return [str(_project_python_executable(project_root)), "-m", "pydex", *launch_args]


def _project_operator_command(project_root: Path) -> list[str] | None:
    """Return the packaged project-local operator command when it exists."""

    return operator_command(project_root)
