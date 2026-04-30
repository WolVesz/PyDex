"""Typer command surface for the native PyDex review runtime."""

from __future__ import annotations

import json
from typing import Protocol, cast

import typer

from pydex.codex_policy import CodexPolicyService
from pydex.review.service import ReviewWorkflowService

app = typer.Typer(help="Inspect, prepare, and run the native PyDex review workflow.")
ReuseOption = typer.Option(
    True,
    "--reuse/--no-reuse",
    help="Allow reuse of matching successful validation evidence.",
)
ExplainReuseOption = typer.Option(
    False,
    "--explain-reuse",
    help="Include evidence reuse posture in command output.",
)


class RenderableReport(Protocol):
    """Protocol for review reports emitted by the review CLI."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""
        ...


@app.command("inspect")
def review_inspect(
    work_id: str | None = typer.Option(
        None,
        "--work-id",
        help="Inspect a specific review packet instead of the active or next-ready packet.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the active or next-ready review packet and its derived scope."""

    _require_codex_policy_ready()
    report = ReviewWorkflowService().inspect_current_review(work_id)
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("prepare")
def review_prepare(
    work_id: str | None = typer.Option(
        None,
        "--work-id",
        help="Prepare a specific review packet instead of the active or next-ready packet.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    reuse: bool = ReuseOption,
    explain_reuse: bool = ExplainReuseOption,
) -> None:
    """Run the pre-review harness and persist the current review bundle."""

    _require_codex_policy_ready()
    report = ReviewWorkflowService().prepare_current_review(
        work_id,
        reuse=reuse,
        explain_reuse=explain_reuse,
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("run")
def review_run(
    work_id: str | None = typer.Option(
        None,
        "--work-id",
        help="Run review for a specific packet instead of the active or next-ready packet.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    reuse: bool = ReuseOption,
    explain_reuse: bool = ExplainReuseOption,
) -> None:
    """Run one local review pass and persist the pass history."""

    _require_codex_policy_ready()
    report = ReviewWorkflowService().run_current_review(
        work_id,
        reuse=reuse,
        explain_reuse=explain_reuse,
    )
    _emit_report(report, json_output=json_output)
    if report.status != "clean":
        raise typer.Exit(code=1)


@app.command("history")
def review_history(
    limit: int = typer.Option(10, "--limit", min=1, help="Maximum review passes to show."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show recent persisted review-pass history."""

    report = ReviewWorkflowService().review_history(limit)
    _emit_report(report, json_output=json_output)


def _emit_report(report: object, *, json_output: bool) -> None:
    """Emit a report model as JSON or text lines."""

    if not hasattr(report, "as_dict") or not hasattr(report, "as_lines"):
        raise ValueError("Review report objects must expose as_dict() and as_lines().")
    renderable = cast(RenderableReport, report)
    if json_output:
        typer.echo(json.dumps(renderable.as_dict(), indent=2))
        return
    for line in renderable.as_lines():
        typer.echo(line)


def _require_codex_policy_ready() -> None:
    """Fail review commands when project Codex policy blocks the local config."""

    report = CodexPolicyService().inspect()
    if report.status == "blocked":
        reasons = "; ".join(report.blocked_reasons)
        typer.secho(
            f"Codex policy blocks review workflow: {reasons}",
            err=True,
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=2)
