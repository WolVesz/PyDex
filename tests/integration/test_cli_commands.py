"""CLI tests for the PyDex merge-supervision surface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.integration.app import app
from pydex.worktrees import WorktreeService
from tests.integration.conftest import seed_integration_runtime


def test_integration_plan_json_surfaces_candidates(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The standalone integration CLI should surface ordered candidates in JSON mode."""

    seed_integration_runtime(integration_repo)
    monkeypatch.chdir(integration_repo)

    result = CliRunner().invoke(app, ["plan", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["next_integration_work_id"] == "work-100-alpha"


def test_integration_inspect_json_does_not_persist_current_plan(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should not write the canonical current-plan artifact."""

    seed_integration_runtime(integration_repo)
    monkeypatch.chdir(integration_repo)

    result = CliRunner().invoke(app, ["inspect", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert not (integration_repo / ".pydex" / "integration" / "current-plan.json").exists()


def test_integration_record_json_blocks_missing_conflict_paths(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Conflicted outcomes should fail closed without explicit conflict paths."""

    seed_integration_runtime(integration_repo)
    monkeypatch.chdir(integration_repo)

    result = CliRunner().invoke(
        app,
        [
            "record",
            "--work-id",
            "work-100-alpha",
            "--outcome",
            "conflicted",
            "--summary",
            "Alpha conflicted.",
            "--provenance",
            "manual merge dry run",
            "--json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == [
        "Conflicted outcomes require one or more `--conflict-path` values."
    ]


def test_integration_record_json_persists_merged_outcome(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Merged outcomes should persist through the standalone CLI."""

    seed_integration_runtime(integration_repo)
    monkeypatch.chdir(integration_repo)
    runner = CliRunner()

    result = runner.invoke(
        app,
        [
            "record",
            "--work-id",
            "work-100-alpha",
            "--outcome",
            "merged",
            "--summary",
            "Merged alpha cleanly.",
            "--provenance",
            "commit alpha123",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "recorded"
    history_result = runner.invoke(app, ["history", "--json"])
    assert history_result.exit_code == 0
    history_payload = json.loads(history_result.stdout)
    assert history_payload["entries"][0]["work_id"] == "work-100-alpha"


def test_integration_history_json_fails_closed_on_malformed_ledger(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed durable history should yield a clean blocked JSON report."""

    seed_integration_runtime(integration_repo)
    monkeypatch.chdir(integration_repo)
    ledger_path = integration_repo / ".pydex" / "state" / "integration-ledger.jsonl"
    ledger_path.write_text("{bad json}\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["history", "--json"])

    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["command"] == "history"
    assert payload["blocked_reasons"]


def test_integration_plan_json_from_worktree_does_not_overwrite_owner_artifact(
    integration_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked worktree-side CLI planning must not mutate the owner-root artifact."""

    seed_integration_runtime(integration_repo)
    runner = CliRunner()
    monkeypatch.chdir(integration_repo)
    baseline_result = runner.invoke(app, ["plan", "--json"])
    assert baseline_result.exit_code == 0

    current_plan_path = integration_repo / ".pydex" / "integration" / "current-plan.json"
    baseline_payload = json.loads(current_plan_path.read_text(encoding="utf-8"))

    worktree_root = next(
        WorktreeService(integration_repo).derive_worktree_root().glob("work-100-alpha*")
    )
    monkeypatch.chdir(worktree_root)
    blocked_result = runner.invoke(app, ["plan", "--json"])

    assert blocked_result.exit_code == 1
    blocked_payload = json.loads(blocked_result.stdout)
    assert blocked_payload["status"] == "blocked"
    assert json.loads(current_plan_path.read_text(encoding="utf-8")) == baseline_payload
