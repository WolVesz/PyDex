"""Packaged Typer CLI for PyDex operator commands."""

from __future__ import annotations

import typer

from pydex.cli.app import app
from pydex.cli.runtime import build_doctor_report
from pydex.logging_config import configure_logging

__all__ = ["app", "build_doctor_report", "main"]


def main() -> None:
    """Run the Typer application."""

    try:
        configure_logging()
    except FileNotFoundError:
        pass
    except ValueError as exc:
        typer.secho(str(exc), err=True, fg=typer.colors.RED)
        raise SystemExit(2) from exc
    app()
