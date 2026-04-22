"""Standalone command surface for project-local PyDex MCP tooling."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Never, Protocol

import typer

from pydex.mcp.server import run_stdio_server
from pydex.mcp.service import MCPService

app = typer.Typer(
    add_completion=False,
    help="Manage project-local PyDex MCP installation and read-mostly stdio servers.",
    no_args_is_help=True,
)
PROJECT_ROOT_OPTION = typer.Option(
    None,
    "--project-root",
    exists=False,
    dir_okay=True,
    file_okay=False,
    resolve_path=False,
    help="Optional explicit project root for standalone MCP server execution.",
)


class RenderableReport(Protocol):
    """Protocol for CLI-compatible MCP reports."""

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
        help="Overwrite locally modified PyDex-owned MCP files.",
    ),
) -> None:
    """Install project-local MCP server definitions for the active repo."""

    report = _call_or_fail(lambda: MCPService().install(force=force))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("remove")
def remove(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Remove locally modified PyDex-owned MCP files.",
    ),
) -> None:
    """Remove project-local MCP server definitions for the active repo."""

    report = _call_or_fail(lambda: MCPService().remove(force=force))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("status")
def status(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect project-local MCP installation state."""

    report = _call_or_fail(lambda: MCPService().status())
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("inspect")
def inspect(
    server: str | None = typer.Option(
        None,
        "--server",
        help="Inspect a single MCP server instead of all available surfaces.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the available project-local MCP server surfaces."""

    report = _call_or_fail(lambda: MCPService().inspect(server_id=server))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("serve")
def serve(
    server: str = typer.Option(
        ...,
        "--server",
        help="The named project-local MCP server to expose over stdio.",
    ),
    project_root: Path | None = PROJECT_ROOT_OPTION,
) -> None:
    """Serve one project-local MCP surface over Content-Length framed JSON-RPC stdio."""

    try:
        run_stdio_server(server, start=project_root)
    except (FileNotFoundError, OSError, ValueError) as exc:
        _fail(str(exc))


def main() -> None:
    """Run the standalone MCP command surface."""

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
