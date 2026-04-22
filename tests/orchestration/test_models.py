"""Report-model tests for team orchestration."""

from __future__ import annotations

from pydex.orchestration.models import (
    TeamCloseReport,
    TeamPacketCandidate,
    TeamPlanReport,
    TeamProvisionReport,
    TeamStatusReport,
    WorktreeAssignment,
)


def test_team_plan_report_renders_plain_text_and_json() -> None:
    """The plan report should render the selected and rejected packet lines."""

    report = TeamPlanReport(
        status="ready",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        runtime_state_root="C:/repo/.pydex",
        plan_revision="plan-r1",
        next_ready_work_id="work-100-alpha",
        worktree_root="C:/worktrees/repo",
        base_branch="main",
        wave_id="wave-1",
        selected_packets=[
            TeamPacketCandidate(
                work_id="work-100-alpha",
                title="Alpha",
                packet_status="ready",
                parallel_safe=True,
                integration_strategy="merge",
                allowed_scope_roots=["src/pkg_a"],
            )
        ],
        rejected_packets=[
            TeamPacketCandidate(
                work_id="work-130-serial",
                title="Serial",
                packet_status="ready",
                parallel_safe=False,
                selection_reasons=["Packet is not marked parallel-safe."],
            )
        ],
        notes=["Serial remains the default."],
    )

    payload = report.as_dict()
    lines = report.as_lines()

    assert payload["status"] == "ready"
    assert "selected=work-100-alpha:merge:src/pkg_a" in lines
    assert "rejected=work-130-serial:Packet is not marked parallel-safe." in lines


def test_team_provision_status_and_close_reports_render_assignments() -> None:
    """The remaining team reports should render assignment details consistently."""

    assignment = WorktreeAssignment(
        worktree_id="wt-1",
        work_id="work-100-alpha",
        branch="pydex/work-100-alpha",
        base_branch="main",
        path="C:/worktrees/repo/work-100-alpha",
        status="active",
        wave_id="wave-1",
        notes=["Provisioned."],
        dirty=False,
        git_registered=True,
    )
    provision = TeamProvisionReport(
        status="provisioned",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        plan_revision="plan-r1",
        wave_id="wave-1",
        base_branch="main",
        worktree_root="C:/worktrees/repo",
        provisioned_worktrees=[assignment],
    )
    status = TeamStatusReport(
        status="ready",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        worktree_root="C:/worktrees/repo",
        entries=[assignment],
        notes=["Observed current state."],
    )
    close = TeamCloseReport(
        status="closed",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        plan_revision="plan-r1",
        closed_worktree=assignment.model_copy(update={"status": "closed"}),
        notes=["Closed cleanly."],
    )

    assert (
        "worktree=work-100-alpha:active:C:/worktrees/repo/work-100-alpha:"
        "pydex/work-100-alpha"
    ) in provision.as_lines()
    assert "status=ready" in status.as_lines()
    assert "dirty=False" in "\n".join(status.as_lines())
    assert (
        "closed_worktree=work-100-alpha:C:/worktrees/repo/work-100-alpha:"
        "pydex/work-100-alpha"
    ) in close.as_lines()
