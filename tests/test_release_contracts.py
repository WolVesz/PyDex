"""Release-contract consistency tests for the shipped PyDex surface."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, cast

import yaml

GENERATED_STATE_PREFIXES = (
    ".pydex/",
    ".codex-memory/",
    ".codex/pydex/",
    "docs/plans/",
    "docs/proofs/",
)
CI_RUNTIME_TEST_TARGET = "tests"
CI_RUNTIME_TEST_IGNORE = "--ignore=tests/e2e"
CI_RUNTIME_COVERAGE_TARGETS = (
    "src/pydex/assets",
    "src/pydex/codex_policy",
    "src/pydex/evidence",
    "src/pydex/hooks",
    "src/pydex/integration",
    "src/pydex/mcp",
    "src/pydex/models",
    "src/pydex/notifications",
    "src/pydex/orchestration",
    "pydex.readiness",
    "src/pydex/workflows/plan",
    "src/pydex/worktrees",
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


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


def _ci_step_run(step_name: str) -> str:
    """Return the run command for one CI step."""

    workflow_path = _repo_root() / ".github" / "workflows" / "ci.yml"
    raw_workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    assert isinstance(raw_workflow, dict)
    workflow = cast(dict[str, Any], raw_workflow)
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict)
    qa_job = cast(dict[str, Any], jobs).get("qa")
    assert isinstance(qa_job, dict)
    steps = cast(dict[str, Any], qa_job).get("steps")
    assert isinstance(steps, list)
    raw_steps = cast(list[object], steps)
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            continue
        step = cast(dict[str, Any], raw_step)
        if step.get("name") != step_name:
            continue
        run = step.get("run")
        assert isinstance(run, str)
        return run
    raise AssertionError(f"CI step is missing: {step_name}")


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


def test_ci_covers_newer_runtime_surfaces() -> None:
    """CI should exercise the newer agentic runtime surfaces explicitly."""

    tests_command = _ci_step_run("Tests")
    command_tokens = tests_command.split()

    assert CI_RUNTIME_TEST_TARGET in command_tokens
    assert CI_RUNTIME_TEST_IGNORE in command_tokens
    assert not any(token.startswith("tests/") for token in command_tokens)
    for target in CI_RUNTIME_COVERAGE_TARGETS:
        assert f"--cov={target}" in command_tokens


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
