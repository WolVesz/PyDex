"""Standalone command surface for PyDex notifications."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Never, Protocol, cast

import click
import typer

from pydex.notifications.models import NotificationEvent
from pydex.notifications.service import NotificationService
from pydex.state.ledger import StateValidationError

app = typer.Typer(
    add_completion=False,
    help="Emit and inspect best-effort PyDex notifications.",
    no_args_is_help=True,
)


class RenderableReport(Protocol):
    """Protocol for CLI-compatible notification reports."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""
        ...


@app.command("emit")
def emit(
    event: str = typer.Option(
        ...,
        "--event",
        click_type=click.Choice(
            [
                "blocked_state",
                "user_decision_checkpoint",
                "merge_conflict",
                "qa_clean",
                "session_end",
                "custom",
            ]
        ),
        help="Notification event kind.",
    ),
    summary: str = typer.Option(..., "--summary", help="Human-readable event summary."),
    status: str | None = typer.Option(
        None,
        "--status",
        help="Optional status override for the canonical notification ledger row.",
    ),
    detail_json: str | None = typer.Option(
        None,
        "--detail-json",
        help="Optional JSON details for the durable notification history.",
    ),
    dedupe_key: str | None = typer.Option(
        None,
        "--dedupe-key",
        help="Optional explicit dedupe key.",
    ),
    source_ref: str | None = typer.Option(
        None,
        "--source-ref",
        help="Optional source artifact reference for the event.",
    ),
    webhook_url: str | None = typer.Option(
        None,
        "--webhook-url",
        help="Optional webhook target. Delivery failures remain non-blocking.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Emit one best-effort notification."""

    details, warnings = _parse_detail_json(detail_json)
    report = _call_or_fail(
        lambda: NotificationService().emit(
            event=cast(NotificationEvent, event),
            summary=summary,
            status=status,
            details=details,
            dedupe_key=dedupe_key,
            source_ref=source_ref,
            webhook_url=webhook_url,
            warnings=warnings,
        )
    )
    _emit_report(report, json_output=json_output)


@app.command("scan")
def scan(
    webhook_url: str | None = typer.Option(
        None,
        "--webhook-url",
        help="Optional webhook target. Delivery failures remain non-blocking.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Scan current runtime state for notifiable events and emit them."""

    report = _call_or_fail(lambda: NotificationService().scan(webhook_url=webhook_url))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("history")
def history(
    limit: int = typer.Option(10, "--limit", min=1, help="Maximum entries to show."),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show recent durable notification history."""

    report = _call_or_fail(lambda: NotificationService().history(limit=limit))
    _emit_report(report, json_output=json_output)


def main() -> None:
    """Run the standalone PyDex notification surface."""

    app()


def _call_or_fail[ReturnT](factory: Callable[[], ReturnT]) -> ReturnT:
    try:
        return factory()
    except (FileNotFoundError, OSError, StateValidationError, ValueError) as exc:
        _fail(str(exc))


def _parse_detail_json(detail_json: str | None) -> tuple[dict[str, object], list[str]]:
    """Parse detail JSON, downgrading malformed payloads to warnings."""

    if detail_json is None or not detail_json.strip():
        return {}, []
    try:
        loaded = json.loads(detail_json)
    except json.JSONDecodeError as exc:
        return {}, [f"Detail JSON was ignored because it was malformed: {exc.msg}"]
    if not isinstance(loaded, dict):
        return {}, ["Detail JSON was ignored because it did not decode to an object."]
    return cast(dict[str, object], loaded), []


def _emit_report(report: RenderableReport, *, json_output: bool) -> None:
    if json_output:
        typer.echo(json.dumps(report.as_dict(), indent=2))
        return
    for line in report.as_lines():
        typer.echo(line)


def _fail(message: str, exit_code: int = 2) -> Never:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=exit_code)
