"""CLI tests for the PyDex initialize command surface."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.cli import app
from pydex.initialize.service import CommandExecution, InitializeCommand
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
)
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    read_session_ledger,
    write_model_ledgers_atomically,
)
from pydex.state.service import RuntimeStateService
from pydex.workflows.initialize.models import InitializeRunReport


def _uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("uv",)


def _missing_project_root(
    _start: Path | None = None,
    *,
    allow_uninitialized: bool = False,
) -> Path:
    del _start
    del allow_uninitialized
    raise FileNotFoundError("Could not find a PyDex project root")


@pytest.fixture()
def initialize_cli_repo(tmp_path: Path) -> Path:
    """Create a minimal PyDex-shaped repository root for initialize CLI tests."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (tmp_path / "src" / "sample_app").mkdir(parents=True)
    (tmp_path / "src" / "sample_app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    return tmp_path


def _seed_initialize_cli_runtime(project_root: Path) -> None:
    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("decision-log"),
                [
                    DecisionRecord(
                        timestamp=timestamp,
                        decision_id="dec-intent",
                        status="accepted",
                        kind="intent_contract",
                        plan_revision="plan-r1",
                        intent_id="intent-current",
                        problem_statement="Build a Python CLI.",
                        target_outcome="Build a Python CLI.",
                        desired_final_output="A packaged Python CLI.",
                        purpose="Operators need a repeatable command surface.",
                        user_goal="Ship the CLI.",
                        solution_philosophy=["Optimize for accurate code first."],
                        imperatives=["Keep the implementation Python-first."],
                        anti_goals=["Do not widen scope."],
                        success_criteria=["The harness passes."],
                        quality_bar="High",
                        target_users=["PyDex operators"],
                        primary_workflows=[
                            "An operator initializes a Python project before development."
                        ],
                        failure_modes=[
                            "Ambiguous initialization intent blocks before scaffolding."
                        ],
                        validation_expectations=[
                            "Initialize validation and the baseline harness pass."
                        ],
                        architecture_assumptions=[
                            "Keep initialize state in append-only PyDex ledgers."
                        ],
                        autonomy_boundaries=[
                            "Ask before changing setup/toolchain scope."
                        ],
                        acceptable_tradeoffs=["Prefer explicit code."],
                        unacceptable_tradeoffs=["Do not sacrifice correctness."],
                        scope_constraints=["Keep the repo project-scoped."],
                        explicit_out_of_scope=["Non-Python runtime dependencies."],
                        qa_scope_input="Ship the CLI.",
                        accepted_defaults=["Use uv."],
                        open_questions=[],
                        material_open_questions=[],
                        readiness_posture="ready",
                        confidence=0.9,
                    )
                ],
            ),
            (
                runtime.layout.ledger_path("progress-ledger"),
                [
                    PlanRevisionRecord(
                        timestamp=timestamp,
                        record_type="plan_revision",
                        plan_revision="plan-r1",
                        status="accepted",
                        summary="Accepted plan.",
                        authoritative_projection="pydex plan show",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-010-initialize-project",
                        status="queued",
                        title="Initialize the Python project baseline",
                        objective="Turn the approved plan into a runnable Python baseline.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="pydex initialize",
                        allowed_write_paths=["src/**", "tests/**", "docs/**"],
                        forbidden_write_paths=[".pydex/state/**"],
                        validation_commands=["uv run pytest"],
                        worktree_policy="recommended",
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def test_initialize_inspect_reports_current_plan_state(
    initialize_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize inspect should surface the current plan revision and missing baseline files."""

    _seed_initialize_cli_runtime(initialize_cli_repo)
    monkeypatch.chdir(initialize_cli_repo)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    result = CliRunner().invoke(app, ["initialize", "inspect", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["plan_revision"] == "plan-r1"
    assert payload["next_ready_work_id"] == "work-010-initialize-project"
    assert any(path.endswith("config\\pydex.yaml") for path in payload["missing_paths"])


def test_initialize_inspect_blocks_fast_mode_policy(
    initialize_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize inspect should honor the workflow Codex policy gate."""

    _seed_initialize_cli_runtime(initialize_cli_repo)
    codex_config = initialize_cli_repo / "codex-config.toml"
    codex_config.write_text('service_tier = "fast"\n', encoding="utf-8")
    monkeypatch.setenv("PYDEX_CODEX_CONFIG_PATH", str(codex_config))
    monkeypatch.chdir(initialize_cli_repo)

    result = CliRunner().invoke(app, ["initialize", "inspect", "--json"])

    assert result.exit_code == 2
    assert "Codex policy blocks this workflow" in result.stderr
    assert "service_tier selects fast" in result.stderr


def test_initialize_inspect_requires_setup_before_bare_repo_bootstrap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize should not be the first PyDex command in a bare directory."""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("pydex.state.layout.find_project_root", _missing_project_root)

    result = CliRunner().invoke(app, ["initialize", "inspect", "--json"])

    assert result.exit_code == 2
    assert "Could not find a PyDex project root" in result.stderr
    assert not (tmp_path / ".pydex").exists()


def test_initialize_apply_returns_nonzero_on_blocked_report(
    initialize_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize apply should exit nonzero when the workflow blocks."""

    class FakeService:
        def apply_current_project(
            self,
            *,
            allow_toolchain_install: bool = False,
            reuse: bool = True,
            explain_reuse: bool = False,
        ) -> InitializeRunReport:
            del reuse
            del explain_reuse
            return InitializeRunReport(
                status="blocked",
                project_root=str(initialize_cli_repo),
                plan_revision="plan-r1",
                next_ready_work_id="work-010-initialize-project",
                created_files=[],
                updated_files=[],
                preserved_files=[],
                blocked_reasons=["toolchain blocked"],
                notes=[],
                toolchain_results=[],
                validation_results=[],
            )

    cli_app_module = import_module("pydex.cli.app")
    monkeypatch.setattr(cli_app_module, "InitializeWorkflowService", lambda: FakeService())
    monkeypatch.chdir(initialize_cli_repo)

    result = CliRunner().invoke(app, ["initialize", "apply", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["blocked_reasons"] == ["toolchain blocked"]


def test_initialize_apply_real_cli_path_supports_allow_toolchain_install(
    initialize_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real CLI path should scaffold and pass through `--allow-toolchain-install`."""

    _seed_initialize_cli_runtime(initialize_cli_repo)
    monkeypatch.chdir(initialize_cli_repo)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        if command.name == "quality_gate":
            artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    result = CliRunner().invoke(
        app,
        ["initialize", "apply", "--allow-toolchain-install", "--json"],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "initialized"
    assert payload["next_ready_work_id"] is None
    assert any(path.endswith("config\\pydex.yaml") for path in payload["created_files"])
    assert [item["name"] for item in payload["toolchain_results"]] == [
        "install_python",
        "create_venv",
        "sync_dependencies",
    ]
    assert "Build a Python CLI." in (initialize_cli_repo / "README.md").read_text(encoding="utf-8")
    snapshot = RuntimeStateService(initialize_cli_repo).derive_current_views()
    assert snapshot.work.done_work_ids == ["work-010-initialize-project"]


def test_initialize_apply_rerun_keeps_next_non_initialize_packet_ready(
    initialize_cli_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Initialize reruns must not mark the next non-initialize packet as done."""

    _seed_initialize_cli_runtime(initialize_cli_repo)
    runtime = RuntimeStateService(initialize_cli_repo)
    timestamp = datetime.now(tz=UTC)
    progress_path = runtime.layout.ledger_path("progress-ledger")
    session_path = runtime.layout.ledger_path("session-ledger")
    decision_path = runtime.layout.ledger_path("decision-log")
    progress_ledger = read_progress_ledger(progress_path)
    session_ledger = read_session_ledger(session_path)
    decision_ledger = read_decision_ledger(decision_path)
    progress_ledger.extend(
        [
            WorkPacketRecord(
                timestamp=timestamp,
                record_type="work_packet",
                work_id="work-020-build-cli-surface",
                status="queued",
                title="Implement the CLI surface",
                objective="Build the CLI surface.",
                plan_revision="plan-r1",
                authoritative_packet=True,
                dependencies=["work-010-initialize-project"],
                handoff_target="pydex develop",
                allowed_write_paths=["src/**", "tests/**", "docs/**"],
                forbidden_write_paths=[".pydex/state/**"],
                validation_commands=["uv run pytest"],
            )
        ]
    )
    progress_ledger.append(
        WorkStatusRecord(
            timestamp=timestamp,
            record_type="work_status",
            work_id="work-010-initialize-project",
            status="done",
            summary="Completed initialize packet.",
            plan_revision="plan-r1",
            validation_state="passed",
            actor="pydex",
        )
    )
    write_model_ledgers_atomically(
        [
            (decision_path, decision_ledger),
            (progress_path, progress_ledger),
            (session_path, session_ledger),
        ]
    )
    runtime.write_current_views()
    monkeypatch.chdir(initialize_cli_repo)
    monkeypatch.setattr("pydex.initialize.service._resolve_uv_command_prefix", _uv_command)

    def fake_run(project_root: Path, command: InitializeCommand) -> CommandExecution:
        if command.name == "quality_gate":
            artifact = project_root / ".pydex" / "artifacts" / "pyplexity.json"
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("{}", encoding="utf-8")
        return CommandExecution(
            name=command.name,
            argv=command.argv,
            display=command.display,
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr("pydex.initialize.service._run_command", fake_run)

    result = CliRunner().invoke(app, ["initialize", "apply", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "initialized"
    assert payload["next_ready_work_id"] == "work-020-build-cli-surface"
    snapshot = runtime.derive_current_views()
    assert snapshot.work.done_work_ids == ["work-010-initialize-project"]
    assert snapshot.work.next_ready_work_id == "work-020-build-cli-surface"
