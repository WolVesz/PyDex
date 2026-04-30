"""End-to-end proof tests for the PyDex core runtime gate."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any, cast

import pytest

from scripts.run_core_runtime_proof import _safe_public_text

pytestmark = pytest.mark.slow

PROOF_TEST_TIMEOUT_SECONDS = 30 * 60


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _repo_python() -> Path:
    return _repo_root() / ".venv" / "Scripts" / "python.exe"


def _run_proof_scenario(tmp_path: Path, scenario: str) -> subprocess.CompletedProcess[str]:
    output_path = tmp_path / f"{scenario}.json"
    raw_output_path = _raw_output_path(tmp_path, scenario)
    return subprocess.run(
        [
            str(_repo_python()),
            str(_repo_root() / "scripts" / "run_core_runtime_proof.py"),
            "--scenario",
            scenario,
            "--output",
            str(output_path),
            "--raw-output",
            str(raw_output_path),
            "--json",
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PROOF_TEST_TIMEOUT_SECONDS,
    )


def _raw_output_path(tmp_path: Path, scenario: str) -> Path:
    """Return an ignored local raw proof path accepted by the proof runner."""

    return (
        _repo_root()
        / ".pydex"
        / "proofs"
        / "raw"
        / f"test-{scenario}-{tmp_path.name}-{uuid.uuid4().hex}.json"
    )


def _latest_raw_output_path(scenario: str) -> Path:
    raw_root = _repo_root() / ".pydex" / "proofs" / "raw"
    matches = sorted(
        raw_root.glob(f"test-{scenario}-*.json"),
        key=lambda path: path.stat().st_mtime,
    )
    assert matches
    return matches[-1]


def _command_by_name(payload: dict[str, object], name: str) -> dict[str, object]:
    """Return one recorded command by name from the proof payload."""

    commands = cast(list[dict[str, object]], payload["commands"])
    for entry in commands:
        if entry["name"] == name:
            return entry
    raise AssertionError(f"Missing command record for {name!r}.")


def _json_stdout(entry: dict[str, object]) -> dict[str, Any]:
    """Parse one command record stdout as JSON."""

    return cast(dict[str, Any], json.loads(cast(str, entry["stdout"])))


def test_public_text_sanitizer_redacts_generic_local_paths() -> None:
    """Sanitized proof summaries should not depend on one local username or path style."""

    backslash = "\\"
    samples = (
        "path=" + "C:" + "/Users/" + "Alice" + "/Work/PyDex/proof.json",
        "path="
        + "D:"
        + backslash
        + "Workspaces"
        + backslash
        + "PyDex Proofs"
        + backslash
        + "proof.json",
        "path="
        + backslash
        + backslash
        + "fileserver"
        + backslash
        + "share"
        + backslash
        + "PyDex Proofs"
        + backslash
        + "proof.json",
        "path=/home/" + "alice" + "/work/pydex/proof.json",
    )

    for sample in samples:
        sanitized = _safe_public_text(sample)
        assert sanitized is not None
        assert "<local-path>" in sanitized
        assert "Alice" not in sanitized
        assert "alice" not in sanitized


def _assert_public_command_summaries(commands: object) -> None:
    """Assert public proof commands expose only stable command facts."""

    assert isinstance(commands, list)
    for command in cast(list[dict[str, object]], commands):
        assert set(command) == {"name", "returncode"}
        assert isinstance(command["name"], str)
        assert isinstance(command["returncode"], int)


def _assert_public_setup_contracts(contracts: object) -> None:
    """Assert setup contract summaries stay sanitized and stable."""

    assert isinstance(contracts, list)
    for contract in cast(list[dict[str, object]], contracts):
        assert set(contract) == {
            "status",
            "toolchain_status",
            "uv_command_present",
            "blocked_reasons",
            "toolchain_actions",
        }
        assert contract["status"] in {"ready", "blocked"}
        assert isinstance(contract["uv_command_present"], bool)
        assert isinstance(contract["blocked_reasons"], list)
        for action in cast(list[dict[str, object]], contract["toolchain_actions"]):
            assert set(action) == {"name", "display", "returncode"}


def _assert_public_workflow_statuses(statuses: object) -> None:
    """Assert workflow summaries do not leak raw process details."""

    assert isinstance(statuses, dict)
    for status in cast(dict[str, dict[str, object]], statuses).values():
        for key in ("repo_root", "wheel_path", "stdout", "stderr", "argv", "cwd"):
            assert key not in status
        validation_results = status.get("validation_results")
        if isinstance(validation_results, list):
            for result in cast(list[dict[str, object]], validation_results):
                assert set(result) == {"name", "display", "returncode"}
        toolchain_results = status.get("toolchain_results")
        if isinstance(toolchain_results, list):
            for result in cast(list[dict[str, object]], toolchain_results):
                assert set(result) == {"name", "display", "returncode"}


def _assert_public_core_proof_payload(payload: dict[str, Any], scenario: str) -> None:
    """Assert generated proof summaries replace the old repo-carried fixtures."""

    assert payload["schema_version"] == 1
    assert payload["scenario"] == scenario
    assert payload["success"] is True
    assert payload["failure_reason"] is None
    for key in ("repo_root", "wheel_path", "suite_commands", "parsed_reports"):
        assert key not in payload
    serialized = json.dumps(payload)
    for key in ("repo_root", "wheel_path", "stdout", "stderr", "argv", "cwd"):
        assert f'"{key}"' not in serialized
    _assert_public_command_summaries(payload["commands"])
    _assert_public_setup_contracts(payload["setup_contracts"])
    _assert_public_workflow_statuses(payload["workflow_statuses"])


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


def test_proof_runner_records_timed_out_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Proof command helpers should turn child timeouts into command records."""

    from scripts import run_core_runtime_proof as proof

    def fake_run(*_args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert kwargs["timeout"] == proof.COMMAND_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(
            cmd=["slow-tool"],
            timeout=1,
            output="partial stdout",
            stderr="partial stderr",
        )

    monkeypatch.setattr(proof.subprocess, "run", fake_run)
    commands: list[proof.CommandRecord] = []

    result = proof._run_command(
        "slow_step",
        ["slow-tool"],
        cwd=_repo_root(),
        commands=commands,
    )

    assert result.returncode == proof.TIMEOUT_RETURN_CODE
    assert result.stdout == "partial stdout"
    assert "slow_step timed out after 1 seconds." in result.stderr
    assert commands[0].returncode == proof.TIMEOUT_RETURN_CODE


def test_raw_output_path_must_use_ignored_local_proof_root(tmp_path: Path) -> None:
    """Raw proof transcripts should not be written to arbitrary public paths."""

    from scripts.run_core_runtime_proof import reject_raw_output_path

    reject_raw_output_path(_repo_root() / ".pydex" / "proofs" / "raw" / "ok.json")
    with pytest.raises(ValueError, match=r"under \.pydex/proofs/raw"):
        reject_raw_output_path(tmp_path / "raw.json")
    with pytest.raises(ValueError, match="docs/proofs"):
        reject_raw_output_path(_repo_root() / "docs" / "proofs" / "raw.json")


def test_core_runtime_proof_surfaces_blocked_review_state(tmp_path: Path) -> None:
    """A real consumer repo should expose blocked review state before review is ready."""

    result = _run_proof_scenario(tmp_path, "blocked-review")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = cast(dict[str, Any], json.loads(result.stdout))
    raw_payload = cast(
        dict[str, Any],
        json.loads(_latest_raw_output_path("blocked-review").read_text(encoding="utf-8")),
    )
    assert payload["success"] is True
    blocked_steps = [
        entry
        for entry in cast(list[dict[str, object]], raw_payload["commands"])
        if entry["name"] == "review_inspect_before_develop"
    ]
    assert blocked_steps
    assert blocked_steps[0]["returncode"] != 0
    assert not any(
        "VIRTUAL_ENV=" in cast(str, entry["stderr"])
        for entry in cast(list[dict[str, object]], raw_payload["commands"])
    )
    _assert_public_core_proof_payload(payload, "blocked-review")
    blocked_status = cast(
        dict[str, object],
        cast(dict[str, object], payload["workflow_statuses"])[
            "review_inspect_before_develop"
        ],
    )
    assert blocked_status["status"] == "blocked"
    assert blocked_status["blocked_reasons"] == [
        "No review-target packet is currently active or ready."
    ]


def test_core_runtime_proof_passes_full_cli_workflow(tmp_path: Path) -> None:
    """PyDex should prove the full external CLI workflow end to end."""

    result = _run_proof_scenario(tmp_path, "full-cli")

    assert result.returncode == 0, result.stdout + result.stderr
    payload = cast(dict[str, Any], json.loads(result.stdout))
    raw_payload = cast(
        dict[str, Any],
        json.loads(_latest_raw_output_path("full-cli").read_text(encoding="utf-8")),
    )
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
    operator_launcher = (
        Path(cast(str, raw_payload["repo_root"]))
        / ".pydex"
        / "operator"
        / "Scripts"
        / "pydex.exe"
    )
    for name in ("setup", "plan_draft", "initialize_inspect", "initialize_apply"):
        entry = _command_by_name(raw_payload, name)
        assert cast(list[str], entry["argv"])[0] == str(operator_launcher)
    review_root = Path(cast(str, raw_payload["repo_root"])) / ".pydex" / "review"
    assert (review_root / "current-review.json").exists()
    assert (review_root / "latest-pass.json").exists()
    assert (review_root / "latest-release-pass.json").exists()
    assert (review_root / "pass-history.jsonl").exists()
    review_prepare = _command_by_name(raw_payload, "review_prepare")
    review_run = _command_by_name(raw_payload, "review_run")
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
        for entry in cast(list[dict[str, object]], raw_payload["commands"])
    )
    current_views = cast(dict[str, dict[str, object]], raw_payload["current_views"])
    current_work = current_views["current-work"]
    assert current_work["next_ready_work_id"] is None
    assert current_work["blocked_work_ids"] == []
    _assert_public_core_proof_payload(payload, "full-cli")
    workflow_statuses = cast(dict[str, dict[str, object]], payload["workflow_statuses"])
    assert workflow_statuses["review_run"]["status"] == "clean"
    assert (
        workflow_statuses["status_after_initialize"]["next_ready_work_id"]
        == "work-020-build-cli-surface"
    )
