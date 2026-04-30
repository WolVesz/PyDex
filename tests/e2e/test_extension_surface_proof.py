"""End-to-end proof tests for the PyDex extension surfaces."""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from typing import Any, cast

import pytest

pytestmark = pytest.mark.slow

EXTENSION_PROOF_TIMEOUT_SECONDS = 45 * 60


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _repo_python() -> Path:
    return _repo_root() / ".venv" / "Scripts" / "python.exe"


def _unexpected_warning_markers() -> tuple[str, ...]:
    return ("ResourceWarning", "unclosed database")


def _run_extension_proof(
    output_path: Path,
    raw_output_path: Path,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(_repo_python()),
            str(_repo_root() / "scripts" / "run_extension_surface_proof.py"),
            "--scenario",
            "all",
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
        timeout=EXTENSION_PROOF_TIMEOUT_SECONDS,
    )


def _raw_output_path(tmp_path: Path) -> Path:
    """Return an ignored local raw proof path accepted by the proof runner."""

    return (
        _repo_root()
        / ".pydex"
        / "proofs"
        / "raw"
        / f"test-extension-{tmp_path.name}-{uuid.uuid4().hex}.json"
    )


def _scenario_by_name(payload: dict[str, object], name: str) -> dict[str, object]:
    for result in cast(list[dict[str, object]], payload["results"]):
        if result["scenario"] == name:
            return result
    raise AssertionError(f"Missing scenario payload for {name!r}.")


def _names_from_commands(commands: list[dict[str, object]]) -> list[str]:
    return [cast(str, command["name"]) for command in commands]


def _command_names(result: dict[str, object]) -> list[str]:
    return [
        cast(str, command["name"])
        for command in cast(list[dict[str, object]], result["commands"])
    ]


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


def _assert_public_extension_proof_payload(payload: dict[str, Any]) -> None:
    """Assert generated extension summaries replace the old repo-carried fixture."""

    assert payload["schema_version"] == 1
    assert payload["scenario"] == "all"
    assert payload["success"] is True
    for key in ("repo_root", "wheel_path", "suite_commands", "parsed_reports"):
        assert key not in payload
    serialized = json.dumps(payload)
    for key in ("repo_root", "wheel_path", "stdout", "stderr", "argv", "cwd"):
        assert f'"{key}"' not in serialized
    _assert_public_command_summaries(payload["commands"])
    results = cast(list[dict[str, Any]], payload["results"])
    assert {result["scenario"] for result in results} == {"api", "data", "ml"}
    assert all(result["success"] is True for result in results)
    for result in results:
        _assert_public_command_summaries(result["commands"])
        _assert_public_setup_contracts(result["setup_contracts"])
        _assert_public_workflow_statuses(result["workflow_statuses"])


def _assert_no_unexpected_warning_markers(payload: dict[str, Any]) -> None:
    markers = _unexpected_warning_markers()
    for command in cast(list[dict[str, Any]], payload["suite_commands"]):
        combined = (
            cast(str, command.get("stdout", ""))
            + "\n"
            + cast(str, command.get("stderr", ""))
        )
        assert not any(marker in combined for marker in markers), combined
    for result in cast(list[dict[str, Any]], payload["results"]):
        for command in cast(list[dict[str, Any]], result["commands"]):
            combined = (
                cast(str, command.get("stdout", ""))
                + "\n"
                + cast(str, command.get("stderr", ""))
            )
            assert not any(marker in combined for marker in markers), combined
        for report in cast(dict[str, Any], result["parsed_reports"]).values():
            if not isinstance(report, dict):
                continue
            report_payload = cast(dict[str, Any], report)
            validation_results = report_payload.get("validation_results")
            if not isinstance(validation_results, list):
                continue
            for validation in cast(list[dict[str, Any]], validation_results):
                combined = (
                    cast(str, validation.get("stdout", ""))
                    + "\n"
                    + cast(str, validation.get("stderr", ""))
                )
                assert not any(marker in combined for marker in markers), combined


def test_extension_surface_proof_passes_all_profiles(tmp_path: Path) -> None:
    """PyDex should validate the API, data, and ML extension surfaces end to end."""

    output_path = tmp_path / "extension-proof.json"
    raw_output_path = _raw_output_path(tmp_path)
    result = _run_extension_proof(output_path, raw_output_path)

    assert result.returncode == 0, result.stdout + result.stderr
    payload = cast(dict[str, Any], json.loads(result.stdout))
    raw_payload = cast(dict[str, Any], json.loads(raw_output_path.read_text(encoding="utf-8")))
    assert output_path.exists()
    assert cast(dict[str, Any], json.loads(output_path.read_text(encoding="utf-8"))) == payload
    assert payload["scenario"] == "all"
    assert payload["success"] is True
    suite_commands = cast(list[dict[str, object]], payload["commands"])
    assert _names_from_commands(suite_commands) == ["build_wheel"]
    docs_text = (_repo_root() / "docs" / "extension-surface-proof.md").read_text(encoding="utf-8")
    readme_text = (_repo_root() / "README.md").read_text(encoding="utf-8")
    assert "seeded temporary external fixture repo" in docs_text
    assert "ML path is proven through planning and initialize posture" in readme_text
    _assert_no_unexpected_warning_markers(raw_payload)

    api_result = _scenario_by_name(raw_payload, "api")
    api_reports = cast(dict[str, Any], api_result["parsed_reports"])
    api_current_views = cast(dict[str, Any], api_result["current_views"])
    assert api_current_views
    assert {"current-intent", "current-plan", "current-work"} <= set(api_current_views)
    assert api_result["proof_notes"]
    assert api_result["success"] is True
    assert api_result["proof_depth"] == "full-workflow"
    assert _command_names(api_result) == [
        "create_operator_venv",
        "install_project_local_operator",
        "git_init",
        "setup",
        "plan_draft",
        "initialize_inspect",
        "initialize_apply",
        "status_after_initialize",
        "consumer_sync",
        "develop_inspect",
        "develop_start",
        "develop_validate",
        "develop_complete",
        "review_inspect",
        "review_prepare",
        "review_run",
        "resume_after_review",
    ]
    assert api_reports["plan_draft"]["profile"] == "api"
    assert api_reports["initialize_inspect"]["profile"] == "api"
    assert api_reports["initialize_apply"]["next_ready_work_id"] == "work-020-build-api-surface"
    assert api_reports["review_run"]["status"] == "clean"
    assert api_reports["review_prepare"]["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in cast(list[str], api_reports["review_run"]["notes"])
    )
    assert any(
        "seeded temporary external fixture repository" in note
        for note in cast(list[str], api_result["proof_notes"])
    )

    data_result = _scenario_by_name(raw_payload, "data")
    data_reports = cast(dict[str, Any], data_result["parsed_reports"])
    data_current_views = cast(dict[str, Any], data_result["current_views"])
    assert data_current_views
    assert {"current-intent", "current-plan", "current-work"} <= set(data_current_views)
    assert data_result["proof_notes"]
    assert data_result["success"] is True
    assert data_result["proof_depth"] == "full-workflow"
    assert _command_names(data_result) == [
        "create_operator_venv",
        "install_project_local_operator",
        "git_init",
        "setup",
        "plan_draft",
        "initialize_inspect",
        "initialize_apply",
        "status_after_initialize",
        "consumer_sync",
        "develop_inspect",
        "develop_start",
        "develop_validate",
        "develop_complete",
        "review_inspect",
        "review_prepare",
        "review_run",
        "resume_after_review",
    ]
    assert data_reports["plan_draft"]["profile"] == "data"
    assert data_reports["initialize_inspect"]["profile"] == "data"
    assert data_reports["initialize_apply"]["next_ready_work_id"] == "work-020-build-data-pipeline"
    assert data_reports["review_run"]["status"] == "clean"
    assert data_reports["review_prepare"]["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in cast(list[str], data_reports["review_run"]["notes"])
    )
    assert any(
        "parameterized SQL" in note
        for note in cast(list[str], data_result["proof_notes"])
    )

    ml_result = _scenario_by_name(raw_payload, "ml")
    ml_reports = cast(dict[str, Any], ml_result["parsed_reports"])
    ml_current_views = cast(dict[str, Any], ml_result["current_views"])
    assert ml_current_views
    assert {"current-intent", "current-plan", "current-work"} <= set(ml_current_views)
    assert ml_result["proof_notes"]
    assert ml_result["success"] is True
    assert ml_result["proof_depth"] == "plan-and-initialize"
    assert _command_names(ml_result) == [
        "create_operator_venv",
        "install_project_local_operator",
        "git_init",
        "setup",
        "plan_draft",
        "initialize_inspect",
        "initialize_apply",
        "status_after_initialize",
        "develop_inspect",
    ]
    assert ml_reports["plan_draft"]["profile"] == "ml"
    assert any(
        "PyTorch and PyTorch Lightning" in imperative
        for imperative in ml_reports["plan_draft"]["intent"]["imperatives"]
    )
    assert ml_reports["initialize_inspect"]["profile"] == "ml"
    assert ml_reports["initialize_apply"]["next_ready_work_id"] == "work-020-build-ml-workflow"
    assert ml_reports["develop_inspect"]["status"] == "ready"
    assert "review_run" not in ml_reports
    assert any(
        "planning and initialize posture" in note
        for note in cast(list[str], ml_result["proof_notes"])
    )
    _assert_public_extension_proof_payload(payload)
