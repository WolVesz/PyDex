"""Typer command surface for PyDex merge supervision."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Annotated, Protocol, cast

import click
import typer

from pydex.integration.models import IntegrationErrorReport, IntegrationOutcome
from pydex.integration.service import IntegrationService
from pydex.state.ledger import StateValidationError

app = typer.Typer(help="Inspect and record merge supervision for PyDex worktree lanes.")

ProvenanceOption = Annotated[
    list[str] | None,
    typer.Option(
        "--provenance",
        help="Repeatable provenance detail such as a commit, proof, or operator note.",
    ),
]
ConflictPathOption = Annotated[
    list[str] | None,
    typer.Option(
        "--conflict-path",
        help="Repeatable conflicting path. Required for conflicted outcomes.",
    ),
]


class RenderableReport(Protocol):
    """Protocol for integration reports emitted by the CLI."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""
        ...


@app.command("inspect")
def integration_inspect(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the current integration posture and candidate readiness."""

    report = _call_or_fail(
        "inspect",
        lambda: IntegrationService().inspect_current_integration(),
        json_output=json_output,
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("plan")
def integration_plan(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Plan the next ordered integration sequence without recording an outcome."""

    report = _call_or_fail(
        "plan",
        lambda: IntegrationService().plan_current_integration(),
        json_output=json_output,
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("record")
def integration_record(
    work_id: str = typer.Option(..., "--work-id", help="Record the outcome for one work lane."),
    outcome: str = typer.Option(
        ...,
        "--outcome",
        help="Record a merged or conflicted integration result.",
        click_type=click.Choice(["merged", "conflicted"]),
    ),
    summary: str = typer.Option(..., "--summary", help="Operator summary of the merge result."),
    provenance: ProvenanceOption = None,
    conflict_path: ConflictPathOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Record one durable merge-supervision outcome."""

    report = _call_or_fail(
        "record",
        lambda: IntegrationService().record_integration(
            work_id=work_id,
            outcome=cast(IntegrationOutcome, outcome),
            summary=summary,
            provenance=list(provenance or []),
            conflict_paths=list(conflict_path or []),
        ),
        json_output=json_output,
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("history")
def integration_history(
    limit: int = typer.Option(10, "--limit", min=1, help="Maximum records to show."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show recent durable integration-outcome records."""

    report = _call_or_fail(
        "history",
        lambda: IntegrationService().integration_history(limit=limit),
        json_output=json_output,
    )
    _emit_report(report, json_output=json_output)


def _emit_report(report: object, *, json_output: bool) -> None:
    """Emit a report model as JSON or text lines."""

    if not hasattr(report, "as_dict") or not hasattr(report, "as_lines"):
        raise ValueError("Integration report objects must expose as_dict() and as_lines().")
    renderable = cast(RenderableReport, report)
    if json_output:
        typer.echo(json.dumps(renderable.as_dict(), indent=2))
        return
    for line in renderable.as_lines():
        typer.echo(line)


def _call_or_fail[ReturnT](
    command: str,
    factory: Callable[[], ReturnT],
    *,
    json_output: bool,
) -> ReturnT:
    """Run one standalone command and translate startup failures into clean output."""

    try:
        return factory()
    except (OSError, StateValidationError, ValueError) as exc:
        report = IntegrationErrorReport(command=command, blocked_reasons=[str(exc)])
        _emit_report(report, json_output=json_output)
        raise typer.Exit(code=2) from exc


def main() -> None:
    """Run the standalone integration command surface."""

    app()
