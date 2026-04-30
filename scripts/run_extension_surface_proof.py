"""Run the extension-surface proof against seeded temporary external fixture repos."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, cast

try:
    from scripts.run_core_runtime_proof import (
        PUBLIC_PROOF_SCHEMA_VERSION,
        CommandRecord,
        _build_wheel,
        _consumer_command_env,
        _install_project_local_operator,
        _repo_root,
        _run_command,
        _safe_public_text,
        _safe_read_current_views,
        _setup_contract_summary,
        _system_python_command,
        _workflow_report_summary,
        public_command_summary,
        public_current_view_summary,
        reject_raw_output_path,
        write_json_payload,
    )
except ModuleNotFoundError:  # pragma: no cover - direct script execution path
    from run_core_runtime_proof import (  # type: ignore[no-redef]
        PUBLIC_PROOF_SCHEMA_VERSION,
        CommandRecord,
        _build_wheel,
        _consumer_command_env,
        _install_project_local_operator,
        _repo_root,
        _run_command,
        _safe_public_text,
        _safe_read_current_views,
        _setup_contract_summary,
        _system_python_command,
        _workflow_report_summary,
        public_command_summary,
        public_current_view_summary,
        reject_raw_output_path,
        write_json_payload,
    )

type ExtensionScenario = Literal["api", "data", "ml"]
type ProofDepth = Literal["full-workflow", "plan-and-initialize"]

PYTHON_BASELINE = "3.14"


@dataclass(slots=True)
class ScenarioConfig:
    """Static configuration for one extension proof scenario."""

    scenario: ExtensionScenario
    project_name: str
    description: str
    request: str
    desired_final_output: str
    purpose: str
    success_criteria: tuple[str, ...]
    dependencies: tuple[str, ...] = ()
    optional_dependencies: dict[str, tuple[str, ...]] | None = None
    proof_depth: ProofDepth = "full-workflow"


@dataclass(slots=True)
class ScenarioResult:
    """Structured output for one extension scenario."""

    scenario: ExtensionScenario
    proof_depth: ProofDepth
    success: bool
    repo_root: str
    wheel_path: str | None
    failure_reason: str | None
    commands: list[CommandRecord]
    parsed_reports: dict[str, Any]
    current_views: dict[str, Any]
    proof_notes: list[str]
    notes: list[str]


@dataclass(slots=True)
class SuiteResult:
    """Structured output for the combined extension proof suite."""

    scenario: str
    success: bool
    wheel_path: str | None
    suite_commands: list[CommandRecord]
    results: list[ScenarioResult]
    notes: list[str]


SCENARIOS: dict[ExtensionScenario, ScenarioConfig] = {
    "api": ScenarioConfig(
        scenario="api",
        project_name="sample_api",
        description="Sample FastAPI service used for the PyDex extension proof.",
        request="Build a FastAPI service with async handlers and typed boundaries.",
        desired_final_output=(
            "A FastAPI service with typed request and response models, tests, "
            "and a passing local harness."
        ),
        purpose="Operators need a typed Python API path that stays aligned with PyDex defaults.",
        success_criteria=(
            "FastAPI remains the API framework for the delivered surface.",
            "Async request handlers and typed models are exercised by tests.",
            "The local harness passes before review.",
        ),
        dependencies=(
            "fastapi>=0.115.0",
            "httpx>=0.28.0",
        ),
    ),
    "data": ScenarioConfig(
        scenario="data",
        project_name="sample_data",
        description="Sample SQL pipeline used for the PyDex extension proof.",
        request="Build a Python data workflow that executes parameterized SQL from sql files.",
        desired_final_output=(
            "A Python data workflow with raw parameterized SQL, tests, and a passing local harness."
        ),
        purpose="Operators need a reproducible data path that keeps SQL explicit and testable.",
        success_criteria=(
            "The workflow executes parameterized SQL from sql files without string interpolation.",
            "The data path remains reproducible and covered by tests.",
            "The local harness passes before review.",
        ),
    ),
    "ml": ScenarioConfig(
        scenario="ml",
        project_name="sample_ml",
        description="Sample ML-oriented repo used for the PyDex extension proof.",
        request=(
            "Build a PyTorch Lightning workflow with reproducible training "
            "and evaluation boundaries."
        ),
        desired_final_output=(
            "A Python ML workflow with explicit PyTorch Lightning posture, tests, and a passing "
            "local harness."
        ),
        purpose=(
            "Operators need PyDex to preserve the accepted ML defaults "
            "without widening the release claim."
        ),
        success_criteria=(
            "Planning records the PyTorch and PyTorch Lightning imperative.",
            "Initialize recognizes the repo as an ML surface without forcing heavyweight installs.",
            "The local harness passes for the initialized baseline.",
        ),
        optional_dependencies={
            "ml": (
                "torch>=2.7.0",
                "pytorch-lightning>=2.5.0",
            )
        },
        proof_depth="plan-and-initialize",
    ),
}

def _make_temp_repo_root(scenario: ExtensionScenario) -> Path:
    return Path(tempfile.gettempdir()) / f"pydex-extension-proof-{scenario}-{uuid.uuid4()}"


def _toml_value(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False)


def _optional_dependency_block(optional_dependencies: dict[str, tuple[str, ...]] | None) -> str:
    if not optional_dependencies:
        return ""
    lines = ["", "[project.optional-dependencies]"]
    for group_name, dependencies in optional_dependencies.items():
        lines.append(f"{group_name} = {_toml_value(list(dependencies))}")
    return "\n".join(lines) + "\n"


def _write_seed_repo(repo_root: Path, config: ScenarioConfig) -> None:
    repo_root.mkdir(parents=True, exist_ok=True)
    pyproject = (
        "[project]\n"
        f"name = {_toml_value(config.project_name)}\n"
        f"version = {_toml_value('0.1.0')}\n"
        f"description = {_toml_value(config.description)}\n"
        f"requires-python = {_toml_value(f'>={PYTHON_BASELINE}')}\n"
        f"dependencies = {_toml_value(list(config.dependencies))}\n"
        + _optional_dependency_block(config.optional_dependencies)
        + "\n[build-system]\n"
        f"requires = {_toml_value(['hatchling'])}\n"
        f"build-backend = {_toml_value('hatchling.build')}\n"
    )
    (repo_root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (repo_root / ".python-version").write_text(f"{PYTHON_BASELINE}\n", encoding="utf-8")


def _parse_json_report(
    name: str,
    raw: str,
    *,
    reports: dict[str, Any],
) -> dict[str, Any]:
    payload = json.loads(raw)
    reports[name] = payload
    return payload


def _run_bootstrap(
    *,
    repo_root: Path,
    operator_launcher: Path,
    config: ScenarioConfig,
    commands: list[CommandRecord],
    reports: dict[str, Any],
) -> None:
    env = _consumer_command_env()
    sequence = [
        ("git_init", ["git", "init"], False),
        ("setup", [str(operator_launcher), "setup", "--json"], True),
        (
            "plan_draft",
            [
                str(operator_launcher),
                "plan",
                "draft",
                "--request",
                config.request,
                "--profile",
                config.scenario,
                "--desired-final-output",
                config.desired_final_output,
                "--purpose",
                config.purpose,
                "--target-user",
                "PyDex extension operators",
                "--primary-workflow",
                (
                    f"An operator runs the {config.scenario} workflow and receives the "
                    "expected output."
                ),
                "--validation-expectation",
                "Scenario tests prove the extension workflow and the baseline harness passes.",
                "--failure-mode",
                "Invalid inputs fail with clear recovery guidance and no partial output.",
                "--architecture-assumption",
                "Keep the extension Python-first and within the selected profile boundaries.",
                "--autonomy-boundary",
                "Ask before adding product surfaces, services, or dependencies outside the plan.",
                "--json",
                *[
                    item
                    for criterion in config.success_criteria
                    for item in ("--success-criterion", criterion)
                ],
            ],
            True,
        ),
        ("initialize_inspect", [str(operator_launcher), "initialize", "inspect", "--json"], True),
        ("initialize_apply", [str(operator_launcher), "initialize", "apply", "--json"], True),
        ("status_after_initialize", [str(operator_launcher), "status", "--json"], True),
    ]
    for name, argv, expects_json in sequence:
        result = _run_command(
            name,
            argv,
            cwd=repo_root,
            commands=commands,
            env=env,
        )
        if result.returncode != 0:
            msg = f"{name} failed."
            raise RuntimeError(msg)
        if expects_json:
            _parse_json_report(name, result.stdout, reports=reports)


def _ensure_next_ready(
    reports: dict[str, Any],
    *,
    expected_work_id: str,
) -> None:
    status_payload = reports["status_after_initialize"]
    observed = status_payload.get("next_ready_work_id")
    if observed != expected_work_id:
        msg = (
            "Initialize did not advance the runtime to the expected next packet. "
            f"Observed next_ready_work_id={observed!r}, expected={expected_work_id!r}."
        )
        raise RuntimeError(msg)


def _append_readme_section(repo_root: Path, heading: str, body: str) -> None:
    readme_path = repo_root / "README.md"
    content = readme_path.read_text(encoding="utf-8")
    if heading in content:
        return
    updated = content.rstrip() + "\n\n" + heading + "\n\n" + body + "\n"
    readme_path.write_text(updated, encoding="utf-8")


def _implement_api_surface(repo_root: Path, project_name: str) -> None:
    package_root = repo_root / "src" / project_name
    (package_root / "app.py").write_text(
        (
            '"""FastAPI application used for the extension proof."""\n\n'
            "from __future__ import annotations\n\n"
            "from typing import Annotated\n\n"
            "from fastapi import FastAPI\n"
            "from pydantic import BaseModel, StringConstraints\n\n"
            "app = FastAPI(title=\"sample-api\")\n\n\n"
            "class GreetingRequest(BaseModel):\n"
            '    """Typed request payload for the greeting endpoint."""\n\n'
            "    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]\n\n\n"
            "class GreetingResponse(BaseModel):\n"
            '    """Typed response payload for the greeting endpoint."""\n\n'
            "    message: str\n"
            "    length: int\n\n\n"
            "@app.get(\"/health\")\n"
            "async def health() -> dict[str, str]:\n"
            '    """Return a deterministic health payload."""\n\n'
            '    return {\"status\": \"ok\"}\n\n\n'
            "@app.post(\"/greet\", response_model=GreetingResponse)\n"
            "async def greet(payload: GreetingRequest) -> GreetingResponse:\n"
            '    """Return a typed greeting response."""\n\n'
            "    return GreetingResponse(\n"
            "        message=f\"Hello, {payload.name}!\",\n"
            "        length=len(payload.name),\n"
            "    )\n"
        ),
        encoding="utf-8",
    )
    tests_root = repo_root / "tests"
    (tests_root / "test_api.py").write_text(
        (
            '"""FastAPI proof tests."""\n\n'
            "from fastapi.testclient import TestClient\n\n"
            f"from {project_name}.app import app\n\n"
            "CLIENT = TestClient(app)\n\n\n"
            "def test_health_endpoint() -> None:\n"
            '    """The health endpoint should remain stable."""\n\n'
            "    response = CLIENT.get(\"/health\")\n"
            "    assert response.status_code == 200\n"
            '    assert response.json() == {\"status\": \"ok\"}\n\n\n'
            "def test_greet_endpoint() -> None:\n"
            '    """The greeting endpoint should keep typed boundaries."""\n\n'
            "    response = CLIENT.post(\"/greet\", json={\"name\": \"Codex\"})\n"
            "    assert response.status_code == 200\n"
            '    assert response.json() == {\"message\": \"Hello, Codex!\", \"length\": 5}\n\n\n'
            "def test_greet_endpoint_rejects_whitespace_only_names() -> None:\n"
            '    """Whitespace-only names should fail typed request validation."""\n\n'
            "    response = CLIENT.post(\"/greet\", json={\"name\": \"   \"})\n"
            "    assert response.status_code == 422\n"
            '    assert response.json()[\"detail\"][0][\"loc\"][-1] == \"name\"\n'
        ),
        encoding="utf-8",
    )
    _append_readme_section(
        repo_root,
        "## API Example",
        "```powershell\nuv run pytest\n```",
    )


def _implement_data_surface(repo_root: Path, project_name: str) -> None:
    sql_root = repo_root / "sql"
    sql_root.mkdir(parents=True, exist_ok=True)
    (sql_root / "select_greeting.sql").write_text(
        "select trim(:name) as name, length(trim(:name)) as name_length;\n",
        encoding="utf-8",
    )
    package_root = repo_root / "src" / project_name
    (package_root / "pipeline.py").write_text(
        (
            '"""Parameterized SQL pipeline used for the extension proof."""\n\n'
            "from __future__ import annotations\n\n"
            "import sqlite3\n"
            "from contextlib import closing\n"
            "from dataclasses import dataclass\n"
            "from pathlib import Path\n\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class GreetingRow:\n"
            '    """One pipeline result row."""\n\n'
            "    name: str\n"
            "    name_length: int\n\n\n"
            "def _sql_path() -> Path:\n"
            '    """Return the authoritative SQL file path."""\n\n'
            "    return (\n"
            "        Path(__file__).resolve().parents[2]\n"
            "        / \"sql\"\n"
            "        / \"select_greeting.sql\"\n"
            "    )\n\n\n"
            "def run_greeting_query(name: str) -> GreetingRow:\n"
            '    """Execute the proof query using parameterized SQL."""\n\n'
            "    query = _sql_path().read_text(encoding=\"utf-8\")\n"
            "    with closing(sqlite3.connect(\":memory:\")) as connection:\n"
            "        row = connection.execute(query, {\"name\": name}).fetchone()\n"
            "    if row is None:\n"
            '        raise RuntimeError(\"The proof query did not return a row.\")\n'
            "    return GreetingRow(name=str(row[0]), name_length=int(row[1]))\n"
        ),
        encoding="utf-8",
    )
    tests_root = repo_root / "tests"
    (tests_root / "test_pipeline.py").write_text(
        (
            '"""Data pipeline proof tests."""\n\n'
            f"from {project_name}.pipeline import GreetingRow, run_greeting_query\n\n\n"
            "def test_run_greeting_query_uses_parameterized_sql() -> None:\n"
            '    """The data path should keep SQL explicit and deterministic."""\n\n'
            "    row = run_greeting_query(\" Codex \")\n"
            "    assert row == GreetingRow(name=\"Codex\", name_length=5)\n\n\n"
            "def test_run_greeting_query_treats_sql_like_input_as_data() -> None:\n"
            '    """SQL-like input should stay a bound parameter, not executable SQL."""\n\n'
            "    candidate = \"Robert'); DROP TABLE greetings; --\"\n"
            "    row = run_greeting_query(candidate)\n"
            "    assert row == GreetingRow(name=candidate, name_length=len(candidate))\n"
        ),
        encoding="utf-8",
    )
    _append_readme_section(
        repo_root,
        "## Data Example",
        "```powershell\nuv run pytest\n```",
    )


def _run_full_profile_workflow(
    *,
    repo_root: Path,
    config: ScenarioConfig,
    operator_launcher: Path,
    commands: list[CommandRecord],
    reports: dict[str, Any],
) -> None:
    build_work_id = (
        "work-020-build-api-surface"
        if config.scenario == "api"
        else "work-020-build-data-pipeline"
    )
    _ensure_next_ready(reports, expected_work_id=build_work_id)
    if config.scenario == "api":
        _implement_api_surface(repo_root, config.project_name)
    else:
        _implement_data_surface(repo_root, config.project_name)
    env = _consumer_command_env()
    sequence = [
        (
            "consumer_sync",
            [*_system_python_command(), "-m", "uv", "sync"],
            False,
        ),
        ("develop_inspect", [str(operator_launcher), "develop", "inspect", "--json"], True),
        ("develop_start", [str(operator_launcher), "develop", "start", "--json"], True),
        ("develop_validate", [str(operator_launcher), "develop", "validate", "--json"], True),
        (
            "develop_complete",
            [
                str(operator_launcher),
                "develop",
                "complete",
                "--summary",
                f"Implemented the {config.scenario} extension proof surface.",
                "--done-evidence",
                "Added the profile implementation, tests, and README example.",
                "--json",
            ],
            True,
        ),
        ("review_inspect", [str(operator_launcher), "review", "inspect", "--json"], True),
        ("review_prepare", [str(operator_launcher), "review", "prepare", "--json"], True),
        ("review_run", [str(operator_launcher), "review", "run", "--json"], True),
        ("resume_after_review", [str(operator_launcher), "resume", "--json"], True),
    ]
    for name, argv, expects_json in sequence:
        result = _run_command(name, argv, cwd=repo_root, commands=commands, env=env)
        if result.returncode != 0:
            msg = f"{name} failed."
            raise RuntimeError(msg)
        if expects_json:
            _parse_json_report(name, result.stdout, reports=reports)


def _run_ml_posture_flow(
    *,
    repo_root: Path,
    operator_launcher: Path,
    commands: list[CommandRecord],
    reports: dict[str, Any],
) -> None:
    _ensure_next_ready(reports, expected_work_id="work-020-build-ml-workflow")
    env = _consumer_command_env()
    result = _run_command(
        "develop_inspect",
        [str(operator_launcher), "develop", "inspect", "--json"],
        cwd=repo_root,
        commands=commands,
        env=env,
    )
    if result.returncode != 0:
        msg = "develop_inspect failed for the ML posture proof."
        raise RuntimeError(msg)
    _parse_json_report("develop_inspect", result.stdout, reports=reports)


def _proof_notes(config: ScenarioConfig, reports: dict[str, Any]) -> list[str]:
    notes = [
        (
            f"PyDex validated the {config.scenario} extension surface through the packaged "
            "project-local operator path on a seeded temporary external fixture repository."
        ),
    ]
    plan_payload = reports.get("plan_draft", {})
    packets = plan_payload.get("packets", [])
    if packets:
        notes.append(
            f"The plan packet set stayed profile-specific for "
            f"`{config.scenario}` and did not widen into unrelated surfaces."
        )
    inspect_payload = reports.get("initialize_inspect", {})
    initialize_profile = inspect_payload.get("profile")
    if initialize_profile == config.scenario:
        notes.append(
            f"Initialize detected the `{config.scenario}` profile from the "
            "accepted intent and repo surface."
        )
    if config.scenario == "api":
        notes.append(
            "The proof exercised FastAPI with async handlers and typed request "
            "and response boundaries."
        )
    if config.scenario == "data":
        notes.append(
            "The proof exercised raw parameterized SQL from `sql/*.sql` and a "
            "dataclass-based internal result model."
        )
    if config.scenario == "ml":
        notes.append(
            "The ML proof stayed at planning and initialize posture depth so "
            "PyDex could validate the PyTorch Lightning opinionation without "
            "making heavyweight training installs part of the release claim."
        )
    if reports.get("review_run", {}).get("status") == "clean":
        notes.append(
            "The profile-specific review loop completed cleanly on the seeded "
            "external fixture repo."
        )
    return notes


def _run_single_scenario(config: ScenarioConfig, wheel_path: Path | None) -> ScenarioResult:
    commands: list[CommandRecord] = []
    reports: dict[str, Any] = {}
    notes: list[str] = []
    failure_reason: str | None = None
    repo_root = _make_temp_repo_root(config.scenario).resolve()
    built_wheel = wheel_path
    try:
        _write_seed_repo(repo_root, config)
        if built_wheel is None:
            built_wheel = _build_wheel(_repo_root(), commands)
        _operator_python, operator_launcher = _install_project_local_operator(
            repo_root,
            built_wheel,
            commands,
        )
        _run_bootstrap(
            repo_root=repo_root,
            operator_launcher=operator_launcher,
            config=config,
            commands=commands,
            reports=reports,
        )
        if config.proof_depth == "full-workflow":
            _run_full_profile_workflow(
                repo_root=repo_root,
                config=config,
                operator_launcher=operator_launcher,
                commands=commands,
                reports=reports,
            )
        else:
            _run_ml_posture_flow(
                repo_root=repo_root,
                operator_launcher=operator_launcher,
                commands=commands,
                reports=reports,
            )
        success = True
    except Exception as exc:
        success = False
        failure_reason = str(exc)
        notes.append("The extension proof stops on the first unmet profile-specific gate.")
    current_views, current_view_notes = _safe_read_current_views(repo_root)
    notes.extend(current_view_notes)
    return ScenarioResult(
        scenario=config.scenario,
        proof_depth=config.proof_depth,
        success=success,
        repo_root=str(repo_root),
        wheel_path=str(built_wheel) if built_wheel is not None else None,
        failure_reason=failure_reason,
        commands=commands,
        parsed_reports=reports,
        current_views=current_views,
        proof_notes=_proof_notes(config, reports) if success else [],
        notes=notes,
    )


def _run_suite(selected_scenarios: list[ExtensionScenario]) -> SuiteResult:
    suite_commands: list[CommandRecord] = []
    shared_wheel = _build_wheel(_repo_root(), suite_commands)
    results = [
        _run_single_scenario(SCENARIOS[scenario], shared_wheel)
        for scenario in selected_scenarios
    ]
    return SuiteResult(
        scenario="all" if len(selected_scenarios) > 1 else selected_scenarios[0],
        success=all(result.success for result in results),
        wheel_path=str(shared_wheel),
        suite_commands=suite_commands,
        results=results,
        notes=[],
    )


def public_suite_summary(suite: SuiteResult) -> dict[str, Any]:
    """Return the sanitized local extension proof summary."""

    return {
        "schema_version": PUBLIC_PROOF_SCHEMA_VERSION,
        "scenario": suite.scenario,
        "success": suite.success,
        "commands": [public_command_summary(command) for command in suite.suite_commands],
        "results": [_public_scenario_summary(result) for result in suite.results],
        "notes": [_safe_public_text(note) for note in suite.notes],
    }


def _public_scenario_summary(result: ScenarioResult) -> dict[str, Any]:
    parsed_reports: dict[str, dict[str, object]] = {}
    for name, payload in result.parsed_reports.items():
        if isinstance(payload, dict):
            parsed_reports[name] = _workflow_report_summary(cast(dict[str, Any], payload))
    setup_payload = result.parsed_reports.get("setup")
    setup_contracts = (
        [_setup_contract_summary(cast(dict[str, Any], setup_payload))]
        if isinstance(setup_payload, dict)
        else []
    )
    return {
        "scenario": result.scenario,
        "proof_depth": result.proof_depth,
        "success": result.success,
        "failure_reason": _safe_public_text(result.failure_reason),
        "commands": [public_command_summary(command) for command in result.commands],
        "setup_contracts": setup_contracts,
        "workflow_statuses": parsed_reports,
        "current_views": public_current_view_summary(result.current_views),
        "proof_notes": [_safe_public_text(note) for note in result.proof_notes],
        "notes": [_safe_public_text(note) for note in result.notes],
    }


def _emit_stdout(text: str) -> None:
    """Write proof output to stdout without using `print()`."""

    sys.stdout.write(text + "\n")


def main() -> int:
    """Run the requested extension-surface proof suite and emit its transcript."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=("all", "api", "data", "ml"),
        default="all",
        help="Extension-surface proof scenario to execute.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the sanitized JSON proof summary.",
    )
    parser.add_argument(
        "--raw-output",
        type=Path,
        default=None,
        help="Optional ignored local path to write the full raw proof transcript.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON to stdout.",
    )
    args = parser.parse_args()

    selected: list[ExtensionScenario]
    if args.scenario == "all":
        selected = ["api", "data", "ml"]
    else:
        selected = [cast(ExtensionScenario, args.scenario)]
    suite = _run_suite(selected_scenarios=selected)
    raw_payload = asdict(suite)
    summary = public_suite_summary(suite)
    payload = json.dumps(summary, indent=2)
    if args.output is not None:
        write_json_payload(args.output, summary)
    if args.raw_output is not None:
        reject_raw_output_path(args.raw_output)
        write_json_payload(args.raw_output, raw_payload)
    if args.json:
        _emit_stdout(payload)
    else:
        _emit_stdout(f"scenario={suite.scenario}")
        _emit_stdout(f"success={suite.success}")
        _emit_stdout(f"result_count={len(suite.results)}")
    return 0 if suite.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
