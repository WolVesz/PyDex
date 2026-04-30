"""Status and resume command tests for the operator CLI."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.state.layout import CURRENT_VIEW_FILES, build_runtime_layout


def test_status_reports_setup_hint_when_only_compatibility_ledgers_exist(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should explain the explicit setup path when canonical state is missing."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["status", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["setup_required"] is True
    assert "compatibility-bridge import" in payload["setup_hint"]


def test_status_treats_partial_runtime_layout_as_setup_required(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partially created `.pydex` layout should not count as initialized state."""

    codex_memory_fixture(project_repo)
    (project_repo / ".pydex" / "state").mkdir(parents=True)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["status", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["setup_required"] is True
    assert "compatibility-bridge import" in payload["setup_hint"]


def test_resume_reports_next_ready_packet_after_setup_import(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume should surface the next ready work packet from canonical state."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    setup_result = runner.invoke(app, ["setup", "--compatibility-bridge", "import"])
    assert setup_result.exit_code == 0

    result = runner.invoke(app, ["resume", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["next_ready_work_id"] == "work-020-operator-cli"
    assert payload["handoff_target"] == "$develop"
    assert payload["title"] == "Build operator CLI"


def test_resume_reports_setup_hint_before_import(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume should surface the explicit import guidance before canonical setup."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["resume", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["setup_required"] is True
    assert "compatibility-bridge import" in payload["setup_hint"]
    assert "compatibility-bridge import" in payload["suggested_next_step"]


def test_resume_plain_text_reports_setup_hint_before_import(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume should print the same recovery guidance in plain-text mode."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["resume"])

    assert result.exit_code == 0
    assert "setup_hint=Run `pydex setup --compatibility-bridge import`" in result.stdout


def test_status_plain_text_reports_setup_hint_before_import(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should print the same setup hint branch in plain-text mode."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)

    result = CliRunner().invoke(app, ["status"])

    assert result.exit_code == 0
    assert "setup_hint=Run `pydex setup --compatibility-bridge import`" in result.stdout


def test_status_rebuilds_from_canonical_ledgers_when_current_views_are_missing(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should derive a snapshot from canonical ledgers when current views are absent."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["setup", "--compatibility-bridge", "import"]).exit_code == 0
    layout = build_runtime_layout(project_repo)
    for view_name in CURRENT_VIEW_FILES:
        layout.current_view_path(view_name).unlink()

    result = runner.invoke(app, ["status", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["setup_required"] is False
    assert payload["next_ready_work_id"] == "work-020-operator-cli"
    assert {
        "evidence_ready",
        "missing_evidence",
        "stale_evidence",
        "reusable_evidence",
    } <= payload.keys()


def test_resume_rebuilds_from_canonical_ledgers_when_current_views_are_missing(
    project_repo: Path,
    codex_memory_fixture: Callable[[Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume should still surface the next ready packet without persisted current views."""

    codex_memory_fixture(project_repo)
    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["setup", "--compatibility-bridge", "import"]).exit_code == 0
    layout = build_runtime_layout(project_repo)
    for view_name in CURRENT_VIEW_FILES:
        layout.current_view_path(view_name).unlink()

    result = runner.invoke(app, ["resume", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["setup_required"] is False
    assert payload["next_ready_work_id"] == "work-020-operator-cli"
    assert payload["handoff_target"] == "$develop"


def test_resume_reports_no_ready_packet_when_plan_is_complete(
    project_repo: Path,
    codex_memory_fixture: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resume should surface the terminal no-ready branch when all work is already done."""

    codex_memory_fixture(project_repo, work_status="done")
    monkeypatch.chdir(project_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["setup", "--compatibility-bridge", "import"]).exit_code == 0

    result = runner.invoke(app, ["resume", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["next_ready_work_id"] is None
    assert payload["suggested_next_step"] == "No ready packet is currently available."
