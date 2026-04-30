"""CLI tests for validation evidence inspection commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.evidence import ValidationCommandSpec, ValidationEvidenceService


def _seed_evidence(project_root: Path) -> str:
    """Write one successful evidence record and return its id."""

    spec = ValidationCommandSpec(
        work_id="work-020-build",
        plan_revision="plan-r1",
        tier="packet",
        command_name="tests",
        display="uv run pytest tests -q",
        argv=["uv", "run", "pytest", "tests", "-q"],
        cwd=project_root,
        allowed_write_paths=["src/**"],
        forbidden_write_paths=[".pydex/**"],
        artifact_paths=[],
    )
    record = ValidationEvidenceService(project_root).record_execution(
        spec,
        returncode=0,
        stdout="passed",
        stderr="",
        duration_seconds=0.5,
    )
    return record.evidence_id


def test_evidence_status_json_reports_compact_posture(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`pydex evidence status --json` should expose compact evidence posture."""

    _seed_evidence(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["evidence", "status", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["evidence_ready"] is True
    assert payload["missing_evidence"] == 0
    assert payload["stale_evidence"] == 0
    assert payload["reusable_evidence"] == 1
    assert payload["total_evidence"] == 1


def test_evidence_explain_finds_record_by_id(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`pydex evidence explain` should find a matching evidence id."""

    evidence_id = _seed_evidence(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["evidence", "explain", evidence_id, "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["matched"] is True
    assert payload["records"][0]["evidence_id"] == evidence_id


def test_evidence_explain_reports_no_match(
    project_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No-match explanations should be explicit instead of silent."""

    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["evidence", "explain", "missing", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["matched"] is False
    assert payload["notes"] == ["No validation evidence matched the selector."]
