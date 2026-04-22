"""Release-contract consistency tests for the shipped PyDex surface."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from typer.testing import CliRunner

from pydex.cli.app import app

RUNNER = CliRunner()
ROOT_COMMANDS = (
    "setup",
    "launch",
    "doctor",
    "status",
    "resume",
    "config",
    "plan",
    "initialize",
    "develop",
    "review",
    "team",
)
UNSUPPORTED_ROOT_COMMANDS = (
    "`pydex merge`",
    "`pydex notify`",
    "`pydex hooks install`",
    "`pydex hooks remove`",
    "`pydex mcp serve`",
    "`pydex assets install`",
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _command_by_name(commands: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return one named proof command."""

    return next(command for command in commands if command["name"] == name)


def _json_stdout(command: dict[str, object]) -> dict[str, object]:
    """Parse a JSON-emitting proof command payload."""

    stdout = command["stdout"]
    assert isinstance(stdout, str)
    return json.loads(stdout)


def test_agents_and_packet_projection_match_current_views() -> None:
    """Shipped agent notes and packet docs should match canonical current state."""

    repo_root = _repo_root()
    agents_text = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    packets_text = (repo_root / "docs" / "plans" / "pydex-work-packets.md").read_text(
        encoding="utf-8"
    )
    current_work = json.loads(
        (repo_root / ".pydex" / "current" / "current-work.json").read_text(encoding="utf-8")
    )
    current_plan = json.loads(
        (repo_root / ".pydex" / "current" / "current-plan.json").read_text(encoding="utf-8")
    )

    assert current_work["active_work_ids"] == []
    assert current_work["next_ready_work_id"] is None
    assert "All scoped packets in the accepted project plan are complete." in agents_text
    assert "Next packet:" not in agents_text
    assert "Immediate goal:" not in agents_text
    assert "- Next ready packet: none" in packets_text
    assert "- All scoped packets are complete" in packets_text
    for work_id in current_plan["packet_order"]:
        assert f"`{work_id}`" in packets_text


def test_master_plan_operator_surface_matches_root_cli() -> None:
    """The documented root CLI surface should match the packaged operator."""

    repo_root = _repo_root()
    master_plan = (repo_root / "docs" / "plans" / "pydex-master-plan.md").read_text(
        encoding="utf-8"
    )
    result = RUNNER.invoke(app, ["--help"])

    assert result.exit_code == 0
    for command in ROOT_COMMANDS:
        assert command in result.stdout
        assert f"`pydex {command}`" in master_plan
    for unsupported in UNSUPPORTED_ROOT_COMMANDS:
        assert unsupported not in master_plan


def test_readme_review_examples_stay_on_valid_review_surface() -> None:
    """README examples should not point at a non-review work packet."""

    readme = (_repo_root() / "README.md").read_text(encoding="utf-8")

    assert "work-049-review-runtime" not in readme
    assert "pydex review inspect --json" in readme
    assert "pydex review prepare --json" in readme
    assert "pydex review run --json" in readme


def test_packaged_support_floor_is_consistent() -> None:
    """Package metadata, lockfile, docs, and durable decisions should agree on support floor."""

    repo_root = _repo_root()
    pyproject_text = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    lock_text = (repo_root / "uv.lock").read_text(encoding="utf-8")
    readme_text = (repo_root / "README.md").read_text(encoding="utf-8")
    codex_decisions = (repo_root / ".codex-memory" / "decision-log.jsonl").read_text(
        encoding="utf-8"
    )
    pydex_decisions = (repo_root / ".pydex" / "state" / "decision-log.jsonl").read_text(
        encoding="utf-8"
    )

    assert 'requires-python = ">=3.14"' in pyproject_text
    assert 'requires-python = ">=3.14"' in lock_text
    assert 'requires-python = ">=3.12"' not in pyproject_text
    assert 'requires-python = ">=3.12"' not in lock_text
    assert "Validated packaged support floor: Python `3.14`" in readme_text
    assert "dec-pydex-packaged-support-floor-01" in codex_decisions
    assert "dec-pydex-packaged-support-floor-01" in pydex_decisions


def test_repo_carried_proof_bundles_encode_expected_runtime_semantics() -> None:
    """Repo-carried proof transcripts should preserve the critical runtime semantics."""

    repo_root = _repo_root()
    full_cli = json.loads(
        (repo_root / "docs" / "proofs" / "work-050-full-cli-proof.json").read_text(
            encoding="utf-8"
        )
    )
    blocked_review = json.loads(
        (repo_root / "docs" / "proofs" / "work-050-blocked-review-proof.json").read_text(
            encoding="utf-8"
        )
    )
    extension_surface = json.loads(
        (repo_root / "docs" / "proofs" / "work-095-extension-surface-proof.json").read_text(
            encoding="utf-8"
        )
    )

    assert full_cli["scenario"] == "full-cli"
    assert full_cli["success"] is True
    full_cli_review = _command_by_name(full_cli["commands"], "review_run")
    full_cli_status = _command_by_name(full_cli["commands"], "status_after_initialize")
    assert full_cli_review["returncode"] == 0
    assert _json_stdout(full_cli_review)["status"] == "clean"
    assert full_cli_status["returncode"] == 0
    assert _json_stdout(full_cli_status)["next_ready_work_id"] == "work-020-build-cli-surface"

    assert blocked_review["scenario"] == "blocked-review"
    assert blocked_review["success"] is True
    blocked_inspect = _command_by_name(
        blocked_review["commands"],
        "review_inspect_before_develop",
    )
    assert blocked_inspect["returncode"] == 1
    blocked_payload = _json_stdout(blocked_inspect)
    assert blocked_payload["status"] == "blocked"
    assert blocked_payload["blocked_reasons"] == [
        "No review-target packet is currently active or ready."
    ]

    assert extension_surface["scenario"] == "all"
    assert extension_surface["success"] is True
    assert extension_surface["results"]
    assert all(result["success"] is True for result in extension_surface["results"])
    api_result = next(
        result for result in extension_surface["results"] if result["scenario"] == "api"
    )
    data_result = next(
        result for result in extension_surface["results"] if result["scenario"] == "data"
    )
    ml_result = next(
        result for result in extension_surface["results"] if result["scenario"] == "ml"
    )
    api_review = _command_by_name(api_result["commands"], "review_run")
    api_prepare = _command_by_name(api_result["commands"], "review_prepare")
    data_review = _command_by_name(data_result["commands"], "review_run")
    data_prepare = _command_by_name(data_result["commands"], "review_prepare")
    api_status = _command_by_name(api_result["commands"], "status_after_initialize")
    ml_status = _command_by_name(ml_result["commands"], "status_after_initialize")
    api_prepare_payload = cast(dict[str, Any], _json_stdout(api_prepare))
    data_prepare_payload = cast(dict[str, Any], _json_stdout(data_prepare))
    api_review_payload = cast(dict[str, Any], _json_stdout(api_review))
    data_review_payload = cast(dict[str, Any], _json_stdout(data_review))
    assert api_review["returncode"] == 0
    assert data_review["returncode"] == 0
    assert api_review_payload["status"] == "clean"
    assert data_review_payload["status"] == "clean"
    assert api_prepare_payload["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert data_prepare_payload["scope_statement"].startswith(
        "Review the full completed authoritative packet set plus the terminal target packet"
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in cast(list[str], api_review_payload["notes"])
    )
    assert any(
        note.startswith("Repo-level release sign-off widened the review scope")
        for note in cast(list[str], data_review_payload["notes"])
    )
    assert api_status["returncode"] == 0
    assert ml_status["returncode"] == 0
    assert _json_stdout(api_status)["next_ready_work_id"] == "work-020-build-api-surface"
    assert _json_stdout(ml_status)["next_ready_work_id"] == "work-020-build-ml-workflow"
