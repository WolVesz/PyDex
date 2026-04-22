"""Model tests for PyDex merge supervision."""

from __future__ import annotations

from datetime import UTC, datetime

from pydex.integration.models import (
    IntegrationCandidate,
    IntegrationHistoryReport,
    IntegrationLedgerRecord,
    IntegrationPlanReport,
    IntegrationRecordReport,
)


def test_integration_reports_render_json_and_text() -> None:
    """Integration reports should render stable text and JSON payloads."""

    candidate = IntegrationCandidate(
        work_id="work-100-alpha",
        title="Alpha",
        packet_status="done",
        status="ready",
        merge_priority="normal",
        integration_strategy="merge",
        branch="pydex/work-100-alpha",
        base_branch="main",
        worktree_status="active",
        dirty=False,
    )
    plan = IntegrationPlanReport(
        status="ready",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        plan_revision="plan-r1",
        next_ready_work_id="work-060-merge-supervision",
        next_integration_work_id="work-100-alpha",
        current_plan_path="C:/repo/.pydex/integration/current-plan.json",
        candidates=[candidate],
        notes=["Derived from canonical state."],
    )
    record = IntegrationRecordReport(
        status="recorded",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        plan_revision="plan-r1",
        work_id="work-100-alpha",
        outcome="merged",
        summary="Merged alpha cleanly.",
        latest_record_path="C:/repo/.pydex/integration/latest-record.json",
    )
    history = IntegrationHistoryReport(
        project_root="C:/repo",
        entries=[
            IntegrationLedgerRecord(
                timestamp=datetime.now(tz=UTC),
                integration_id="int-1",
                work_id="work-100-alpha",
                outcome="merged",
                summary="Merged alpha cleanly.",
                branch="pydex/work-100-alpha",
                base_branch="main",
                merge_priority="normal",
                integration_strategy="merge",
                provenance=["commit abc123"],
            )
        ],
    )

    assert plan.as_dict()["status"] == "ready"
    assert "candidate=work-100-alpha:ready:merge:pydex/work-100-alpha" in "\n".join(
        plan.as_lines()
    )
    assert "outcome=merged" in record.as_lines()
    assert "record=work-100-alpha:merged:merge:pydex/work-100-alpha" in history.as_lines()
