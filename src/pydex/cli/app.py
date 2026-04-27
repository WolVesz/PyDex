"""Typer application for the packaged PyDex operator surface."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Never, Protocol, cast

import click
import typer

from pydex._version import __version__
from pydex.cli.runtime import (
    build_config_report,
    build_doctor_report,
    build_launch_report,
    build_resume_report,
    build_status_report,
    execute_launch,
    render_json,
    resolve_scope,
    run_setup,
)
from pydex.codex_policy.app import app as codex_app
from pydex.config import (
    BridgeMode,
    LoadedOperatorSettings,
    OperatorScope,
    load_operator_settings,
)
from pydex.orchestration import TeamOrchestrationService
from pydex.review.app import app as review_app
from pydex.state.ledger import StateValidationError
from pydex.workflows.develop import DevelopWorkflowService
from pydex.workflows.initialize import InitializeWorkflowService
from pydex.workflows.plan.models import PlanningProfile, PlanningRequest
from pydex.workflows.plan.service import PlanningService

app = typer.Typer(
    add_completion=False,
    help="PyDex is the Python-native Codex runtime for disciplined development workflows.",
    no_args_is_help=True,
)
config_app = typer.Typer(help="Inspect project-local operator configuration.")
plan_app = typer.Typer(help="Create, inspect, and harden durable execution plans.")
initialize_app = typer.Typer(help="Inspect or apply the Python-first initialize workflow.")
develop_app = typer.Typer(help="Inspect or execute the native develop workflow.")
team_app = typer.Typer(help="Inspect or provision conservative packet-based worker waves.")
app.add_typer(config_app, name="config")
app.add_typer(codex_app, name="codex")
app.add_typer(plan_app, name="plan")
app.add_typer(initialize_app, name="initialize")
app.add_typer(develop_app, name="develop")
app.add_typer(team_app, name="team")
app.add_typer(review_app, name="review")
PROJECT_SCOPE_ONLY_MESSAGE = "PyDex currently supports only project scope on the root operator CLI."

ScopeOption = Annotated[
    str | None,
    typer.Option(
        "--scope",
        help="Resolve the operation in project scope.",
        click_type=click.Choice(["project"]),
    ),
]
BridgeModeOption = Annotated[
    str | None,
    typer.Option(
        "--compatibility-bridge",
        help="Explicit compatibility-bridge action to use during setup.",
        click_type=click.Choice(["off", "import", "export"]),
    ),
]
PlanRequestOption = Annotated[
    str,
    typer.Option(
        "--request",
        help="The planning request to turn into executable packets.",
    ),
]
PlanProfileOption = Annotated[
    str,
    typer.Option(
        "--profile",
        help="Python delivery profile to plan for.",
        click_type=click.Choice(["cli", "api", "data", "ml"]),
    ),
]
TargetOutcomeOption = Annotated[
    str | None,
    typer.Option(
        "--target-outcome",
        help="The desired outcome for this work.",
    ),
]
DesiredFinalOutputOption = Annotated[
    str | None,
    typer.Option(
        "--desired-final-output",
        help="The exact final artifact or delivery shape.",
    ),
]
PurposeOption = Annotated[
    str | None,
    typer.Option(
        "--purpose",
        help="Why the work matters.",
    ),
]
UserGoalOption = Annotated[
    str | None,
    typer.Option(
        "--user-goal",
        help="The user's concrete goal.",
    ),
]
QualityBarOption = Annotated[
    str | None,
    typer.Option(
        "--quality-bar",
        help="The required quality bar.",
    ),
]
ImperativeOption = Annotated[
    list[str] | None,
    typer.Option(
        "--imperative",
        help="Non-negotiable planning constraint.",
    ),
]
AntiGoalOption = Annotated[
    list[str] | None,
    typer.Option(
        "--anti-goal",
        help="Explicit anti-goal.",
    ),
]
SuccessCriterionOption = Annotated[
    list[str] | None,
    typer.Option(
        "--success-criterion",
        help="Concrete success criterion.",
    ),
]
AcceptableTradeoffOption = Annotated[
    list[str] | None,
    typer.Option(
        "--acceptable-tradeoff",
        help="Allowed tradeoff.",
    ),
]
UnacceptableTradeoffOption = Annotated[
    list[str] | None,
    typer.Option(
        "--unacceptable-tradeoff",
        help="Disallowed tradeoff.",
    ),
]
ScopeConstraintOption = Annotated[
    list[str] | None,
    typer.Option(
        "--scope-constraint",
        help="Explicit scope constraint.",
    ),
]
OutOfScopeOption = Annotated[
    list[str] | None,
    typer.Option(
        "--out-of-scope",
        help="Explicitly out-of-scope area.",
    ),
]
OpenQuestionOption = Annotated[
    list[str] | None,
    typer.Option(
        "--open-question",
        help="Known unresolved question.",
    ),
]
AllowToolchainInstallOption = Annotated[
    bool,
    typer.Option(
        "--allow-toolchain-install",
        help=(
            "Allow initialize apply to install uv or the preferred Python "
            "interpreter when needed."
        ),
    ),
]
WorkIdOption = Annotated[
    str | None,
    typer.Option(
        "--work-id",
        help="Operate on a specific work packet instead of the active or next-ready packet.",
    ),
]
ActionSummaryOption = Annotated[
    str,
    typer.Option(
        "--summary",
        help="A concise status summary for the develop transition.",
    ),
]
DoneEvidenceOption = Annotated[
    list[str] | None,
    typer.Option(
        "--done-evidence",
        help="Explicit done evidence to persist with the completion record.",
    ),
]
BlockedReasonOption = Annotated[
    list[str] | None,
    typer.Option(
        "--reason",
        help="Explicit blocker reason to append to the blocked status.",
    ),
]
DecisionKindOption = Annotated[
    str,
    typer.Option(
        "--kind",
        help="The durable decision kind to record.",
    ),
]
DecisionSummaryOption = Annotated[
    str,
    typer.Option(
        "--summary",
        help="The durable decision summary to record.",
    ),
]
DecisionRationaleOption = Annotated[
    list[str],
    typer.Option(
        "--rationale",
        help="One rationale entry for the decision. Repeat for multiple entries.",
    ),
]
DecisionConsequenceOption = Annotated[
    list[str] | None,
    typer.Option(
        "--consequence",
        help="One consequence entry for the decision. Repeat for multiple entries.",
    ),
]
TeamWorkIdOption = Annotated[
    list[str] | None,
    typer.Option(
        "--work-id",
        help="Limit the team plan to one or more specific ready work packets.",
    ),
]
MaxWorkersOption = Annotated[
    int | None,
    typer.Option(
        "--max-workers",
        help="Cap the number of concurrently provisioned worker lanes.",
    ),
]
ForceOption = Annotated[
    bool,
    typer.Option(
        "--force",
        help="Allow risky cleanup when closing a dirty or still-active worktree lane.",
    ),
]


class ReportProtocol(Protocol):
    """Small protocol for report-like CLI payloads."""

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible mapping for a CLI report."""
        ...

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering for a CLI report."""
        ...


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
def doctor(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Report the current repository baseline and operator readiness."""

    report = _call_or_fail(build_doctor_report)
    _emit_report(report, json_output=json_output)


@app.command("setup")
def setup(
    scope: ScopeOption = None,
    compatibility_bridge: BridgeModeOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Initialize or refresh the canonical `.pydex` runtime state."""

    loaded, resolved_scope = _resolve_project_scope(scope, allow_uninitialized=True)
    bridge_mode = cast(
        BridgeMode,
        compatibility_bridge or loaded.settings.compatibility_bridge_mode,
    )
    report = _call_or_fail(
        lambda: run_setup(
            scope=resolved_scope,
            compatibility_bridge_mode=bridge_mode,
            start=loaded.project_root,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@app.command("status")
def status(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Summarize current plan and work state from canonical runtime ledgers."""

    report = _call_or_fail(build_status_report)
    _emit_report(report, json_output=json_output)


@app.command("resume")
def resume(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Report the next executable packet and expected handoff target."""

    report = _call_or_fail(build_resume_report)
    _emit_report(report, json_output=json_output)


@app.command(
    "launch",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def launch(
    ctx: typer.Context,
    scope: ScopeOption = None,
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Print the child command without executing it.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Launch a child PyDex command with Windows-safe argument forwarding."""

    _loaded, resolved_scope = _resolve_project_scope(scope)
    report = _call_or_fail(
        lambda: build_launch_report(
            forwarded_args=list(ctx.args),
            scope=resolved_scope,
        )
    )
    if dry_run or json_output:
        _emit_report(report, json_output=json_output)
        return

    exit_code = execute_launch(report)
    raise typer.Exit(code=exit_code)


@config_app.command("show")
def config_show(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show the resolved project-local operator settings."""

    report = _call_or_fail(build_config_report)
    _emit_report(report, json_output=json_output)


@plan_app.command("draft")
def plan_draft(
    request: PlanRequestOption,
    profile: PlanProfileOption,
    target_outcome: TargetOutcomeOption = None,
    desired_final_output: DesiredFinalOutputOption = None,
    purpose: PurposeOption = None,
    user_goal: UserGoalOption = None,
    quality_bar: QualityBarOption = None,
    imperative: ImperativeOption = None,
    anti_goal: AntiGoalOption = None,
    success_criterion: SuccessCriterionOption = None,
    acceptable_tradeoff: AcceptableTradeoffOption = None,
    unacceptable_tradeoff: UnacceptableTradeoffOption = None,
    scope_constraint: ScopeConstraintOption = None,
    out_of_scope: OutOfScopeOption = None,
    open_question: OpenQuestionOption = None,
    accept_assumptions: bool = typer.Option(
        False,
        "--accept-assumptions",
        help=(
            "Proceed with explicit assumptions instead of stopping on unresolved "
            "high-value questions."
        ),
    ),
    preview: bool = typer.Option(
        False,
        "--preview",
        help="Build the plan without writing canonical state.",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Create a durable planning draft or surface the top missing intent questions."""

    planning_request = PlanningRequest(
        request=request,
        profile=cast(PlanningProfile, profile),
        target_outcome=target_outcome,
        desired_final_output=desired_final_output,
        purpose=purpose,
        user_goal=user_goal,
        quality_bar=quality_bar,
        imperatives=list(imperative or []),
        anti_goals=list(anti_goal or []),
        success_criteria=list(success_criterion or []),
        acceptable_tradeoffs=list(acceptable_tradeoff or []),
        unacceptable_tradeoffs=list(unacceptable_tradeoff or []),
        scope_constraints=list(scope_constraint or []),
        explicit_out_of_scope=list(out_of_scope or []),
        open_questions=list(open_question or []),
    )
    report = _call_or_fail(
        lambda: PlanningService().draft_plan(
            planning_request,
            accept_assumptions=accept_assumptions,
            persist=not preview,
        )
    )
    _emit_report(report, json_output=json_output)


@plan_app.command("show")
def plan_show(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show the current canonical planning state and latest accepted intent summary."""

    report = _call_or_fail(PlanningService().show_current_plan)
    _emit_report(report, json_output=json_output)


@plan_app.command("review")
def plan_review(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Run the local Socratic hardening pass over the current canonical plan."""

    report = _call_or_fail(PlanningService().review_current_plan)
    _emit_report(report, json_output=json_output)


@initialize_app.command("inspect")
def initialize_inspect(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the current project and report the native initialize posture."""

    report = _call_or_fail(lambda: InitializeWorkflowService().inspect_current_project())
    _emit_report(report, json_output=json_output)


@initialize_app.command("apply")
def initialize_apply(
    allow_toolchain_install: AllowToolchainInstallOption = False,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Apply the Python-first initialize workflow and validate the local harness."""

    report = _call_or_fail(
        lambda: InitializeWorkflowService().apply_current_project(
            allow_toolchain_install=allow_toolchain_install,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("inspect")
def develop_inspect(
    work_id: WorkIdOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the active or next-ready develop packet and its guardrails."""

    report = _call_or_fail(lambda: DevelopWorkflowService().inspect_current_work(work_id))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("start")
def develop_start(
    work_id: WorkIdOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Start the active or next-ready develop packet."""

    report = _call_or_fail(lambda: DevelopWorkflowService().start_current_work(work_id))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("validate")
def develop_validate(
    work_id: WorkIdOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Run the packet validation commands for the active develop lane."""

    report = _call_or_fail(lambda: DevelopWorkflowService().validate_current_work(work_id))
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("complete")
def develop_complete(
    summary: ActionSummaryOption,
    work_id: WorkIdOption = None,
    done_evidence: DoneEvidenceOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Complete the active develop packet after the harness passes."""

    report = _call_or_fail(
        lambda: DevelopWorkflowService().complete_current_work(
            summary=summary,
            work_id=work_id,
            done_evidence=list(done_evidence or []),
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("block")
def develop_block(
    summary: ActionSummaryOption,
    work_id: WorkIdOption = None,
    reason: BlockedReasonOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Record a blocked develop state for the current packet."""

    report = _call_or_fail(
        lambda: DevelopWorkflowService().block_current_work(
            summary=summary,
            reasons=list(reason or []),
            work_id=work_id,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@develop_app.command("decision")
def develop_decision(
    kind: DecisionKindOption,
    summary: DecisionSummaryOption,
    rationale: DecisionRationaleOption,
    consequence: DecisionConsequenceOption = None,
    work_id: WorkIdOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Record a durable develop-time decision."""

    report = _call_or_fail(
        lambda: DevelopWorkflowService().record_decision(
            kind=kind,
            summary=summary,
            rationale=list(rationale),
            consequences=list(consequence or []),
            work_id=work_id,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@team_app.command("inspect")
def team_inspect(
    work_id: TeamWorkIdOption = None,
    max_workers: MaxWorkersOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Inspect the current conservative worker-wave posture."""

    report = _call_or_fail(
        lambda: TeamOrchestrationService().inspect_current_wave(
            requested_work_ids=list(work_id or []),
            max_workers=max_workers,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@team_app.command("plan")
def team_plan(
    work_id: TeamWorkIdOption = None,
    max_workers: MaxWorkersOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Plan the next conservative worker wave without provisioning it."""

    report = _call_or_fail(
        lambda: TeamOrchestrationService().plan_current_wave(
            requested_work_ids=list(work_id or []),
            max_workers=max_workers,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@team_app.command("provision")
def team_provision(
    work_id: TeamWorkIdOption = None,
    max_workers: MaxWorkersOption = None,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Provision worktrees for the current conservative worker wave."""

    report = _call_or_fail(
        lambda: TeamOrchestrationService().provision_current_wave(
            requested_work_ids=list(work_id or []),
            max_workers=max_workers,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status != "provisioned":
        raise typer.Exit(code=1)


@team_app.command("status")
def team_status(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Show the current observed worktree lifecycle state."""

    report = _call_or_fail(TeamOrchestrationService().worktree_status)
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


@team_app.command("close")
def team_close(
    work_id: Annotated[
        str,
        typer.Option(
            "--work-id",
            help="Close the provisioned worktree for this work packet.",
        ),
    ],
    force: ForceOption = False,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Close one provisioned worktree lane."""

    report = _call_or_fail(
        lambda: TeamOrchestrationService().close_worktree(
            work_id=work_id,
            force=force,
        )
    )
    _emit_report(report, json_output=json_output)
    if report.status == "blocked":
        raise typer.Exit(code=1)


def _call_or_fail[ReturnT](factory: Callable[[], ReturnT]) -> ReturnT:
    """Run a report builder and translate runtime failures into clean CLI errors."""

    try:
        return factory()
    except (FileNotFoundError, StateValidationError, ValueError) as exc:
        _fail(str(exc))


def _emit_report(
    report: ReportProtocol,
    *,
    json_output: bool,
) -> None:
    """Emit a CLI report as JSON or plain-text lines."""

    if json_output:
        typer.echo(render_json(report.as_dict()))
        return
    for line in report.as_lines():
        typer.echo(line)


def _resolve_project_scope(
    scope: str | None,
    *,
    allow_uninitialized: bool = False,
) -> tuple[LoadedOperatorSettings, OperatorScope]:
    """Resolve scope for this packet and fail closed on any non-project mode."""

    loaded = _call_or_fail(
        lambda: load_operator_settings(allow_uninitialized=allow_uninitialized)
    )
    resolved_scope = resolve_scope(cast(OperatorScope | None, scope), loaded)
    if resolved_scope != "project":
        _fail(PROJECT_SCOPE_ONLY_MESSAGE)
    return loaded, resolved_scope


def _fail(message: str, exit_code: int = 2) -> Never:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=exit_code)
