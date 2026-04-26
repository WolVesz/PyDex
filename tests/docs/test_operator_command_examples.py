"""Documentation regression tests for public operator command examples."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET_DOCS = (
    REPO_ROOT / "README.md",
    *sorted((REPO_ROOT / "docs").rglob("*.md")),
)
ALLOWED_UV_RUN_CONTEXTS = (
    "## Developing PyDex Itself",
    "## Proofs",
    "## Current Packet Contract",
)


def test_public_operator_docs_use_installed_venv_command_path() -> None:
    """Normal operator docs should not reintroduce `uv run pydex` as the user path."""

    offenders: list[str] = []
    for path in TARGET_DOCS:
        section = ""
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.startswith("## "):
                section = line
            if "uv run pydex" in line and section not in ALLOWED_UV_RUN_CONTEXTS:
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_number}:{line}")

    assert offenders == []


def test_readme_core_proof_scenarios_match_runner_choices() -> None:
    """README proof commands should use scenarios accepted by the proof runner."""

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    runner = (REPO_ROOT / "scripts" / "run_core_runtime_proof.py").read_text(encoding="utf-8")
    scenario_tokens = {
        match.group(1)
        for match in re.finditer(
            r"run_core_runtime_proof\.py[\s\S]{0,400}?--scenario\s+([a-z0-9-]+)",
            readme,
        )
    }
    runner_choices_match = re.search(r"choices=\(([^)]*)\)", runner)
    assert runner_choices_match is not None
    runner_choices = set(re.findall(r'"([^"]+)"', runner_choices_match.group(1)))

    assert scenario_tokens
    assert scenario_tokens <= runner_choices
