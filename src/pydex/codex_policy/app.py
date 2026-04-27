"""Typer commands for Codex policy inspection."""

from __future__ import annotations

from typing import Annotated, Never, Protocol, cast

import click
import typer

from pydex.cli.runtime import render_json
from pydex.codex_policy import CodexPolicyService
from pydex.config import CodexPolicyProfileName

app = typer.Typer(help="Inspect Codex-facing PyDex policy.", no_args_is_help=True)
policy_app = typer.Typer(help="Inspect and render repo-owned Codex policy.")
app.add_typer(policy_app, name="policy")

ProfileOption = Annotated[
    str,
    typer.Option(
        "--profile",
        help="Render safe Codex guidance for one PyDex policy profile.",
        click_type=click.Choice(["planning", "qa", "develop"]),
    ),
]


@policy_app.command("inspect")
def inspect_policy(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect local Codex settings against project policy."""

    report = CodexPolicyService().inspect()
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@policy_app.command("render")
def render_policy(
    profile: ProfileOption,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Render a safe settings snippet for one policy profile."""

    report = CodexPolicyService().render(cast(CodexPolicyProfileName, profile))
    _emit_report(report, json_output=json_output)


def _emit_report(report: object, *, json_output: bool) -> None:
    if not hasattr(report, "as_dict") or not hasattr(report, "as_lines"):
        _fail("Internal Codex policy report does not implement the CLI report contract.")
    typed_report = cast("_ReportProtocol", report)
    if json_output:
        typer.echo(render_json(typed_report.as_dict()))
        return
    for line in typed_report.as_lines():
        typer.echo(line)


class _ReportProtocol(Protocol):
    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible report."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text report."""
        ...


def _fail(message: str, exit_code: int = 2) -> Never:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=exit_code)
