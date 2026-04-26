"""Shared fixtures for operator CLI tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pydex.toolchain import UVBootstrapReport


@pytest.fixture()
def project_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for CLI tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "pydex").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def ready_setup_toolchain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep setup command tests focused on runtime-state behavior by default."""

    def fake_bootstrap(
        *,
        cwd: Path | None = None,
        untrusted_root: Path | None = None,
    ) -> UVBootstrapReport:
        del cwd
        del untrusted_root
        return UVBootstrapReport(
            status="ready",
            uv_command=("uv",),
            actions=(),
            blocked_reasons=(),
        )

    monkeypatch.setattr(
        "pydex.cli.runtime.bootstrap_uv_in_active_environment",
        fake_bootstrap,
    )


def write_codex_memory_fixture(
    project_root: Path,
    *,
    work_status: str | None = None,
) -> None:
    """Write a minimal compatibility-bridge fixture into `.codex-memory`."""

    ledger_root = project_root / ".codex-memory"
    ledger_root.mkdir(parents=True, exist_ok=True)
    timestamp = "2026-04-11T20:00:00Z"
    _write_jsonl(
        ledger_root / "session-ledger.jsonl",
        [
            {
                "timestamp": timestamp,
                "session_id": "sess-test",
                "event": "session_start",
            }
        ],
    )
    _write_jsonl(
        ledger_root / "decision-log.jsonl",
        [
            {
                "timestamp": timestamp,
                "decision_id": "dec-intent",
                "status": "accepted",
                "kind": "intent_contract",
                "intent_id": "intent-test",
                "target_outcome": "Build a disciplined Python runtime.",
                "desired_final_output": "A working PyDex CLI.",
                "purpose": "Test canonical state import.",
                "accepted_defaults": [".pydex/ is canonical runtime state."],
                "open_questions": [],
            }
        ],
    )
    _write_jsonl(
        ledger_root / "repo-map.jsonl",
        [
            {
                "timestamp": timestamp,
                "entity_id": "repo-root",
                "kind": "repository",
                "status": "current",
                "path": ".",
                "summary": "Fixture repo for CLI tests.",
                "harness": [],
                "invariants": [],
                "known_files": [],
                "planned_surfaces": [],
            }
        ],
    )
    progress_rows: list[dict[str, Any]] = [
        {
            "timestamp": timestamp,
            "record_type": "plan_revision",
            "plan_revision": "plan-r1",
            "status": "accepted",
            "summary": "Fixture plan revision",
        },
        {
            "timestamp": timestamp,
            "record_type": "work_packet",
            "work_id": "work-020-operator-cli",
            "status": "queued",
            "title": "Build operator CLI",
            "objective": "Implement the operator surface.",
            "plan_revision": "plan-r1",
            "authoritative_packet": True,
            "dependencies": [],
            "handoff_target": "$develop",
            "deliverables": [],
            "acceptance_criteria": [],
            "allowed_write_paths": [],
            "forbidden_write_paths": [],
            "validation_commands": [],
            "parallel_safe": False,
            "stop_conditions": [],
            "escalation_questions": [],
            "supported_imperatives": [],
            "intent_refs": ["intent-test"],
            "done_evidence": [],
        },
    ]
    if work_status is not None:
        progress_rows.append(
            {
                "timestamp": timestamp,
                "record_type": "work_status",
                "work_id": "work-020-operator-cli",
                "status": work_status,
                "summary": f"Fixture packet is {work_status}.",
            }
        )
    _write_jsonl(ledger_root / "progress-ledger.jsonl", progress_rows)
    (ledger_root / "worktree-ledger.jsonl").write_text("", encoding="utf-8")


@pytest.fixture()
def codex_memory_fixture() -> Callable[..., None]:
    """Return a helper that writes compatibility ledgers into a test repo."""

    return write_codex_memory_fixture


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n",
        encoding="utf-8",
    )
