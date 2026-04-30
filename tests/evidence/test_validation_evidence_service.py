"""Regression tests for validation evidence fingerprinting and reuse decisions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.evidence import (
    ValidationCommandSpec,
    ValidationEvidenceService,
    build_validation_command_spec,
)
from pydex.evidence import service as evidence_service_module
from pydex.models.state import WorkPacketRecord
from pydex.state.ledger import read_validation_ledger
from pydex.state.service import RuntimeStateService
from pydex.toolchain import resolve_uv_command_prefix


def _write_project(root: Path) -> None:
    """Create a minimal project with fingerprintable source and config inputs."""

    (root / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (root / "src" / "sample").mkdir(parents=True, exist_ok=True)
    (root / "src" / "sample" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")


def _spec(root: Path, *, allowed_write_paths: list[str] | None = None) -> ValidationCommandSpec:
    """Return a packet-level validation command spec for tests."""

    uv_prefix = resolve_uv_command_prefix(untrusted_root=root) or ("uv",)
    return build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="tests",
        display="uv run pytest tests -q",
        argv=[*uv_prefix, "run", "pytest", "tests", "-q"],
        cwd=root,
        allowed_write_paths=allowed_write_paths or ["src/**", "tests/**"],
        forbidden_write_paths=[".pydex/**"],
        artifact_paths=[],
    )


def test_successful_matching_evidence_is_reusable(tmp_path: Path) -> None:
    """A successful record with the same fingerprint should satisfy a later run."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)

    record = service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )
    decision = service.find_reusable(spec)

    assert decision.reusable is True
    assert decision.record is not None
    assert decision.record.evidence_id == record.evidence_id
    assert decision.fingerprint == record.fingerprint


def test_record_reuse_if_available_encapsulates_decision_and_marker(
    tmp_path: Path,
) -> None:
    """Workflow callers should not need to duplicate reuse decision plumbing."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)

    assert service.record_reuse_if_available(spec) is None
    original = service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )
    reused = service.record_reuse_if_available(spec)

    assert reused is not None
    assert reused.status == "reused"
    assert reused.reused_from_evidence_id == original.evidence_id


def test_latest_failed_matching_evidence_blocks_reuse(tmp_path: Path) -> None:
    """A later failed run with the same fingerprint should fail closed."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )
    failed = service.record_execution(
        spec,
        returncode=1,
        stdout="",
        stderr="failed",
        duration_seconds=0.5,
    )

    decision = service.find_reusable(spec)

    assert decision.reusable is False
    assert decision.record is not None
    assert decision.record.evidence_id == failed.evidence_id
    assert decision.reasons == [
        "Latest matching validation evidence is failed, so it cannot be reused."
    ]


def test_broad_test_command_fingerprints_source_outside_write_scope(tmp_path: Path) -> None:
    """A test command must stale when source changes outside a narrow packet scope."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path, allowed_write_paths=["docs/**"])
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )

    (tmp_path / "src" / "sample" / "__init__.py").write_text(
        "VALUE = 2\n",
        encoding="utf-8",
    )

    decision = service.find_reusable(spec)

    assert decision.reusable is False
    assert decision.complete is True


def test_python_version_pin_invalidates_reuse(tmp_path: Path) -> None:
    """Changing `.python-version` should stale validation evidence."""

    _write_project(tmp_path)
    (tmp_path / ".python-version").write_text("3.14\n", encoding="utf-8")
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )

    (tmp_path / ".python-version").write_text("3.13\n", encoding="utf-8")

    decision = service.find_reusable(spec)

    assert decision.reusable is False
    assert decision.complete is True


def test_required_artifact_missing_makes_fingerprint_incomplete(tmp_path: Path) -> None:
    """Required validation artifacts must exist before evidence can be reused."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="quality_gate",
        display="uv run pyplexity check --json-out .pydex/artifacts/pyplexity.json",
        argv=["uv", "run", "pyplexity", "check", "--json-out", ".pydex/artifacts/pyplexity.json"],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[],
        artifact_paths=[".pydex/artifacts/pyplexity.json"],
    )

    fingerprint = service.build_fingerprint(spec)

    assert fingerprint.complete is False
    assert "Required artifact path is missing: .pydex/artifacts/pyplexity.json" in (
        fingerprint.reasons
    )


def test_success_with_incomplete_fingerprint_records_blocked(tmp_path: Path) -> None:
    """A zero exit code must fail closed when required evidence cannot be fingerprinted."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="quality_gate",
        display="uv run pyplexity check --json-out .pydex/artifacts/pyplexity.json",
        argv=["uv", "run", "pyplexity", "check", "--json-out", ".pydex/artifacts/pyplexity.json"],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[],
        artifact_paths=[".pydex/artifacts/pyplexity.json"],
    )

    record = service.record_execution(
        spec,
        returncode=0,
        stdout="quality gate passed but artifact was not created",
        stderr="",
        duration_seconds=1.0,
    )

    assert record.status == "blocked"
    assert record.fingerprint.startswith("incomplete:")


def test_packet_posture_includes_quality_gate_artifact_fingerprint(tmp_path: Path) -> None:
    """Packet posture should match quality-gate evidence that fingerprints its artifact."""

    _write_project(tmp_path)
    artifact = tmp_path / ".pydex" / "artifacts" / "pyplexity.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}", encoding="utf-8")
    service = ValidationEvidenceService(tmp_path)
    uv_prefix = resolve_uv_command_prefix(untrusted_root=tmp_path) or ("uv",)
    spec = build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="quality_gate",
        display="uv run pyplexity check --format text --json-out .pydex/artifacts/pyplexity.json",
        argv=[
            *uv_prefix,
            "run",
            "pyplexity",
            "check",
            "--format",
            "text",
            "--json-out",
            ".pydex/artifacts/pyplexity.json",
        ],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[],
        artifact_paths=[".pydex/artifacts/pyplexity.json"],
    )
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.0,
    )

    posture = service.posture_for_packets(
        [
            WorkPacketRecord(
                timestamp=datetime.now(tz=UTC),
                record_type="work_packet",
                work_id="work-020-build",
                status="queued",
                title="Build",
                objective="Build the packet.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=[],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**"],
                forbidden_write_paths=[],
                validation_commands=[
                    "uv run pyplexity check --format text --json-out "
                    ".pydex/artifacts/pyplexity.json"
                ],
            )
        ]
    )

    assert posture.evidence_ready is True
    assert posture.reusable_evidence == 1
    assert posture.missing_evidence == 0
    assert posture.stale_evidence == 0


def test_local_plan_and_proof_byproducts_do_not_stale_quality_gate(
    tmp_path: Path,
) -> None:
    """Ignored local plan and proof byproducts should not invalidate evidence reuse."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = build_validation_command_spec(
        work_id="work-090-release",
        plan_revision="plan-r2",
        tier="release",
        command_name="quality_gate",
        display="uv run pyplexity check",
        argv=["uv", "run", "pyplexity", "check"],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[],
        artifact_paths=[],
    )
    service.record_execution(
        spec,
        returncode=0,
        stdout="quality passed",
        stderr="",
        duration_seconds=1.0,
    )

    (tmp_path / "docs" / "plans").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "proofs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "plans" / "pydex-work-packets.md").write_text(
        "local plan projection\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "proofs" / "work-050-full-cli-proof.json").write_text(
        "{}\n",
        encoding="utf-8",
    )

    decision = service.find_reusable(spec)

    assert decision.reusable is True
    assert decision.complete is True


def test_repeated_reuse_preserves_original_source_evidence_id(tmp_path: Path) -> None:
    """Reuse markers should not form provenance chains through other reuse markers."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    original = service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )
    first_reuse = service.record_reuse_if_available(spec)
    second_reuse = service.record_reuse_if_available(spec)

    assert first_reuse is not None
    assert second_reuse is not None
    assert first_reuse.reused_from_evidence_id == original.evidence_id
    assert second_reuse.reused_from_evidence_id == original.evidence_id


def test_packet_posture_preserves_quoted_validation_argv(tmp_path: Path) -> None:
    """Posture specs should parse validation commands like workflow execution does."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    uv_prefix = resolve_uv_command_prefix(untrusted_root=tmp_path) or ("uv",)
    display = 'uv run pytest "tests/unit path" -q'
    spec = build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="tests",
        display=display,
        argv=[*uv_prefix, "run", "pytest", "tests/unit path", "-q"],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[".pydex/**"],
    )
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )

    posture = service.posture_for_packets(
        [
            WorkPacketRecord(
                timestamp=datetime.now(tz=UTC),
                record_type="work_packet",
                work_id="work-020-build",
                status="queued",
                title="Build feature",
                objective="Build feature.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=[],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**"],
                forbidden_write_paths=[".pydex/**"],
                validation_commands=[display],
            )
        ]
    )

    assert posture.evidence_ready is True
    assert posture.reusable_evidence == 1


def test_packet_posture_preserves_windows_backslash_argv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows path arguments should not be mangled by POSIX shlex rules."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    uv_prefix = resolve_uv_command_prefix(untrusted_root=tmp_path) or ("uv",)
    monkeypatch.setattr(evidence_service_module.os, "name", "nt")
    display = r"uv run pytest C:\repo\tests -q"
    spec = build_validation_command_spec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="tests",
        display=display,
        argv=[*uv_prefix, "run", "pytest", r"C:\repo\tests", "-q"],
        cwd=tmp_path,
        allowed_write_paths=["src/**", "tests/**"],
        forbidden_write_paths=[".pydex/**"],
    )
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )

    posture = service.posture_for_packets(
        [
            WorkPacketRecord(
                timestamp=datetime.now(tz=UTC),
                record_type="work_packet",
                work_id="work-020-build",
                status="queued",
                title="Build feature",
                objective="Build feature.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=[],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**"],
                forbidden_write_paths=[".pydex/**"],
                validation_commands=[display],
            )
        ]
    )

    assert posture.evidence_ready is True
    assert posture.reusable_evidence == 1


def test_changed_fingerprint_inputs_mark_prior_evidence_stale(tmp_path: Path) -> None:
    """Source or config changes should invalidate a previous validation record."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )

    (tmp_path / "src" / "sample" / "__init__.py").write_text(
        "VALUE = 2\n",
        encoding="utf-8",
    )
    decision = service.find_reusable(spec)
    posture = service.posture_for_packets(
        [
            WorkPacketRecord(
                timestamp=datetime.now(tz=UTC),
                record_type="work_packet",
                work_id="work-020-build",
                status="queued",
                title="Build feature",
                objective="Build feature.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=[],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**"],
                forbidden_write_paths=[".pydex/**"],
                validation_commands=["uv run pytest tests -q"],
            )
        ]
    )

    assert decision.reusable is False
    assert decision.complete is True
    assert decision.reasons == ["No successful evidence with the same fingerprint and tier exists."]
    assert posture.stale_evidence == 1
    assert posture.reusable_evidence == 0


def test_global_status_recomputes_stale_fingerprint_inputs(tmp_path: Path) -> None:
    """Unscoped evidence status should fail closed after source inputs change."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )

    (tmp_path / "src" / "sample" / "__init__.py").write_text(
        "VALUE = 3\n",
        encoding="utf-8",
    )
    posture = service.inspect_status().posture

    assert posture.evidence_ready is False
    assert posture.stale_evidence == 1
    assert posture.reusable_evidence == 0


def test_incomplete_fingerprint_fails_closed(tmp_path: Path) -> None:
    """Evidence reuse should be refused when a packet scope escapes the project."""

    _write_project(tmp_path)
    outside = tmp_path.parent / "outside.py"
    outside.write_text("VALUE = 1\n", encoding="utf-8")
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path, allowed_write_paths=[str(outside)])

    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )
    decision = service.find_reusable(spec)

    assert decision.reusable is False
    assert decision.complete is False
    assert decision.fingerprint.startswith("incomplete:")
    assert any("escapes the project root" in reason for reason in decision.reasons)


def test_record_reuse_appends_explicit_reuse_marker(tmp_path: Path) -> None:
    """Reuse should be visible as its own ledger row linked to the source evidence."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    original = service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=1.25,
    )

    reuse_record = service.record_reuse(spec, service.find_reusable(spec))
    ledger = read_validation_ledger(
        RuntimeStateService(tmp_path).layout.ledger_path("validation-ledger")
    )

    assert reuse_record.status == "reused"
    assert reuse_record.reused_from_evidence_id == original.evidence_id
    assert [record.status for record in ledger] == ["passed", "reused"]


def test_record_reuse_rejects_non_reusable_decision(tmp_path: Path) -> None:
    """The shared service should not let callers force reuse of failed evidence."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=1,
        stdout="",
        stderr="failed",
        duration_seconds=1.0,
    )

    decision = service.find_reusable(spec)

    assert decision.reusable is False
    assert decision.record is not None
    with pytest.raises(ValueError, match="reusable prior evidence"):
        service.record_reuse(spec, decision)


def test_legacy_validation_evidence_rows_default_duration(tmp_path: Path) -> None:
    """Existing validation ledgers without duration should still load."""

    _write_project(tmp_path)
    layout = RuntimeStateService(tmp_path).ensure_layout()
    path = layout.ledger_path("validation-ledger")
    path.write_text(
        json.dumps(
            {
                "timestamp": "2026-04-11T14:29:17+00:00",
                "record_type": "validation_evidence",
                "evidence_id": "ev-legacy-tests",
                "work_id": "work-020-build",
                "plan_revision": "plan-r1",
                "tier": "packet",
                "command_name": "tests",
                "display": "uv run pytest tests -q",
                "argv": ["uv", "run", "pytest", "tests", "-q"],
                "cwd": str(tmp_path),
                "returncode": 0,
                "status": "passed",
                "fingerprint": "sha256:legacy",
                "stdout_digest": "out",
                "stderr_digest": "err",
                "artifact_paths": [],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    records = read_validation_ledger(path)

    assert len(records) == 1
    assert records[0].duration_seconds == 0.0


def test_global_posture_uses_latest_record_per_command(tmp_path: Path) -> None:
    """A later passing run should clear stale posture from an older failed run."""

    _write_project(tmp_path)
    service = ValidationEvidenceService(tmp_path)
    spec = _spec(tmp_path)
    service.record_execution(
        spec,
        returncode=1,
        stdout="",
        stderr="failed",
        duration_seconds=0.5,
    )
    service.record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=0.5,
    )

    posture = service.inspect_status().posture

    assert posture.evidence_ready is True
    assert posture.stale_evidence == 0
    assert posture.reusable_evidence == 1
