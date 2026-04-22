"""Standalone command surface for the PyDex asset installation framework."""

from __future__ import annotations

from collections.abc import Callable
from typing import Never, Protocol

import typer

from pydex.assets.service import AssetInstallError, AssetInstallService
from pydex.cli.runtime import render_json

app = typer.Typer(
    add_completion=False,
    help="Manage project-local PyDex-owned Codex adapter assets.",
    no_args_is_help=True,
)


class ReportProtocol(Protocol):
    """Small protocol for CLI-compatible asset reports."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping for this report."""
        ...

    def as_lines(self) -> list[str]:
        """Return a line-oriented text rendering for this report."""
        ...


@app.command("install")
def install(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite locally modified PyDex-owned asset files.",
    ),
) -> None:
    """Install the project-local PyDex-owned asset bundle."""

    service = AssetInstallService()
    report = _call_or_fail(lambda: service.install(force=force))
    _emit_report(report, json_output=json_output)


@app.command("refresh")
def refresh(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite locally modified PyDex-owned asset files.",
    ),
) -> None:
    """Refresh already-owned project-local assets from the bundled templates."""

    service = AssetInstallService()
    report = _call_or_fail(lambda: service.refresh(force=force))
    _emit_report(report, json_output=json_output)


@app.command("remove")
def remove(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    force: bool = typer.Option(
        False,
        "--force",
        help="Remove locally modified PyDex-owned asset files.",
    ),
) -> None:
    """Remove the project-local PyDex-owned asset bundle."""

    service = AssetInstallService()
    report = _call_or_fail(lambda: service.remove(force=force))
    _emit_report(report, json_output=json_output)


@app.command("status")
def status(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect project-local asset ownership state."""

    service = AssetInstallService()
    report = _call_or_fail(service.status)
    _emit_report(report, json_output=json_output)


def main() -> None:
    """Run the asset installer command surface."""

    app()


def _call_or_fail[ReturnT](factory: Callable[[], ReturnT]) -> ReturnT:
    try:
        return factory()
    except (FileNotFoundError, AssetInstallError, ValueError) as exc:
        _fail(str(exc))


def _emit_report(report: ReportProtocol, *, json_output: bool) -> None:
    if json_output:
        typer.echo(render_json(report.as_dict()))
        return
    for line in report.as_lines():
        typer.echo(line)


def _fail(message: str, exit_code: int = 2) -> Never:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=exit_code)
