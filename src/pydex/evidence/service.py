"""Validation evidence ledger, fingerprinting, and reuse decisions."""

from __future__ import annotations

import glob
import hashlib
import json
import os
import platform
import shlex
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from pydex.models.state import ValidationEvidenceRecord, ValidationTier, WorkPacketRecord
from pydex.state.layout import build_runtime_layout, ensure_runtime_layout
from pydex.state.ledger import read_validation_ledger, write_model_ledger
from pydex.toolchain import resolve_uv_command_prefix

_TIER_ORDER: dict[ValidationTier, int] = {
    "targeted": 1,
    "packet": 2,
    "baseline": 3,
    "full": 4,
    "release": 5,
}
_STANDARD_INPUT_PATTERNS = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "config/*.yaml",
    "config/*.yml",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
)
_FINGERPRINT_IGNORES = (
    ".pydex/**",
    ".codex/**",
    ".codex-memory/**",
    ".git/**",
    ".venv/**",
    ".cache/**",
    ".pytest_cache/**",
    ".mypy_cache/**",
    ".ruff_cache/**",
    ".pyrightcache/**",
    ".tox/**",
    ".nox/**",
    ".tmp/**",
    "tmp/**",
    "node_modules/**",
    "__pycache__/**",
    "**/__pycache__/**",
    "htmlcov/**",
    "dist/**",
    "build/**",
    "docs/plans/**",
    "docs/proofs/**",
)
_COMMAND_INPUT_PATTERNS: dict[str, tuple[str, ...]] = {
    "tests": (
        "src/**",
        "tests/**",
        "conftest.py",
        "pytest.ini",
        "tox.ini",
        "noxfile.py",
    ),
    "typecheck": (
        "src/**",
        "tests/**",
        "typings/**",
        "pyrightconfig.json",
    ),
    "lint": (
        "src/**",
        "tests/**",
        "scripts/**",
    ),
    "dependency_audit": (
        "pyproject.toml",
        "uv.lock",
        "requirements*.txt",
    ),
    "quality_gate": (
        "src/**",
        "tests/**",
        "docs/**",
        "README.md",
        "pyproject.toml",
        "config/*.yaml",
        "config/*.yml",
    ),
}


def _empty_list() -> list[str]:
    """Return an empty string list with a concrete type."""

    return []


def _empty_evidence_records() -> list[ValidationEvidenceRecord]:
    """Return an empty validation evidence list with a concrete type."""

    return []


@dataclass(frozen=True)
class ValidationCommandSpec:
    """Inputs that define one validation command evidence decision."""

    work_id: str | None
    plan_revision: str | None
    tier: ValidationTier
    command_name: str
    display: str
    argv: list[str]
    cwd: Path
    allowed_write_paths: list[str]
    forbidden_write_paths: list[str]
    artifact_paths: list[str]


def build_validation_command_spec(
    *,
    work_id: str | None,
    plan_revision: str | None,
    tier: ValidationTier,
    command_name: str,
    display: str,
    argv: Sequence[str],
    cwd: Path,
    allowed_write_paths: Sequence[str] | None = None,
    forbidden_write_paths: Sequence[str] | None = None,
    artifact_paths: Sequence[str] | None = None,
) -> ValidationCommandSpec:
    """Normalize workflow command metadata into an evidence command spec."""

    return ValidationCommandSpec(
        work_id=work_id,
        plan_revision=plan_revision,
        tier=tier,
        command_name=command_name,
        display=display,
        argv=list(argv),
        cwd=cwd,
        allowed_write_paths=list(allowed_write_paths or []),
        forbidden_write_paths=list(forbidden_write_paths or []),
        artifact_paths=list(artifact_paths or []),
    )


@dataclass(frozen=True)
class FingerprintResult:
    """Computed fingerprint plus fail-closed completeness metadata."""

    fingerprint: str
    complete: bool
    reasons: list[str]


@dataclass(frozen=True)
class ReuseDecision:
    """Decision about whether prior validation evidence can be reused."""

    reusable: bool
    fingerprint: str
    complete: bool
    reasons: list[str]
    record: ValidationEvidenceRecord | None = None


class EvidencePosture(BaseModel):
    """Compact evidence posture exposed through CLI, reports, and MCP."""

    model_config = ConfigDict(extra="forbid")

    evidence_ready: bool
    missing_evidence: int
    stale_evidence: int
    reusable_evidence: int
    total_evidence: int = 0

    def compact_dict(self) -> dict[str, object]:
        """Return the public compact evidence status shape."""

        return {
            "evidence_ready": self.evidence_ready,
            "missing_evidence": self.missing_evidence,
            "stale_evidence": self.stale_evidence,
            "reusable_evidence": self.reusable_evidence,
        }

    def compact_lines(self) -> list[str]:
        """Render compact evidence status as key-value lines."""

        return [
            f"evidence_ready={self.evidence_ready}",
            f"missing_evidence={self.missing_evidence}",
            f"stale_evidence={self.stale_evidence}",
            f"reusable_evidence={self.reusable_evidence}",
        ]


class EvidenceStatusReport(BaseModel):
    """CLI report for validation evidence status."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    posture: EvidencePosture
    records: list[ValidationEvidenceRecord] = Field(default_factory=_empty_evidence_records)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible report."""

        return {
            "project_root": self.project_root,
            **self.posture.compact_dict(),
            "total_evidence": self.posture.total_evidence,
            "records": [record.model_dump(mode="json") for record in self.records],
        }

    def as_lines(self) -> list[str]:
        """Render the report as compact plain text."""

        lines = [f"project_root={self.project_root}", *self.posture.compact_lines()]
        lines.append(f"total_evidence={self.posture.total_evidence}")
        return lines


class EvidenceExplainReport(BaseModel):
    """CLI report explaining one evidence id or command selector."""

    model_config = ConfigDict(extra="forbid")

    project_root: str
    selector: str
    matched: bool
    records: list[ValidationEvidenceRecord] = Field(default_factory=_empty_evidence_records)
    notes: list[str] = Field(default_factory=_empty_list)

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible report."""

        return {
            "project_root": self.project_root,
            "selector": self.selector,
            "matched": self.matched,
            "records": [record.model_dump(mode="json") for record in self.records],
            "notes": self.notes,
        }

    def as_lines(self) -> list[str]:
        """Render the explanation as plain text."""

        lines = [
            f"project_root={self.project_root}",
            f"selector={self.selector}",
            f"matched={self.matched}",
        ]
        lines.extend(
            (
                "evidence="
                f"{record.evidence_id}:{record.status}:{record.command_name}:"
                f"{record.display}"
            )
            for record in self.records
        )
        lines.extend(f"note={note}" for note in self.notes)
        return lines


class ValidationEvidenceService:
    """Read and write project-local validation evidence records."""

    def __init__(self, start: Path | None = None):
        self.layout = build_runtime_layout(start)
        self.project_root = self.layout.project_root

    def inspect_status(
        self,
        packets: Sequence[WorkPacketRecord] | None = None,
    ) -> EvidenceStatusReport:
        """Return compact evidence posture, optionally against expected packets."""

        return EvidenceStatusReport(
            project_root=str(self.project_root),
            posture=self.posture_for_packets(packets),
            records=self._read_records(),
        )

    def explain(self, selector: str) -> EvidenceExplainReport:
        """Explain matching evidence records for an evidence id or command fragment."""

        normalized = selector.casefold().strip()
        records = [
            record
            for record in self._read_records()
            if record.evidence_id.casefold() == normalized
            or normalized in record.command_name.casefold()
            or normalized in record.display.casefold()
        ]
        records.sort(key=lambda record: record.timestamp, reverse=True)
        return EvidenceExplainReport(
            project_root=str(self.project_root),
            selector=selector,
            matched=bool(records),
            records=records[:10],
            notes=[] if records else ["No validation evidence matched the selector."],
        )

    def posture_for_packets(
        self,
        packets: Sequence[WorkPacketRecord] | None = None,
    ) -> EvidencePosture:
        """Return compact evidence posture from the ledger and optional packet expectations."""

        records = self._read_records()
        if packets is None:
            return self._global_posture_for_records(records)

        specs: list[ValidationCommandSpec] = []
        for packet in packets:
            for index, display in enumerate(packet.validation_commands, start=1):
                command_name = _fallback_command_name(display, index)
                specs.append(
                    build_validation_command_spec(
                        work_id=packet.work_id,
                        plan_revision=packet.plan_revision,
                        tier=_tier_for_packet(packet),
                        command_name=command_name,
                        display=display,
                        argv=_display_argv(display, self.project_root),
                        cwd=self.project_root,
                        allowed_write_paths=list(packet.allowed_write_paths),
                        forbidden_write_paths=list(packet.forbidden_write_paths),
                        artifact_paths=_artifact_paths_for_command(command_name),
                    )
                )
        return self._posture_for_specs(specs, records)

    def posture_for_specs(
        self,
        specs: Sequence[ValidationCommandSpec],
    ) -> EvidencePosture:
        """Return compact evidence posture for explicit validation command specs."""

        return self._posture_for_specs(specs, self._read_records())

    def _global_posture_for_records(
        self,
        records: Sequence[ValidationEvidenceRecord],
    ) -> EvidencePosture:
        """Return fail-closed current-checkout posture for latest ledger commands."""

        latest_records = _latest_records_by_command(records)
        specs = [
            _spec_from_record(record, fallback_root=self.project_root)
            for record in latest_records
        ]
        return self._posture_for_specs(specs, records)

    def _posture_for_specs(
        self,
        specs: Sequence[ValidationCommandSpec],
        records: Sequence[ValidationEvidenceRecord],
    ) -> EvidencePosture:
        missing = 0
        stale = 0
        reusable = 0
        if not specs:
            return EvidencePosture(
                evidence_ready=False,
                missing_evidence=0,
                stale_evidence=0,
                reusable_evidence=0,
                total_evidence=len(records),
            )
        for spec in specs:
            decision = self._find_reusable_from_records(spec, records)
            if decision.reusable:
                reusable += 1
                continue
            prior = self._latest_for_command(records, spec)
            if prior is None:
                missing += 1
            else:
                stale += 1
        return EvidencePosture(
            evidence_ready=missing == 0 and stale == 0,
            missing_evidence=missing,
            stale_evidence=stale,
            reusable_evidence=reusable,
            total_evidence=len(records),
        )

    def find_reusable(self, spec: ValidationCommandSpec) -> ReuseDecision:
        """Return whether a prior successful evidence record can satisfy ``spec``."""

        return self._find_reusable_from_records(spec, self._read_records())

    def _find_reusable_from_records(
        self,
        spec: ValidationCommandSpec,
        records: Sequence[ValidationEvidenceRecord],
    ) -> ReuseDecision:
        """Return whether already-loaded evidence records can satisfy ``spec``."""

        fingerprint = self.build_fingerprint(spec)
        if not fingerprint.complete:
            return ReuseDecision(
                reusable=False,
                fingerprint=fingerprint.fingerprint,
                complete=False,
                reasons=[
                    "Fingerprint is incomplete, so validation evidence cannot be reused.",
                    *fingerprint.reasons,
                ],
            )

        matching_records = [
            record
            for record in records
            if record.fingerprint == fingerprint.fingerprint
            and _tier_covers(record.tier, spec.tier)
            and _same_command(record, spec)
        ]
        if not matching_records:
            return ReuseDecision(
                reusable=False,
                fingerprint=fingerprint.fingerprint,
                complete=True,
                reasons=["No successful evidence with the same fingerprint and tier exists."],
            )
        matching_records.sort(key=lambda record: record.timestamp, reverse=True)
        latest_record = matching_records[0]
        if not _record_is_successful(latest_record):
            return ReuseDecision(
                reusable=False,
                fingerprint=fingerprint.fingerprint,
                complete=True,
                reasons=[
                    "Latest matching validation evidence is "
                    f"{latest_record.status}, so it cannot be reused."
                ],
                record=latest_record,
            )
        return ReuseDecision(
            reusable=True,
            fingerprint=fingerprint.fingerprint,
            complete=True,
            reasons=["Prior successful validation evidence matches the current fingerprint."],
            record=latest_record,
        )

    def record_reuse_if_available(
        self,
        spec: ValidationCommandSpec,
    ) -> ValidationEvidenceRecord | None:
        """Append and return a reuse marker when prior evidence satisfies ``spec``."""

        decision = self.find_reusable(spec)
        if not decision.reusable:
            return None
        return self.record_reuse(spec, decision)

    def build_fingerprint(self, spec: ValidationCommandSpec) -> FingerprintResult:
        """Build a content-sensitive fingerprint for one validation command."""

        payload: dict[str, object] = {
            "schema": 1,
            "command": {
                "argv": list(spec.argv),
                "display": spec.display,
                "cwd": _safe_relative_or_absolute(spec.cwd, self.project_root),
            },
            "runtime": {
                "python_version": platform.python_version(),
                "python_implementation": platform.python_implementation(),
                "executable_name": Path(sys.executable).name,
            },
            "packet": {
                "allowed_write_paths": list(spec.allowed_write_paths),
                "forbidden_write_paths": list(spec.forbidden_write_paths),
            },
            "files": [],
        }
        reasons: list[str] = []
        files: list[dict[str, object]] = []
        for path in self._fingerprint_paths(spec, reasons):
            try:
                files.append(
                    {
                        "path": path.relative_to(self.project_root).as_posix(),
                        "sha256": _digest_bytes(path.read_bytes()),
                        "size_bytes": path.stat().st_size,
                    }
                )
            except OSError as exc:
                reasons.append(f"Could not fingerprint {path}: {exc}")
        files.sort(key=lambda entry: str(entry["path"]))
        payload["files"] = files
        complete = not reasons
        prefix = "sha256" if complete else "incomplete"
        return FingerprintResult(
            fingerprint=f"{prefix}:{_digest_json(payload)}",
            complete=complete,
            reasons=reasons,
        )

    def record_execution(
        self,
        spec: ValidationCommandSpec,
        *,
        returncode: int,
        stdout: str,
        stderr: str,
        duration_seconds: float,
        artifact_paths: Sequence[str] | None = None,
        status: str | None = None,
    ) -> ValidationEvidenceRecord:
        """Append an executed validation command to the evidence ledger."""

        fingerprint = self.build_fingerprint(spec)
        resolved_status = status or ("passed" if returncode == 0 else "failed")
        if returncode == 0 and resolved_status == "passed" and not fingerprint.complete:
            resolved_status = "blocked"
        record = ValidationEvidenceRecord(
            timestamp=_utc_now(),
            record_type="validation_evidence",
            evidence_id=_evidence_id(spec),
            work_id=spec.work_id,
            plan_revision=spec.plan_revision,
            tier=spec.tier,
            command_name=spec.command_name,
            display=spec.display,
            argv=list(spec.argv),
            cwd=str(spec.cwd),
            returncode=returncode,
            status=resolved_status,  # type: ignore[arg-type]
            duration_seconds=round(duration_seconds, 6),
            fingerprint=fingerprint.fingerprint,
            stdout_digest=_digest_text(stdout),
            stderr_digest=_digest_text(stderr),
            allowed_write_paths=list(spec.allowed_write_paths),
            forbidden_write_paths=list(spec.forbidden_write_paths),
            artifact_paths=list(artifact_paths or spec.artifact_paths),
            reused_from_evidence_id=None,
        )
        self._append(record)
        return record

    def record_reuse(
        self,
        spec: ValidationCommandSpec,
        decision: ReuseDecision,
    ) -> ValidationEvidenceRecord:
        """Append a reuse marker for a successful prior evidence record."""

        if not decision.reusable or decision.record is None:
            raise ValueError("A reuse record requires a reusable prior evidence decision.")
        record = ValidationEvidenceRecord(
            timestamp=_utc_now(),
            record_type="validation_evidence",
            evidence_id=_evidence_id(spec),
            work_id=spec.work_id,
            plan_revision=spec.plan_revision,
            tier=spec.tier,
            command_name=spec.command_name,
            display=spec.display,
            argv=list(spec.argv),
            cwd=str(spec.cwd),
            returncode=0,
            status="reused",
            duration_seconds=0.0,
            fingerprint=decision.fingerprint,
            stdout_digest=decision.record.stdout_digest,
            stderr_digest=decision.record.stderr_digest,
            allowed_write_paths=list(
                decision.record.allowed_write_paths or spec.allowed_write_paths
            ),
            forbidden_write_paths=list(
                decision.record.forbidden_write_paths or spec.forbidden_write_paths
            ),
            artifact_paths=list(decision.record.artifact_paths),
            reused_from_evidence_id=(
                decision.record.reused_from_evidence_id or decision.record.evidence_id
            ),
        )
        self._append(record)
        return record

    def _fingerprint_paths(
        self,
        spec: ValidationCommandSpec,
        reasons: list[str],
    ) -> list[Path]:
        paths: dict[str, Path] = {}
        for pattern in (
            *_STANDARD_INPUT_PATTERNS,
            *_command_input_patterns(spec),
            *spec.allowed_write_paths,
            *spec.forbidden_write_paths,
        ):
            _add_fingerprint_pattern(
                self.project_root,
                pattern,
                reasons,
                paths,
                apply_ignores=True,
                required=False,
            )
        for pattern in spec.artifact_paths:
            _add_fingerprint_pattern(
                self.project_root,
                pattern,
                reasons,
                paths,
                apply_ignores=False,
                required=True,
            )
        return [paths[key] for key in sorted(paths)]

    def _latest_for_command(
        self,
        records: Sequence[ValidationEvidenceRecord],
        spec: ValidationCommandSpec,
    ) -> ValidationEvidenceRecord | None:
        matches = [record for record in records if _same_command(record, spec)]
        if not matches:
            return None
        matches.sort(key=lambda record: record.timestamp, reverse=True)
        return matches[0]

    def _read_records(self) -> list[ValidationEvidenceRecord]:
        path = self.layout.ledger_path("validation-ledger")
        if not path.is_file():
            return []
        return read_validation_ledger(path)

    def _append(self, record: ValidationEvidenceRecord) -> None:
        ensure_runtime_layout(self.layout)
        path = self.layout.ledger_path("validation-ledger")
        records = read_validation_ledger(path)
        records.append(record)
        write_model_ledger(path, records)


def _record_is_successful(record: ValidationEvidenceRecord) -> bool:
    return record.returncode == 0 and record.status in {"passed", "reused"}


def _tier_covers(record_tier: ValidationTier, requested_tier: ValidationTier) -> bool:
    return _TIER_ORDER[record_tier] >= _TIER_ORDER[requested_tier]


def _same_command(record: ValidationEvidenceRecord, spec: ValidationCommandSpec) -> bool:
    return (
        record.command_name == spec.command_name
        and record.display == spec.display
        and list(record.argv) == list(spec.argv)
    )


def _latest_records_by_command(
    records: Sequence[ValidationEvidenceRecord],
) -> list[ValidationEvidenceRecord]:
    """Return the latest evidence record for each command identity."""

    latest: dict[tuple[object, ...], ValidationEvidenceRecord] = {}
    for record in sorted(records, key=lambda entry: entry.timestamp):
        latest[_record_command_key(record)] = record
    return list(latest.values())


def _record_command_key(record: ValidationEvidenceRecord) -> tuple[object, ...]:
    """Return the stable command identity for global posture aggregation."""

    return (
        record.work_id,
        record.plan_revision,
        record.tier,
        record.command_name,
        record.display,
        tuple(record.argv),
    )


def _spec_from_record(
    record: ValidationEvidenceRecord,
    *,
    fallback_root: Path,
) -> ValidationCommandSpec:
    """Rebuild a validation spec from persisted evidence metadata."""

    cwd = Path(record.cwd)
    if not cwd.is_absolute():
        cwd = fallback_root / cwd
    return build_validation_command_spec(
        work_id=record.work_id,
        plan_revision=record.plan_revision,
        tier=record.tier,
        command_name=record.command_name,
        display=record.display,
        argv=record.argv,
        cwd=cwd,
        allowed_write_paths=record.allowed_write_paths,
        forbidden_write_paths=record.forbidden_write_paths,
        artifact_paths=record.artifact_paths,
    )


def _tier_for_packet(packet: WorkPacketRecord) -> ValidationTier:
    if packet.handoff_target in {"pydex review", "$recursive-review-qa"}:
        return "release" if _looks_like_release_packet(packet) else "full"
    if packet.handoff_target in {"pydex initialize", "$initialize"}:
        return "baseline"
    return "packet"


def _looks_like_release_packet(packet: WorkPacketRecord) -> bool:
    text = " ".join([packet.work_id, packet.title, packet.objective]).casefold()
    return "release" in text or "signoff" in text or "sign-off" in text


def _fallback_command_name(display: str, index: int) -> str:
    lowered = display.casefold()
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


def _artifact_paths_for_command(command_name: str) -> list[str]:
    """Return known validation artifact paths for shared packet posture specs."""

    if command_name == "quality_gate":
        return [".pydex/artifacts/pyplexity.json"]
    return []


def _command_input_patterns(spec: ValidationCommandSpec) -> tuple[str, ...]:
    """Return file patterns the validation command can observe beyond packet scope."""

    if spec.command_name in _COMMAND_INPUT_PATTERNS:
        return _COMMAND_INPUT_PATTERNS[spec.command_name]
    display = spec.display.casefold()
    argv = " ".join(spec.argv).casefold()
    combined = f"{display} {argv}"
    if "pytest" in combined:
        return _COMMAND_INPUT_PATTERNS["tests"]
    if "pyright" in combined:
        return _COMMAND_INPUT_PATTERNS["typecheck"]
    if "ruff" in combined and "check" in combined:
        return _COMMAND_INPUT_PATTERNS["lint"]
    if "pip-audit" in combined:
        return _COMMAND_INPUT_PATTERNS["dependency_audit"]
    if "pyplexity" in combined:
        return _COMMAND_INPUT_PATTERNS["quality_gate"]
    return ()


def _display_argv(display: str, project_root: Path) -> list[str]:
    try:
        argv = [
            _strip_wrapping_quotes(part)
            for part in shlex.split(display, posix=os.name != "nt")
        ]
    except ValueError:
        argv = [part for part in display.split() if part]
    if not argv or argv[0] != "uv":
        return argv
    try:
        uv_command_prefix = resolve_uv_command_prefix(untrusted_root=project_root)
    except (AttributeError, OSError):
        return argv
    if uv_command_prefix is None:
        return argv
    return [*uv_command_prefix, *argv[1:]]


def _strip_wrapping_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _add_fingerprint_pattern(
    project_root: Path,
    pattern: str,
    reasons: list[str],
    paths: dict[str, Path],
    *,
    apply_ignores: bool,
    required: bool,
) -> None:
    """Expand one fingerprint pattern and merge resulting project-local files."""

    expanded_paths = _expand_pattern(project_root, pattern, reasons)
    if required and not expanded_paths:
        reasons.append(f"Required artifact path is missing: {pattern}")
    for path in expanded_paths:
        try:
            relative = path.relative_to(project_root).as_posix()
        except ValueError:
            reasons.append(f"Fingerprint path escapes the project root: {path}")
            continue
        if apply_ignores and _ignored(relative):
            continue
        paths[relative] = path


def _safe_relative_or_absolute(path: Path, project_root: Path) -> str:
    resolved = path.resolve(strict=False)
    root = project_root.resolve(strict=False)
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def _expand_pattern(project_root: Path, pattern: str, reasons: list[str]) -> list[Path]:
    normalized = pattern.strip().replace("\\", "/")
    if not normalized:
        return []
    candidate = Path(normalized)
    if candidate.is_absolute():
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(project_root.resolve(strict=False))
        except ValueError:
            reasons.append(f"Fingerprint pattern escapes the project root: {pattern}")
            return []
        return _paths_from_candidate(resolved, reasons)

    if not _has_glob(normalized):
        return _paths_from_candidate((project_root / normalized).resolve(strict=False), reasons)

    paths: list[Path] = []
    try:
        matches = glob.glob(normalized, root_dir=project_root, recursive=True)
    except OSError as exc:
        reasons.append(f"Could not expand fingerprint pattern {pattern}: {exc}")
        return []
    for match in matches:
        path = (project_root / Path(match)).resolve(strict=False)
        try:
            path.relative_to(project_root.resolve(strict=False))
        except ValueError:
            reasons.append(f"Fingerprint pattern escaped the project root: {pattern}")
            continue
        if path.is_dir():
            continue
        paths.extend(_paths_from_candidate(path, reasons))
    return paths


def _paths_from_candidate(path: Path, reasons: list[str]) -> list[Path]:
    if not path.exists():
        return []
    if path.is_file():
        return [path]
    if not path.is_dir():
        return []
    paths: list[Path] = []
    try:
        iterator = path.rglob("*")
        for child in iterator:
            if child.is_file():
                paths.append(child)
    except OSError as exc:
        reasons.append(f"Could not traverse fingerprint directory {path}: {exc}")
    return paths


def _has_glob(pattern: str) -> bool:
    return any(marker in pattern for marker in ("*", "?", "["))


def _ignored(relative_path: str) -> bool:
    return any(fnmatchcase(relative_path, pattern) for pattern in _FINGERPRINT_IGNORES)


def _digest_text(value: str) -> str:
    return _digest_bytes(value.encode("utf-8", errors="replace"))


def _digest_json(payload: object) -> str:
    return _digest_text(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def _digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _evidence_id(spec: ValidationCommandSpec) -> str:
    safe_work = _slug(spec.work_id or "global")
    safe_command = _slug(spec.command_name)
    timestamp = _utc_now().strftime("%Y%m%dT%H%M%SZ").lower()
    return f"ev-{safe_work}-{safe_command}-{timestamp}-{uuid4().hex[:8]}"


def _slug(value: str) -> str:
    slug = "".join(character if character.isalnum() else "-" for character in value.lower())
    return slug.strip("-") or "evidence"


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)
