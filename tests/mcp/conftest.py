"""Shared fixtures for project-local PyDex MCP tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    RepoMapRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService


def write_minimal_mcp_project(root: Path) -> None:
    """Create the minimal project markers needed for MCP service discovery."""

    (root / "pyproject.toml").write_text("[project]\nname='sample-mcp'\n", encoding="utf-8")
    (root / "config").mkdir()
    (root / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (root / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: 'off'\nlogging_profile: dev\n",
        encoding="utf-8",
    )
    (root / "src" / "sample_pkg").mkdir(parents=True)
    (root / "src" / "sample_pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs" / "runtime-state-contract.md").write_text("# Runtime State\n", encoding="utf-8")


@pytest.fixture()
def mcp_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repo for MCP tests."""

    write_minimal_mcp_project(tmp_path)
    seed_mcp_runtime(tmp_path)
    return tmp_path


def seed_mcp_runtime(project_root: Path) -> None:
    """Seed canonical runtime state for MCP packet tests."""

    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    operator_python = project_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.parent.mkdir(parents=True, exist_ok=True)
    operator_python.write_text("", encoding="utf-8")
    timestamp = datetime.now(tz=UTC)
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("decision-log"),
                [
                    DecisionRecord(
                        timestamp=timestamp,
                        decision_id="dec-intent",
                        status="accepted",
                        kind="intent_contract",
                        plan_revision="plan-r1",
                        intent_id="intent-mcp",
                        target_outcome="Expose read-mostly MCP state tooling.",
                        desired_final_output=(
                            "Project-local MCP servers for memory state and repo intel."
                        ),
                        purpose=(
                            "Reduce agent and operator rehydration cost without adding a "
                            "second state store."
                        ),
                        accepted_defaults=["Use uv with a repo-local .venv."],
                        confidence=0.94,
                    )
                ],
            ),
            (
                runtime.layout.ledger_path("progress-ledger"),
                [
                    PlanRevisionRecord(
                        timestamp=timestamp,
                        record_type="plan_revision",
                        plan_revision="plan-r1",
                        status="accepted",
                        summary="Accepted MCP plan.",
                        authoritative_projection="pydex plan show",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-040-planning-engine",
                        status="queued",
                        title="Implement planning engine",
                        objective="Deliver planning engine.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="$develop",
                        allowed_write_paths=["src/pydex/workflows/plan/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=["uv run pytest tests/workflows/plan -q --no-cov"],
                    ),
                    WorkStatusRecord(
                        timestamp=timestamp,
                        record_type="work_status",
                        work_id="work-040-planning-engine",
                        status="done",
                        summary="Completed planning engine.",
                        plan_revision="plan-r1",
                        validation_state="passed",
                        actor="pydex",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-080-mcp-state-tooling",
                        status="queued",
                        title="Implement MCP state tooling",
                        objective=(
                            "Expose read-mostly MCP services for canonical state and repo intel."
                        ),
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=["work-040-planning-engine"],
                        handoff_target="$develop",
                        allowed_write_paths=["src/pydex/mcp/**", "tests/mcp/**", "docs/**"],
                        forbidden_write_paths=["src/pydex/hooks/**"],
                        validation_commands=["uv run pytest tests/mcp -q --no-cov"],
                    ),
                ],
            ),
            (
                runtime.layout.ledger_path("repo-map"),
                [
                    RepoMapRecord(
                        timestamp=timestamp,
                        entity_id="repo-root",
                        kind="repository",
                        status="current",
                        path=".",
                        summary="Fixture repo for MCP tests.",
                        harness=[
                            "uv run pytest tests/mcp -q --no-cov",
                            "uv run pyright src/pydex/mcp tests/mcp",
                        ],
                    ),
                    RepoMapRecord(
                        timestamp=timestamp,
                        entity_id="mcp-service",
                        kind="module",
                        status="planned",
                        path="src/pydex/mcp/service.py",
                        summary="Read-mostly MCP service surface.",
                        harness=["uv run ruff check src/pydex/mcp tests/mcp"],
                        known_files=["src/pydex/mcp/service.py", "src/pydex/mcp/server.py"],
                        planned_surfaces=["memory-state", "repo-intel"],
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()
