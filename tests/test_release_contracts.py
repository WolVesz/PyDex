"""Release-contract consistency tests for the shipped PyDex surface."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, cast

from typer.testing import CliRunner

from pydex.cli.app import app
from pydex.toolchain import UV_INSTALL_DISPLAY

RUNNER = CliRunner()
ROOT_COMMANDS = (
    "setup",
    "launch",
    "doctor",
    "status",
    "resume",
    "config",
    "codex",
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
GENERATED_STATE_PREFIXES = (
    ".pydex/",
    ".codex-memory/",
    ".codex/pydex/",
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _command_by_name(commands: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return one named proof command."""

    return next(command for command in commands if command["name"] == name)


def _assert_setup_contract(payload: dict[str, object]) -> None:
    """Assert a proof setup command exposes the current public setup contract."""

    assert set(payload) == {
        "status",
        "toolchain_status",
        "uv_command_present",
        "blocked_reasons",
        "toolchain_actions",
    }
    assert payload["status"] == "ready"
    assert payload["toolchain_status"] in {"ready", "installed"}
    assert payload["uv_command_present"] is True
    assert payload["blocked_reasons"] == []
    actions = payload["toolchain_actions"]
    assert isinstance(actions, list)
    for action in cast(list[dict[str, object]], actions):
        assert set(action) == {"name", "display", "returncode"}
        if action["name"] == "install_uv":
            assert action["display"] == UV_INSTALL_DISPLAY
            assert action["returncode"] == 0


def _assert_workflow_summary_contract(status: dict[str, object]) -> None:
    """Assert public proof workflow summaries keep validation and toolchain facts stable."""

    assert "repo_root" not in status
    assert "wheel_path" not in status
    validation_results = status.get("validation_results")
    if isinstance(validation_results, list):
        for result in cast(list[dict[str, object]], validation_results):
            assert set(result) == {"name", "display", "returncode"}
            assert isinstance(result["name"], str)
            assert isinstance(result["display"], str)
            assert isinstance(result["returncode"], int)
    toolchain_results = status.get("toolchain_results")
    if isinstance(toolchain_results, list):
        for result in cast(list[dict[str, object]], toolchain_results):
            assert set(result) == {"name", "display", "returncode"}


def _commands_from_proof_bundle(bundle: dict[str, Any]) -> list[dict[str, object]]:
    """Return every command record from a core or extension proof bundle."""

    commands: list[dict[str, object]] = []
    raw_commands = bundle.get("commands", [])
    if isinstance(raw_commands, list):
        commands.extend(cast(list[dict[str, object]], raw_commands))
    raw_suite_commands = bundle.get("suite_commands", [])
    if isinstance(raw_suite_commands, list):
        commands.extend(cast(list[dict[str, object]], raw_suite_commands))
    raw_results = bundle.get("results", [])
    if isinstance(raw_results, list):
        for result in cast(list[dict[str, Any]], raw_results):
            result_commands = result.get("commands", [])
            if isinstance(result_commands, list):
                commands.extend(cast(list[dict[str, object]], result_commands))
    return commands


def _git_ls_files() -> list[str]:
    repo_root = _repo_root()
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
        capture_output=True,
        text=False,
        check=False,
        shell=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    return [
        entry.decode("utf-8", errors="replace").replace("\\", "/")
        for entry in result.stdout.split(b"\0")
        if entry
    ]


def _forbidden_local_patterns() -> tuple[re.Pattern[str], ...]:
    unc_pattern = (
        r"(?<![:\\\w])" + re.escape("\\\\") + r"(?!\.\.)[^\\/\s\"']+" + r"[\\/][^\"'\r\n]+"
    )
    return (
        re.compile(r"[A-Za-z]:[\\/](?:Users|Documents|AppData)[\\/][^\"'\r\n]+"),
        re.compile(unc_pattern),
        re.compile(r"(?<![\w.])/(?:home|Users|mnt|opt)/[^\"'\r\n]+"),
        re.compile(r"(?<![\w.])/(?:tmp|var)/" + "pydex-" + r"[^\"'\r\n]+"),
        re.compile(r"Documents[\\/]" + "Playground"),
        re.compile(r"AppData[\\/]Local[\\/]Temp[\\/]" + "pydex-"),
    )


def _assert_no_forbidden_local_markers(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = path.read_text(encoding="utf-8", errors="ignore")
    for pattern in _forbidden_local_patterns():
        assert pattern.search(text) is None, f"{path} contains {pattern.pattern!r}"


def _assert_public_proof_schema(payload: dict[str, Any]) -> None:
    assert payload["schema_version"] == 1
    assert "repo_root" not in payload
    assert "wheel_path" not in payload
    assert "suite_commands" not in payload
    for command in _commands_from_proof_bundle(payload):
        assert set(command) == {"name", "returncode"}
    for result in cast(list[dict[str, Any]], payload.get("results", [])):
        assert "repo_root" not in result
        assert "wheel_path" not in result
        assert "parsed_reports" not in result


def _repo_carried_artifact(path: Path) -> Path:
    """Return a required release artifact and assert git tracks it when available."""

    repo_root = _repo_root()
    relative_path = path.relative_to(repo_root)
    assert path.exists(), f"Required repo-carried release artifact is missing: {relative_path}"
    if (repo_root / ".git").exists():
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(relative_path)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        assert tracked.returncode == 0, (
            "Required repo-carried release artifact is not tracked by git: "
            f"{relative_path}"
        )
    return path


def test_agents_and_packet_projection_match_tracked_release_docs() -> None:
    """Shipped agent notes and packet docs should not require ignored runtime state."""

    repo_root = _repo_root()
    agents_text = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    packets_text = (repo_root / "docs" / "plans" / "pydex-work-packets.md").read_text(
        encoding="utf-8"
    )
    completed_packet_ids = tuple(
        re.findall(r"^- `(work-[^`]+)`$", agents_text, flags=re.MULTILINE)
    )
    documented_packet_ids = tuple(
        re.findall(r"^### `(work-[^`]+)`$", packets_text, flags=re.MULTILINE)
    )

    assert completed_packet_ids
    assert documented_packet_ids == completed_packet_ids
    assert "All scoped packets in the accepted project plan are complete." in agents_text
    assert "The accepted plan revision is `pydex-plan-r2`." in agents_text
    assert "Next packet:" not in agents_text
    assert "Immediate goal:" not in agents_text
    assert "- Accepted plan revision: `pydex-plan-r2`" in packets_text
    assert "- Active packets: none" in packets_text
    assert "- Next ready packet: none" in packets_text
    assert "- All scoped packets are complete" in packets_text
    assert (
        "Canonical current state reports no active packet and no next ready packet."
        in agents_text
    )
    for work_id in completed_packet_ids:
        assert f"`{work_id}`" in packets_text
        packet_section = re.search(
            rf"(?ms)^### `{re.escape(work_id)}`$.*?(?=^### `work-|\Z)",
            packets_text,
        )
        assert packet_section is not None
        assert "- Status: completed" in packet_section.group(0)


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
    """Package metadata, lockfile, and docs should agree on support floor."""

    repo_root = _repo_root()
    pyproject_text = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    lock_text = _repo_carried_artifact(repo_root / "uv.lock").read_text(encoding="utf-8")
    readme_text = (repo_root / "README.md").read_text(encoding="utf-8")

    assert 'requires-python = ">=3.14"' in pyproject_text
    assert 'requires-python = ">=3.14"' in lock_text
    assert 'requires-python = ">=3.12"' not in pyproject_text
    assert 'requires-python = ">=3.12"' not in lock_text
    assert "Validated packaged support floor: Python `3.14`" in readme_text


def test_public_source_excludes_generated_state_and_local_paths() -> None:
    """Tracked public source should not include generated state or local proof paths."""

    repo_root = _repo_root()
    tracked = _git_ls_files()
    assert not any(
        path.startswith(prefix)
        for path in tracked
        for prefix in GENERATED_STATE_PREFIXES
    )
    for relative_path in tracked:
        _assert_no_forbidden_local_markers(repo_root / relative_path)


def test_repo_carried_proof_bundles_encode_expected_runtime_semantics() -> None:
    """Repo-carried proof summaries should preserve the critical runtime semantics."""

    repo_root = _repo_root()
    proof_paths = (
        repo_root / "docs" / "proofs" / "work-050-full-cli-proof.json",
        repo_root / "docs" / "proofs" / "work-050-blocked-review-proof.json",
        repo_root / "docs" / "proofs" / "work-095-extension-surface-proof.json",
    )
    proof_payloads: dict[str, dict[str, Any]] = {}
    for path in proof_paths:
        text = _repo_carried_artifact(path).read_text(encoding="utf-8")
        for pattern in _forbidden_local_patterns():
            assert pattern.search(text) is None, f"{path} contains {pattern.pattern!r}"
        payload = cast(dict[str, Any], json.loads(text))
        _assert_public_proof_schema(payload)
        workflow_statuses = cast(
            dict[str, dict[str, object]],
            payload.get("workflow_statuses", {}),
        )
        for status in workflow_statuses.values():
            _assert_workflow_summary_contract(status)
        for setup_contract in cast(list[dict[str, object]], payload.get("setup_contracts", [])):
            _assert_setup_contract(setup_contract)
        for result in cast(list[dict[str, Any]], payload.get("results", [])):
            for status in cast(
                dict[str, dict[str, object]],
                result.get("workflow_statuses", {}),
            ).values():
                _assert_workflow_summary_contract(status)
            for setup_contract in cast(list[dict[str, object]], result.get("setup_contracts", [])):
                _assert_setup_contract(setup_contract)
        proof_payloads[path.name] = payload
    full_cli = proof_payloads["work-050-full-cli-proof.json"]
    blocked_review = proof_payloads["work-050-blocked-review-proof.json"]
    extension_surface = proof_payloads["work-095-extension-surface-proof.json"]

    assert full_cli["scenario"] == "full-cli"
    assert full_cli["success"] is True
    full_cli_review = _command_by_name(full_cli["commands"], "review_run")
    full_cli_status = _command_by_name(full_cli["commands"], "status_after_initialize")
    assert full_cli_review["returncode"] == 0
    full_cli_statuses = cast(dict[str, Any], full_cli["workflow_statuses"])
    assert full_cli_statuses["review_run"]["status"] == "clean"
    assert full_cli_status["returncode"] == 0
    assert (
        full_cli_statuses["status_after_initialize"]["next_ready_work_id"]
        == "work-020-build-cli-surface"
    )

    assert blocked_review["scenario"] == "blocked-review"
    assert blocked_review["success"] is True
    blocked_inspect = _command_by_name(
        blocked_review["commands"],
        "review_inspect_before_develop",
    )
    assert blocked_inspect["returncode"] == 1
    blocked_payload = cast(
        dict[str, Any],
        blocked_review["workflow_statuses"]["review_inspect_before_develop"],
    )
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
    data_review = _command_by_name(data_result["commands"], "review_run")
    api_status = _command_by_name(api_result["commands"], "status_after_initialize")
    ml_status = _command_by_name(ml_result["commands"], "status_after_initialize")
    api_statuses = cast(dict[str, Any], api_result["workflow_statuses"])
    data_statuses = cast(dict[str, Any], data_result["workflow_statuses"])
    ml_statuses = cast(dict[str, Any], ml_result["workflow_statuses"])
    api_review_payload = cast(dict[str, Any], api_statuses["review_run"])
    data_review_payload = cast(dict[str, Any], data_statuses["review_run"])
    assert api_review["returncode"] == 0
    assert data_review["returncode"] == 0
    assert api_review_payload["status"] == "clean"
    assert data_review_payload["status"] == "clean"
    assert api_status["returncode"] == 0
    assert ml_status["returncode"] == 0
    assert api_statuses["status_after_initialize"]["next_ready_work_id"] == (
        "work-020-build-api-surface"
    )
    assert ml_statuses["status_after_initialize"]["next_ready_work_id"] == (
        "work-020-build-ml-workflow"
    )
