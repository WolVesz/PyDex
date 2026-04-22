"""Model and rendering tests for the PyDex review runtime."""

from __future__ import annotations

from datetime import UTC, datetime

from pydex.review.models import (
    ReviewCommandReport,
    ReviewerOutcome,
    ReviewFinding,
    ReviewHistoryReport,
    ReviewInspectReport,
    ReviewPassRecord,
    ReviewPrepareReport,
    ReviewRunReport,
)


def test_review_reports_render_json_and_lines() -> None:
    """Review report models should render machine and text views consistently."""

    command = ReviewCommandReport(
        name="tests",
        display="uv run pytest tests/review -q",
        argv=["uv", "run", "pytest", "tests/review", "-q"],
        returncode=0,
        stdout="ok",
        stderr="",
    )
    finding = ReviewFinding(
        finding_id="REVIEW-TEST-001",
        severity="medium",
        classification="in_scope",
        title="Missing tests",
        rationale="Tests are required for source-bearing scopes.",
        recommendation="Add tests.",
        source_roles=["Testing Expert"],
        artifact_paths=["src/pydex/review/service.py"],
    )
    reviewer = ReviewerOutcome(
        role="Testing Expert",
        quality_score=9.0,
        complexity_score=8.5,
        confidence=0.9,
        verdict="needs_fixes",
        findings=["REVIEW-TEST-001"],
        missing_or_weak_tests=["Missing tests"],
        safe_simplifications=["Keep the review scope bounded."],
    )
    inspect_report = ReviewInspectReport(
        status="ready",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        next_ready_work_id="work-049-review-runtime",
        target_work_id="work-049-review-runtime",
        title="Implement the review runtime",
        packet_status="queued",
        objective="Build the review runtime.",
        handoff_target="pydex review",
        dependencies=["work-048-develop-engine"],
        acceptance_criteria=["Recursive review works."],
        validation_commands=["uv run pytest tests/review -q"],
        reviewer_roles=["Testing Expert"],
        notes=["scope_packet=work-048-develop-engine"],
    )
    prepare_report = ReviewPrepareReport(
        status="ready",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        work_id="work-049-review-runtime",
        title="Implement the review runtime",
        objective="Build the review runtime.",
        scope_statement="Review the target packet and its dependencies.",
        goals=["Recursive review works."],
        non_goals=["Do not widen scope."],
        decision_rule="In-scope issues block clean review.",
        reviewer_roles=["Testing Expert"],
        artifact_paths=["src/pydex/review/service.py", "tests/review/test_service.py"],
        pass_number=1,
        validation_results=[command],
        bundle_path="C:/tmp/project/.pydex/review/current-review.json",
    )
    run_report = ReviewRunReport(
        status="needs_fixes",
        project_root="C:/tmp/project",
        plan_revision="plan-r1",
        work_id="work-049-review-runtime",
        pass_number=1,
        summary="Review found one in-scope issue.",
        next_action="Fix the issue and rerun review.",
        in_scope_findings=[finding],
        reviewer_outcomes=[reviewer],
        validation_results=[command],
        latest_pass_path="C:/tmp/project/.pydex/review/latest-pass.json",
    )
    history = ReviewHistoryReport(
        project_root="C:/tmp/project",
        entries=[
            ReviewPassRecord(
                timestamp=datetime.now(tz=UTC),
                pass_id="review-work-049-1",
                work_id="work-049-review-runtime",
                plan_revision="plan-r1",
                status="clean",
                pass_number=1,
                summary="Review is clean.",
                in_scope_finding_ids=[],
                out_of_scope_finding_ids=[],
                reviewer_roles=["Testing Expert"],
                latest_pass_path="C:/tmp/project/.pydex/review/latest-pass.json",
            )
        ],
    )

    assert inspect_report.as_dict()["target_work_id"] == "work-049-review-runtime"
    assert "reviewer=Testing Expert" in inspect_report.as_lines()
    assert prepare_report.as_dict()["bundle_path"] == prepare_report.bundle_path
    assert "validation=tests:0:uv run pytest tests/review -q" in prepare_report.as_lines()
    assert run_report.as_dict()["status"] == "needs_fixes"
    assert "in_scope=REVIEW-TEST-001:medium:Missing tests" in run_report.as_lines()
    assert history.entries[0].status == "clean"
    assert "pass=1:work-049-review-runtime:clean:Review is clean." in history.as_lines()
