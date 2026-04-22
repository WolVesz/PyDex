"""Typer CLI for the PyDex package foundation."""

from __future__ import annotations

import platform
from dataclasses import dataclass
from pathlib import Path

import typer

from pydex._version import __version__
from pydex.logging_config import configure_logging
from pydex.paths import find_project_root, logging_config_path, runtime_state_root

app = typer.Typer(
    add_completion=False,
    help="PyDex is the Python-native Codex runtime for disciplined development workflows.",
    no_args_is_help=True,
)


@dataclass(frozen=True)
class DoctorReport:
    """A compact view of local package-foundation health."""

    project_root: Path
    python_version: str
    logging_config: Path
    runtime_state_root: Path


def build_doctor_report(start: Path | None = None) -> DoctorReport:
    """Build a basic environment report for the current repository."""

    project_root = find_project_root(start)
    return DoctorReport(
        project_root=project_root,
        python_version=platform.python_version(),
        logging_config=logging_config_path(project_root),
        runtime_state_root=runtime_state_root(project_root),
    )


def version_callback(value: bool) -> None:
    """Print the package version and exit when requested."""

    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main_callback(
    version: bool = typer.Option(
        False,
        "--version",
        help="Print the installed PyDex version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
) -> None:
    """Root command group for PyDex."""


@app.command("doctor")
def doctor() -> None:
    """Report the current repository baseline that later packets build on."""

    report = build_doctor_report()
    typer.echo(f"project_root={report.project_root}")
    typer.echo(f"python={report.python_version}")
    typer.echo(f"logging_config={report.logging_config}")
    typer.echo(f"runtime_state_root={report.runtime_state_root}")


def main() -> None:
    """Run the Typer application."""

    try:
        configure_logging()
    except FileNotFoundError:
        pass
    app()
