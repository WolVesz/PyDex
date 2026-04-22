"""Shared fixtures for PyDex notification tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel

from pydex.integration.models import IntegrationLedgerRecord
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.review.models import ReviewPassRecord
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.service import RuntimeStateService


@pytest.fixture()
def notification_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository for hook and notification tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-notify'\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (tmp_path / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: 'off'\nlogging_profile: dev\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "sample_notify").mkdir(parents=True)
    (tmp_path / "src" / "sample_notify" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    return tmp_path


def seed_notification_runtime(
    project_root: Path,
    *,
    blocked: bool = False,
    open_question: bool = False,
    review_clean: bool = False,
    merge_conflict: bool = False,
) -> None:
    """Seed canonical state and optional external signals for notification tests."""

    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    operator_python = project_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.parent.mkdir(parents=True, exist_ok=True)
    operator_python.write_text("", encoding="utf-8")
    timestamp = datetime.now(tz=UTC)
    progress_rows: list[BaseModel] = [
        PlanRevisionRecord(
            timestamp=timestamp,
            record_type="plan_revision",
            plan_revision="plan-r1",
            status="accepted",
            summary="Accepted notification plan.",
            authoritative_projection="pydex plan show",
        ),
        WorkPacketRecord(
            timestamp=timestamp,
            record_type="work_packet",
            work_id="work-070-hooks-and-notifications",
            status="ready",
            title="Implement native hook management and best-effort notifications",
            objective="Ship project-local hooks and notifications.",
            plan_revision="plan-r1",
            authoritative_packet=True,
            dependencies=[],
            handoff_target="$develop",
            allowed_write_paths=["src/pydex/hooks/**", "src/pydex/notifications/**"],
            forbidden_write_paths=["src/pydex/mcp/**"],
            validation_commands=["uv run pytest tests/hooks tests/notifications -q"],
        ),
    ]
    if blocked:
        progress_rows.append(
            WorkStatusRecord(
                timestamp=timestamp,
                record_type="work_status",
                work_id="work-070-hooks-and-notifications",
                status="blocked",
                summary="Need an operator decision before continuing.",
                plan_revision="plan-r1",
                actor="pydex",
            )
        )
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("decision-log"),
                [
                    DecisionRecord(
                        timestamp=timestamp,
                        decision_id="dec-intent-notify",
                        status="accepted",
                        kind="intent_contract",
                        plan_revision="plan-r1",
                        intent_id="intent-notify",
                        target_outcome="Ship project-local hooks and best-effort notifications.",
                        desired_final_output="Standalone hook and notification surfaces.",
                        purpose="Operators need project-owned hook wiring and event surfacing.",
                        qa_scope_input="Project-local hooks and non-blocking notifications only.",
                        accepted_defaults=["Hooks are project-local and observational-only."],
                        open_questions=(
                            ["Should the operator answer this checkpoint?"] if open_question else []
                        ),
                        confidence=0.92,
                    )
                ],
            ),
            (
                runtime.layout.ledger_path("progress-ledger"),
                progress_rows,
            ),
            (
                runtime.layout.ledger_path("session-ledger"),
                [],
            ),
        ]
    )
    runtime.write_current_views()

    if review_clean:
        review_root = runtime.layout.runtime_root / "review"
        review_root.mkdir(parents=True, exist_ok=True)
        write_model_ledgers_atomically(
            [
                (
                    review_root / "pass-history.jsonl",
                    [
                        ReviewPassRecord(
                            timestamp=timestamp,
                            pass_id="review-pass-1",
                            work_id="work-070-hooks-and-notifications",
                            plan_revision="plan-r1",
                            status="clean",
                            pass_number=1,
                            summary="Review is clean.",
                            in_scope_finding_ids=[],
                            out_of_scope_finding_ids=[],
                            reviewer_roles=["Testing Expert"],
                            latest_pass_path=str(review_root / "latest-pass.json"),
                        )
                    ],
                )
            ]
        )

    if merge_conflict:
        write_model_ledgers_atomically(
            [
                (
                    runtime.layout.ledger_path("integration-ledger"),
                    [
                        IntegrationLedgerRecord(
                            timestamp=timestamp,
                            integration_id="int-work-070-conflict",
                            work_id="work-070-hooks-and-notifications",
                            outcome="conflicted",
                            summary="Conflict recorded.",
                            branch="codex/work-070",
                            base_branch="main",
                            merge_priority="normal",
                            integration_strategy="merge",
                            provenance=["manual merge dry run"],
                            conflict_paths=["src/pydex/hooks/service.py"],
                            notes=[],
                        )
                    ],
                )
            ]
        )


__all__ = ["notification_repo", "seed_notification_runtime"]
