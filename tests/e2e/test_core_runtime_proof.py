"""End-to-end proof tests for the PyDex core runtime gate."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _repo_python() -> Path:
    return _repo_root() / ".venv" / "Scripts" / "python.exe"


def _run_proof_scenario(tmp_path: Path, scenario: str) -> subprocess.CompletedProcess[str]:
    output_path = tmp_path / f"{scenario}.json"
    return subprocess.run(
        [
            str(_repo_python()),
            str(_repo_root() / "scripts" / "run_core_runtime_proof.py"),
            "--scenario",
            scenario,
            "--output",
            str(output_path),
            "--json",
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _command_by_name(payload: dict[str, object], name: str) -> dict[str, object]:
    """Return one recorded command by name from the proof payload."""

    commands = cast(list[dict[str, object]], payload["commands"])
    for entry in commands:
        if entry["name"] == name:
            return entry
    raise AssertionError(f"Missing command record for {name!r}.")


def _command_names(payload: dict[str, object]) -> list[str]:
    """Return the recorded proof command names in order."""

    commands = cast(list[dict[str, object]], payload["commands"])
    return [cast(str, entry["name"]) for entry in commands]


def _json_stdout(entry: dict[str, object]) -> dict[str, Any]:
    """Parse one command record stdout as JSON."""

    return cast(dict[str, Any], json.loads(cast(str, entry["stdout"])))


def _core_proof_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the stable portions of a core proof payload."""

    current_work = cast(dict[str, Any], payload["current_views"].get("current-work", {}))
    return {
        "scenario": payload["scenario"],
        "success": payload["success"],
        "failure_reason": payload["failure_reason"],
        "command_names": _command_names(payload),
        "proof_notes": payload["proof_notes"],
        "current_work": {
            "next_ready_work_id": current_work.get("next_ready_work_id"),
            "blocked_work_ids": current_work.get("blocked_work_ids"),
            "done_work_ids": current_work.get("done_work_ids"),
        },
    }


def test_consumer_command_env_scrubs_pydex_and_virtualenv_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Consumer-repo proof commands should not inherit host PyDex or venv overrides."""

    from scripts.run_core_runtime_proof import _consumer_command_env

    monkeypatch.setenv("VIRTUAL_ENV", "C:/venv")
    monkeypatch.setenv("PYDEX_DEFAULT_SCOPE", "user")
    monkeypatch.setenv("PYDEX_LOGGING_PROFILE", "prod")
    monkeypatch.setenv("PYDEX_USER_SCOPE_ENABLED", "true")

    env = _consumer_command_env()

    assert "VIRTUAL_ENV" not in env
    assert "PYDEX_DEFAULT_SCOPE" not in env
    assert "PYDEX_LOGGING_PROFILE" not in env
    assert "PYDEX_USER_SCOPE_ENABLED" not in env


def test_core_runtime_proof_surfaces_blocked_review_state(tmp_path: Path) -> None:
    """A real consumer repo should expose blocked review state before review is ready."""

    result = _run_proof_scenario(tmp_path, "blocked-review")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = cast(dict[str, Any], json.loads(result.stdout))
    assert payload["success"] is True
    blocked_steps = [
        entry
        for entry in cast(list[dict[str, object]], payload["commands"])
        if entry["name"] == "review_inspect_before_develop"
    ]
    assert blocked_steps
    assert blocked_steps[0]["returncode"] != 0
    assert not any(
        "VIRTUAL_ENV=" in cast(str, entry["stderr"])
        for entry in cast(list[dict[str, object]], payload["commands"])
    )
    committed = cast(
        dict[str, Any],
        json.loads(
            (_repo_root() / "docs" / "proofs" / "work-050-blocked-review-proof.json").read_text(
                encoding="utf-8"
            )
        ),
    )
    assert _core_proof_summary(payload) == _core_proof_summary(committed)


def test_core_runtime_proof_passes_full_cli_workflow(tmp_path: Path) -> None:
    """PyDex should prove the full external CLI workflow end to end."""

    result = _run_proof_scenario(tmp_path, "full-cli")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = cast(dict[str, Any], json.loads(result.stdout))
    assert payload["success"] is True
    command_names = [
        cast(str, entry["name"])
        for entry in cast(list[dict[str, object]], payload["commands"])
    ]
    assert command_names == [
        "build_wheel",
        "create_operator_venv",
        "install_project_local_operator",
        "git_init",
        "setup",
        "plan_draft",
        "initialize_inspect",
        "initialize_apply",
        "status_after_initialize",
        "consumer_sync",
        "launch_dry_run_status",
        "launch_status",
        "develop_inspect",
        "develop_start",
        "develop_validate",
        "develop_complete",
        "review_inspect",
        "review_prepare",
        "review_run",
        "resume_after_review",
        "hooks_install",
        "mcp_install",
        "hooks_post_tool_use",
        "mcp_probe_memory_state",
        "mcp_probe_repo_intel",
    ]
    operator_launcher = Path(payload["repo_root"]) / ".pydex" / "operator" / "Scripts" / "pydex.exe"
    for name in ("setup", "plan_draft", "initialize_inspect", "initialize_apply"):
        entry = _command_by_name(payload, name)
        assert cast(list[str], entry["argv"])[0] == str(operator_launcher)
    review_root = Path(payload["repo_root"]) / ".pydex" / "review"
    assert (review_root / "current-review.json").exists()
    assert (review_root / "latest-pass.json").exists()
    assert (review_root / "latest-release-pass.json").exists()
    assert (review_root / "pass-history.jsonl").exists()
    review_prepare = _command_by_name(payload, "review_prepare")
    review_run = _command_by_name(payload, "review_run")
    review_prepare_payload = _json_stdout(review_prepare)
    review_payload = _json_stdout(review_run)
    assert review_prepare_payload["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in cast(list[str], review_payload["notes"])
    )
    assert payload["proof_notes"]
    assert not any(
        "VIRTUAL_ENV=" in cast(str, entry["stderr"])
        for entry in cast(list[dict[str, object]], payload["commands"])
    )
    current_views = cast(dict[str, dict[str, object]], payload["current_views"])
    current_work = current_views["current-work"]
    assert current_work["next_ready_work_id"] is None
    assert current_work["blocked_work_ids"] == []
    committed = cast(
        dict[str, Any],
        json.loads(
            (_repo_root() / "docs" / "proofs" / "work-050-full-cli-proof.json").read_text(
                encoding="utf-8"
            )
        ),
    )
    assert _core_proof_summary(payload) == _core_proof_summary(committed)
