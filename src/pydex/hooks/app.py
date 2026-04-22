"""Standalone command surface for project-local PyDex hooks."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Never, Protocol

import typer

from pydex.hooks.service import HookService

app = typer.Typer(
    add_completion=False,
    help="Manage project-local PyDex hook installation and observational execution.",
    no_args_is_help=True,
)
PROJECT_ROOT_OPTION = typer.Option(
    None,
    "--project-root",
    exists=False,
    dir_okay=True,
    file_okay=False,
    resolve_path=False,
    help="Optional explicit project root for installed project-local hooks.",
)


class RenderableReport(Protocol):
    """Protocol for CLI-compatible hook reports."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering."""
        ...


@app.command("install")
def install(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite locally modified PyDex-owned hook files.",
    ),
) -> None:
    """Install project-local observational hooks."""

    report = _call_or_fail(lambda: HookService().install(force=force))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("remove")
def remove(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Remove locally modified PyDex-owned hook files.",
    ),
) -> None:
    """Remove project-local PyDex hooks."""

    report = _call_or_fail(lambda: HookService().remove(force=force))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("status")
def status(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect project-local hook installation state."""

    report = _call_or_fail(lambda: HookService().status())
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("post-tool-use")
def post_tool_use(
    project_root: Path | None = PROJECT_ROOT_OPTION,
    webhook_url: str | None = typer.Option(
        None,
        "--webhook-url",
        help="Optional webhook target. Delivery failures remain non-blocking.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Run the observational post-tool-use hook."""

    try:
        report = HookService(project_root).post_tool_use(webhook_url=webhook_url)
    except (FileNotFoundError, OSError, ValueError) as exc:
        report = HookService.startup_failure_report(
            start=project_root,
            warning=str(exc),
        )
    _emit_report(report, json_output=json_output)


def main() -> None:
    """Run the standalone PyDex hook surface."""

    app()


def _call_or_fail[ReturnT](factory: Callable[[], ReturnT]) -> ReturnT:
    try:
        return factory()
    except (FileNotFoundError, OSError, ValueError) as exc:
        _fail(str(exc))


def _emit_report(report: RenderableReport, *, json_output: bool) -> None:
    if json_output:
        typer.echo(json.dumps(report.as_dict(), indent=2))
        return
    for line in report.as_lines():
        typer.echo(line)


def _fail(message: str, exit_code: int = 2) -> Never:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=exit_code)
