"""Run the CLI-first core-runtime proof against a real external repository."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, cast

PYTHON_BASELINE = "3.14"
COMMAND_TIMEOUT_SECONDS = 15 * 60
MCP_PROBE_TIMEOUT_SECONDS = 60
TIMEOUT_RETURN_CODE = -124
PUBLIC_PROOF_SCHEMA_VERSION = 1


@dataclass(slots=True)
class CommandRecord:
    """Capture one command invocation in the proof transcript."""

    name: str
    argv: list[str]
    cwd: str
    returncode: int
    stdout: str
    stderr: str


@dataclass(slots=True)
class ProofResult:
    """Structured proof result emitted by the script."""

    scenario: str
    success: bool
    repo_root: str
    wheel_path: str | None
    failure_reason: str | None
    commands: list[CommandRecord]
    current_views: dict[str, Any]
    proof_notes: list[str]
    notes: list[str]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _system_py() -> str:
    return shutil.which("py") or "py"


def _system_python_command() -> list[str]:
    """Return a Python command prefix for the proof baseline."""

    current_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    if current_version == PYTHON_BASELINE:
        return [sys.executable]
    return [_system_py(), f"-{PYTHON_BASELINE}"]


def _run_command(
    name: str,
    argv: list[str],
    *,
    cwd: Path,
    commands: list[CommandRecord],
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        result = _timeout_result(name=name, argv=argv, exc=exc)
    commands.append(
        CommandRecord(
            name=name,
            argv=argv,
            cwd=str(cwd),
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )
    )
    return result


def _run_shell_command(
    name: str,
    command: str,
    *,
    cwd: Path,
    commands: list[CommandRecord],
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
            shell=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        result = _timeout_result(name=name, argv=[command], exc=exc)
    commands.append(
        CommandRecord(
            name=name,
            argv=[command],
            cwd=str(cwd),
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
        )
    )
    return result


def _consumer_command_env() -> dict[str, str]:
    """Return a scrubbed environment for external consumer-repo commands."""

    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith("PYDEX_"):
            env.pop(key, None)
    for key in (
        "VIRTUAL_ENV",
        "PYTHONHOME",
        "PYTHONPATH",
        "UV_PROJECT_ENVIRONMENT",
    ):
        env.pop(key, None)
    return env


def _write_seed_repo(repo_root: Path) -> None:
    repo_root.mkdir(parents=True, exist_ok=True)
    (repo_root / "pyproject.toml").write_text(
        (
            "[project]\n"
            'name = "sample_cli"\n'
            'version = "0.1.0"\n'
            'description = "Sample CLI app"\n'
            f'requires-python = ">={PYTHON_BASELINE}"\n'
            "dependencies = []\n\n"
            "[build-system]\n"
            'requires = ["hatchling"]\n'
            'build-backend = "hatchling.build"\n'
        ),
        encoding="utf-8",
    )
    (repo_root / ".python-version").write_text(f"{PYTHON_BASELINE}\n", encoding="utf-8")


def _safe_read_current_views(repo_root: Path) -> tuple[dict[str, Any], list[str]]:
    current_root = repo_root / ".pydex" / "current"
    payload: dict[str, Any] = {}
    notes: list[str] = []
    for name in ("current-intent", "current-plan", "current-work", "current-blockers"):
        path = current_root / f"{name}.json"
        if path.exists():
            try:
                payload[name] = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                notes.append(f"Could not parse {path.name}: {exc}")
    return payload, notes


def _build_wheel(repo_root: Path, commands: list[CommandRecord]) -> Path:
    wheelhouse = Path(tempfile.mkdtemp(prefix="pydex-wheelhouse-"))
    result = _run_command(
        "build_wheel",
        [
            *_system_python_command(),
            "-m",
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(wheelhouse),
        ],
        cwd=repo_root,
        commands=commands,
    )
    if result.returncode != 0:
        msg = "PyDex wheel build failed."
        raise RuntimeError(msg)
    wheels = sorted(wheelhouse.glob("pydex-*.whl"))
    if not wheels:
        msg = "No PyDex wheel was produced."
        raise RuntimeError(msg)
    return wheels[-1]


def _install_project_local_operator(
    repo_root: Path,
    wheel_path: Path,
    commands: list[CommandRecord],
) -> tuple[Path, Path]:
    operator_root = repo_root / ".pydex" / "operator"
    operator_root.mkdir(parents=True, exist_ok=True)
    create_venv = _run_command(
        "create_operator_venv",
        [*_system_python_command(), "-m", "venv", str(operator_root)],
        cwd=repo_root,
        commands=commands,
    )
    if create_venv.returncode != 0:
        msg = "Creating the project-local operator environment failed."
        raise RuntimeError(msg)
    operator_python = operator_root / "Scripts" / "python.exe"
    if not operator_python.exists():
        msg = "Project-local operator Python interpreter is missing after venv creation."
        raise RuntimeError(msg)
    result = _run_command(
        "install_project_local_operator",
        [str(operator_python), "-m", "pip", "install", str(wheel_path)],
        cwd=repo_root,
        commands=commands,
    )
    if result.returncode != 0:
        msg = "Installing the packaged PyDex wheel into the project-local operator env failed."
        raise RuntimeError(msg)
    operator_launcher = operator_root / "Scripts" / "pydex.exe"
    if not operator_launcher.exists():
        msg = "Project-local operator launcher is missing after wheel install."
        raise RuntimeError(msg)
    return operator_python, operator_launcher


def _append_cli_implementation(repo_root: Path) -> None:
    pyproject = repo_root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    if 'dependencies = []' not in text:
        msg = "Unexpected seed `pyproject.toml`; could not inject Typer dependency."
        raise RuntimeError(msg)
    text = text.replace(
        "dependencies = []",
        'dependencies = [\n  "typer>=0.19.0",\n]',
        1,
    )
    if "[project.scripts]" not in text:
        text += '\n[project.scripts]\nsample-cli = "sample_cli.cli:app"\n'
    pyproject.write_text(text, encoding="utf-8")

    package_root = repo_root / "src" / "sample_cli"
    package_root.mkdir(parents=True, exist_ok=True)
    (package_root / "__init__.py").write_text(
        '"""Sample CLI package used for the PyDex runtime proof."""\n',
        encoding="utf-8",
    )
    (package_root / "cli.py").write_text(
        (
            '"""Typer command surface for the proof CLI."""\n\n'
            "from __future__ import annotations\n\n"
            "import typer\n\n"
            "app = typer.Typer(help=\"Sample CLI used to prove the PyDex runtime.\")\n\n\n"
            "@app.callback()\n"
            "def main() -> None:\n"
            '    """Root command group for the sample CLI."""\n\n'
            "\n"
            "@app.command()\n"
            "def greet(\n"
            "    name: str = typer.Option(\"world\", \"--name\", help=\"Name to greet.\"),\n"
            ") -> None:\n"
            '    """Print a deterministic greeting."""\n\n'
            '    typer.echo(f\"Hello, {name}!\")\n\n\n'
            "if __name__ == \"__main__\":\n"
            "    app()\n"
        ),
        encoding="utf-8",
    )

    tests_root = repo_root / "tests"
    tests_root.mkdir(parents=True, exist_ok=True)
    (tests_root / "test_cli_behavior.py").write_text(
        (
            '"""Proof-level tests for the generated sample CLI."""\n\n'
            "from __future__ import annotations\n\n"
            "from typer.testing import CliRunner\n\n"
            "from sample_cli.cli import app\n\n"
            "RUNNER = CliRunner()\n\n\n"
            "def test_greet_default() -> None:\n"
            '    """The default greeting should be stable."""\n\n'
            "    result = RUNNER.invoke(app, [\"greet\"])\n"
            "    assert result.exit_code == 0\n"
            '    assert result.stdout.strip() == \"Hello, world!\"\n\n\n'
            "def test_greet_custom_name() -> None:\n"
            '    """The CLI should accept a custom name argument."""\n\n'
            "    result = RUNNER.invoke(app, [\"greet\", \"--name\", \"Codex\"])\n"
            "    assert result.exit_code == 0\n"
            '    assert result.stdout.strip() == \"Hello, Codex!\"\n'
        ),
        encoding="utf-8",
    )

    readme = repo_root / "README.md"
    readme_text = readme.read_text(encoding="utf-8")
    if "## Usage" not in readme_text:
        readme_text += (
            "\n## Usage\n\n"
            "```powershell\n"
            "uv run sample-cli greet --name Codex\n"
            "```\n"
        )
        readme.write_text(readme_text, encoding="utf-8")


def _run_bootstrap_commands(
    repo_root: Path,
    operator_launcher: Path,
    commands: list[CommandRecord],
) -> None:
    consumer_env = _consumer_command_env()
    draft_argv = [
        str(operator_launcher),
        "plan",
        "draft",
        "--request",
        "Build a Python CLI that prints a greeting from the command line.",
        "--profile",
        "cli",
        "--desired-final-output",
        "A packaged Typer CLI that prints a greeting.",
        "--purpose",
        "Operators need a repeatable local command.",
        "--success-criterion",
        "The CLI prints the configured greeting.",
        "--success-criterion",
        "The local harness passes before review.",
        "--target-user",
        "CLI operators",
        "--primary-workflow",
        "A CLI operator runs the greeting command and sees the configured greeting.",
        "--validation-expectation",
        "Focused CLI tests prove the greeting workflow and the baseline harness passes.",
        "--failure-mode",
        "Invalid CLI input returns clear recovery guidance without partial state changes.",
        "--architecture-assumption",
        "Keep the implementation Python-first with Typer and repo-local configuration.",
        "--autonomy-boundary",
        "Ask before adding product surfaces, services, or dependencies outside the CLI plan.",
        "--json",
    ]
    sequence = [
        ("git_init", ["git", "init"]),
        ("setup", [str(operator_launcher), "setup", "--json"]),
        ("plan_draft", draft_argv),
        ("initialize_inspect", [str(operator_launcher), "initialize", "inspect", "--json"]),
        ("initialize_apply", [str(operator_launcher), "initialize", "apply", "--json"]),
    ]
    for name, argv in sequence:
        result = _run_command(
            name,
            argv,
            cwd=repo_root,
            commands=commands,
            env=consumer_env,
        )
        if result.returncode != 0:
            msg = f"{name} failed."
            raise RuntimeError(msg)


def _run_full_cli_workflow(
    repo_root: Path,
    operator_python: Path,
    operator_launcher: Path,
    commands: list[CommandRecord],
) -> None:
    consumer_env = _consumer_command_env()
    status_result = _run_command(
        "status_after_initialize",
        [str(operator_launcher), "status", "--json"],
        cwd=repo_root,
        commands=commands,
        env=consumer_env,
    )
    if status_result.returncode != 0:
        msg = "The packaged project-local operator could not read status after initialize."
        raise RuntimeError(msg)
    status_payload = json.loads(status_result.stdout)
    if status_payload.get("next_ready_work_id") != "work-020-build-cli-surface":
        current = status_payload.get("next_ready_work_id")
        msg = (
            "Initialize did not advance the runtime to the CLI implementation packet. "
            f"Observed next_ready_work_id={current!r}."
        )
        raise RuntimeError(msg)

    _append_cli_implementation(repo_root)
    uv_command = _setup_uv_command(commands)
    sync_result = _run_command(
        "consumer_sync",
        [*uv_command, "sync"],
        cwd=repo_root,
        commands=commands,
        env=consumer_env,
    )
    if sync_result.returncode != 0:
        msg = "The consumer repo failed to sync after the CLI implementation landed."
        raise RuntimeError(msg)

    sequence = [
        (
            "launch_dry_run_status",
            [str(operator_launcher), "launch", "--dry-run", "--json", "status"],
        ),
        ("launch_status", [str(operator_launcher), "launch", "status"]),
        ("develop_inspect", [str(operator_launcher), "develop", "inspect", "--json"]),
        ("develop_start", [str(operator_launcher), "develop", "start", "--json"]),
        (
            "develop_validate",
            [str(operator_launcher), "develop", "validate", "--json"],
        ),
        (
            "develop_complete",
            [
                str(operator_launcher),
                "develop",
                "complete",
                "--summary",
                "Implemented the sample Typer CLI proof surface.",
                "--done-evidence",
                "Added Typer CLI implementation and tests.",
                "--json",
            ],
        ),
        ("review_inspect", [str(operator_launcher), "review", "inspect", "--json"]),
        ("review_prepare", [str(operator_launcher), "review", "prepare", "--json"]),
        ("review_run", [str(operator_launcher), "review", "run", "--json"]),
        ("resume_after_review", [str(operator_launcher), "resume", "--json"]),
    ]
    for name, argv in sequence:
        result = _run_command(
            name,
            argv,
            cwd=repo_root,
            commands=commands,
            env=consumer_env,
        )
        if result.returncode != 0:
            msg = f"{name} failed."
            raise RuntimeError(msg)
    _run_packaged_adjunct_surfaces(
        repo_root=repo_root,
        operator_python=operator_python,
        commands=commands,
        consumer_env=consumer_env,
    )


def _setup_uv_command(commands: list[CommandRecord]) -> list[str]:
    """Return the uv command reported by the setup step for the consumer repo."""

    for command in reversed(commands):
        if command.name != "setup":
            continue
        payload = _json_stdout_payload(command)
        if payload is None:
            break
        uv_command = payload.get("uv_command")
        if isinstance(uv_command, list):
            raw_uv_command = cast(list[object], uv_command)
            if all(isinstance(part, str) for part in raw_uv_command):
                return cast(list[str], raw_uv_command)
        break
    msg = "Setup did not report a runnable uv command."
    raise RuntimeError(msg)


def _run_packaged_adjunct_surfaces(
    *,
    repo_root: Path,
    operator_python: Path,
    commands: list[CommandRecord],
    consumer_env: dict[str, str],
) -> None:
    sequence = [
        ("hooks_install", [str(operator_python), "-m", "pydex.hooks", "install"]),
        ("mcp_install", [str(operator_python), "-m", "pydex.mcp", "install"]),
    ]
    for name, argv in sequence:
        result = _run_command(
            name,
            argv,
            cwd=repo_root,
            commands=commands,
            env=consumer_env,
        )
        if result.returncode != 0:
            msg = f"{name} failed."
            raise RuntimeError(msg)

    hooks_payload = json.loads(
        (repo_root / ".codex" / "pydex" / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )
    hook_command = hooks_payload["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    hook_result = _run_shell_command(
        "hooks_post_tool_use",
        hook_command,
        cwd=repo_root,
        commands=commands,
        env=consumer_env,
    )
    if hook_result.returncode != 0:
        msg = "The installed project-local hook command failed."
        raise RuntimeError(msg)

    servers_payload = json.loads(
        (repo_root / ".codex" / "pydex" / "mcp" / "servers.json").read_text(
            encoding="utf-8"
        )
    )
    mcp_servers = servers_payload["mcpServers"]
    _probe_mcp_server(
        "mcp_probe_memory_state",
        mcp_servers["memory-state"],
        commands=commands,
        env=consumer_env,
    )
    _probe_mcp_server(
        "mcp_probe_repo_intel",
        mcp_servers["repo-intel"],
        commands=commands,
        env=consumer_env,
    )


def _probe_mcp_server(
    name: str,
    server_payload: dict[str, Any],
    *,
    commands: list[CommandRecord],
    env: dict[str, str],
) -> None:
    argv = [str(server_payload["command"]), *server_payload["args"]]
    process = subprocess.Popen(
        argv,
        cwd=Path(str(server_payload["cwd"])),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    probe_input = (
        _framed_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            }
        )
        + _framed_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
                "params": {},
            }
        )
    )
    timed_out = False
    try:
        stdout, stderr = process.communicate(
            probe_input,
            timeout=MCP_PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        stdout, stderr = process.communicate()
        stderr = _append_timeout_message(
            stderr,
            name=name,
            timeout=MCP_PROBE_TIMEOUT_SECONDS,
        )
    commands.append(
        CommandRecord(
            name=name,
            argv=argv,
            cwd=str(server_payload["cwd"]),
            returncode=TIMEOUT_RETURN_CODE if timed_out else process.returncode,
            stdout=stdout,
            stderr=stderr,
        )
    )
    if timed_out:
        msg = f"{name} timed out after {MCP_PROBE_TIMEOUT_SECONDS} seconds."
        raise RuntimeError(msg)
    if process.returncode != 0:
        msg = f"{name} failed."
        raise RuntimeError(msg)
    responses = _parse_jsonrpc_responses(stdout)
    if len(responses) < 2 or "result" not in responses[0] or "result" not in responses[1]:
        msg = f"{name} did not return the expected JSON-RPC responses."
        raise RuntimeError(msg)


def _framed_jsonrpc_request(payload: dict[str, Any]) -> str:
    """Render one Content-Length framed JSON-RPC request."""

    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return f"Content-Length: {len(body.encode('utf-8'))}\r\n\r\n{body}"


def _parse_jsonrpc_responses(stdout: str) -> list[dict[str, Any]]:
    """Parse framed or legacy line-delimited JSON-RPC responses from stdout."""

    payload = stdout.encode("utf-8")
    cursor = 0
    responses: list[dict[str, Any]] = []
    while cursor < len(payload):
        while cursor < len(payload) and payload[cursor] in b" \t\r\n":
            cursor += 1
        if cursor >= len(payload):
            break
        if payload[cursor : cursor + len(b"Content-Length:")].lower() == b"content-length:":
            header_end, separator_length = _find_header_terminator(payload, cursor)
            if header_end is None:
                raise ValueError("Incomplete Content-Length frame in MCP probe output.")
            header_block = payload[cursor:header_end].decode("utf-8")
            content_length: int | None = None
            for line in header_block.splitlines():
                name, separator, value = line.partition(":")
                if separator and name.strip().lower() == "content-length":
                    content_length = int(value.strip())
                    break
            if content_length is None:
                raise ValueError("Missing Content-Length header in MCP probe output.")
            body_start = header_end + separator_length
            body_end = body_start + content_length
            if body_end > len(payload):
                raise ValueError("Incomplete JSON-RPC body in MCP probe output.")
            responses.append(json.loads(payload[body_start:body_end].decode("utf-8")))
            cursor = body_end
            continue
        line_end = payload.find(b"\n", cursor)
        if line_end == -1:
            line_end = len(payload)
        line = payload[cursor:line_end].decode("utf-8").strip()
        if line:
            responses.append(json.loads(line))
        cursor = line_end + 1
    return responses


def _find_header_terminator(payload: bytes, start: int) -> tuple[int | None, int]:
    """Return the header terminator offset and separator length for framed output."""

    header_end = payload.find(b"\r\n\r\n", start)
    if header_end != -1:
        return header_end, 4
    header_end = payload.find(b"\n\n", start)
    if header_end != -1:
        return header_end, 2
    return None, 0


def _timeout_result(
    *,
    name: str,
    argv: list[str],
    exc: subprocess.TimeoutExpired,
) -> subprocess.CompletedProcess[str]:
    """Return a completed-process-shaped timeout record for one proof command."""

    return subprocess.CompletedProcess(
        args=argv,
        returncode=TIMEOUT_RETURN_CODE,
        stdout=_coerce_timeout_stream(exc.stdout),
        stderr=_append_timeout_message(
            _coerce_timeout_stream(exc.stderr),
            name=name,
            timeout=exc.timeout,
        ),
    )


def _coerce_timeout_stream(value: bytes | str | None) -> str:
    """Return timeout-captured process output as text."""

    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _append_timeout_message(stderr: str, *, name: str, timeout: float | None) -> str:
    """Append a deterministic timeout marker to stderr text."""

    timeout_text = "unknown" if timeout is None else f"{timeout:g}"
    message = f"{name} timed out after {timeout_text} seconds."
    if stderr:
        return stderr.rstrip() + "\n" + message
    return message


def _run_blocked_review_probe(
    repo_root: Path,
    operator_launcher: Path,
    commands: list[CommandRecord],
) -> None:
    result = _run_command(
        "review_inspect_before_develop",
        [str(operator_launcher), "review", "inspect", "--json"],
        cwd=repo_root,
        commands=commands,
        env=_consumer_command_env(),
    )
    if result.returncode == 0:
        msg = "Review inspect unexpectedly succeeded before any review packet was ready."
        raise RuntimeError(msg)
    payload = json.loads(result.stdout)
    if payload.get("status") != "blocked":
        msg = "Review inspect did not return a blocked report."
        raise RuntimeError(msg)


def _make_temp_repo_root(scenario: str) -> Path:
    return Path(tempfile.gettempdir()) / f"pydex-proof-{scenario}-{uuid.uuid4()}"


def _run_scenario(scenario: str, repo_root: Path | None) -> ProofResult:
    commands: list[CommandRecord] = []
    notes: list[str] = []
    failure_reason: str | None = None
    wheel_path: Path | None = None
    proof_notes: list[str] = []
    consumer_root = repo_root or _make_temp_repo_root(scenario)
    repo_root_path = consumer_root.resolve()
    try:
        _write_seed_repo(repo_root_path)
        wheel_path = _build_wheel(_repo_root(), commands)
        operator_python, operator_launcher = _install_project_local_operator(
            repo_root_path,
            wheel_path,
            commands,
        )
        _run_bootstrap_commands(repo_root_path, operator_launcher, commands)
        if scenario == "blocked-review":
            _run_blocked_review_probe(repo_root_path, operator_launcher, commands)
        elif scenario == "full-cli":
            _run_full_cli_workflow(repo_root_path, operator_python, operator_launcher, commands)
            proof_notes = _proof_notes(repo_root_path, commands)
        else:
            msg = f"Unsupported scenario: {scenario}"
            raise RuntimeError(msg)
        success = True
    except Exception as exc:
        success = False
        failure_reason = str(exc)
        notes.append("The proof runner stops on the first unmet core-runtime gate.")

    current_views, current_view_notes = _safe_read_current_views(repo_root_path)
    notes.extend(current_view_notes)

    return ProofResult(
        scenario=scenario,
        success=success,
        repo_root=str(repo_root_path),
        wheel_path=str(wheel_path) if wheel_path is not None else None,
        failure_reason=failure_reason,
        commands=commands,
        current_views=current_views,
        proof_notes=proof_notes,
        notes=notes,
    )


def _proof_notes(repo_root: Path, commands: list[CommandRecord]) -> list[str]:
    """Build factual release-proof notes for the successful packaged workflow."""

    command_names = {entry.name for entry in commands}
    notes = [
        (
            "PyDex completed the project-scoped setup -> plan -> initialize -> "
            "develop -> review loop on a real external Python CLI repository "
            "through the packaged operator path."
        ),
        (
            "The packaged project-local operator under `.pydex/operator` stayed "
            "isolated from the managed application `.venv`, avoiding direct "
            "dependency on the consumer runtime environment."
        ),
        (
            "The proof exercised the packaged Windows launcher and the launch "
            "surface directly, which is stronger operator evidence than a "
            "skill-only workflow bound to the development repo context."
        ),
    ]
    if {"launch_dry_run_status", "launch_status"}.issubset(command_names):
        notes.append(
            "Launch planning and launch execution were both proven through the "
            "packaged operator surface, not just through direct Python-module "
            "invocation."
        )
    if {"hooks_install", "hooks_post_tool_use"}.issubset(command_names):
        notes.append(
            "The packaged operator also installed project-local hooks and executed the "
            "generated hook command successfully inside the consumer repo."
        )
    if {"mcp_install", "mcp_probe_memory_state", "mcp_probe_repo_intel"}.issubset(command_names):
        notes.append(
            "The packaged operator installed project-local MCP config and both generated "
            "stdio server commands completed a real JSON-RPC probe."
        )
    if (repo_root / ".pydex" / "review" / "latest-pass.json").exists():
        notes.append(
            "Durable review artifacts were produced inside the consumer repo, "
            "which demonstrates a self-contained runtime workflow instead of "
            "relying on external review state."
        )
    return notes


def public_proof_summary(result: ProofResult) -> dict[str, Any]:
    """Return the sanitized local proof summary."""

    return {
        "schema_version": PUBLIC_PROOF_SCHEMA_VERSION,
        "scenario": result.scenario,
        "success": result.success,
        "failure_reason": _safe_public_text(result.failure_reason),
        "commands": [public_command_summary(command) for command in result.commands],
        "setup_contracts": [
            _setup_contract_summary(payload)
            for payload in _json_reports_by_command(result.commands).get("setup", [])
        ],
        "workflow_statuses": _workflow_statuses(result.commands),
        "current_views": public_current_view_summary(result.current_views),
        "proof_notes": [_safe_public_text(note) for note in result.proof_notes],
        "notes": [_safe_public_text(note) for note in result.notes],
    }


def public_command_summary(command: CommandRecord) -> dict[str, object]:
    """Return command-level sanitized proof facts without argv, cwd, or raw streams."""

    return {
        "name": command.name,
        "returncode": command.returncode,
    }


def public_current_view_summary(current_views: dict[str, Any]) -> dict[str, object]:
    """Return stable current-view facts without repo-local paths."""

    current_work = _dict_value(current_views.get("current-work"))
    current_plan = _dict_value(current_views.get("current-plan"))
    current_blockers = _dict_value(current_views.get("current-blockers"))
    summary: dict[str, object] = {}
    if current_work:
        summary["work"] = {
            "next_ready_work_id": current_work.get("next_ready_work_id"),
            "active_work_ids": current_work.get("active_work_ids", []),
            "ready_work_ids": current_work.get("ready_work_ids", []),
            "blocked_work_ids": current_work.get("blocked_work_ids", []),
            "done_work_ids": current_work.get("done_work_ids", []),
        }
    if current_plan:
        summary["plan"] = {
            "plan_revision": current_plan.get("plan_revision"),
            "packet_order": current_plan.get("packet_order", []),
        }
    if current_blockers:
        summary["blockers"] = {
            "blocked_count": len(current_blockers.get("blockers", []))
            if isinstance(current_blockers.get("blockers"), list)
            else 0,
        }
    return summary


def write_json_payload(path: Path, payload: dict[str, Any]) -> None:
    """Write a JSON payload after creating its parent directory."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def reject_raw_output_path(path: Path) -> None:
    """Require raw transcript writes to stay under the ignored local proof directory."""

    docs_proofs = (_repo_root() / "docs" / "proofs").resolve()
    allowed_raw = (_repo_root() / ".pydex" / "proofs" / "raw").resolve()
    resolved = path.resolve()
    try:
        resolved.relative_to(docs_proofs)
    except ValueError:
        try:
            resolved.relative_to(allowed_raw)
        except ValueError:
            message = "--raw-output must be written under .pydex/proofs/raw/."
            raise ValueError(message) from None
        return
    message = "--raw-output must not be written under docs/proofs; use .pydex/proofs/raw/."
    raise ValueError(message)


def _json_reports_by_command(commands: list[CommandRecord]) -> dict[str, list[dict[str, Any]]]:
    reports: dict[str, list[dict[str, Any]]] = {}
    for command in commands:
        payload = _json_stdout_payload(command)
        if payload is None:
            continue
        reports.setdefault(command.name, []).append(payload)
    return reports


def _workflow_statuses(commands: list[CommandRecord]) -> dict[str, dict[str, object]]:
    statuses: dict[str, dict[str, object]] = {}
    for command in commands:
        payload = _json_stdout_payload(command)
        if payload is None:
            continue
        statuses[command.name] = _workflow_report_summary(payload)
    return statuses


def _workflow_report_summary(payload: dict[str, Any]) -> dict[str, object]:
    summary: dict[str, object] = {}
    for key in (
        "status",
        "profile",
        "work_id",
        "packet_status",
        "validation_state",
        "next_ready_work_id",
        "toolchain_status",
    ):
        if key in payload:
            summary[key] = payload[key]
    blocked_reasons = payload.get("blocked_reasons")
    if isinstance(blocked_reasons, list):
        summary["blocked_reasons"] = [
            _safe_public_text(str(item))
            for item in cast(list[object], blocked_reasons)
        ]
    validation_results = payload.get("validation_results")
    if isinstance(validation_results, list):
        summary["validation_results"] = [
            _validation_result_summary(cast(dict[str, Any], item))
            for item in cast(list[object], validation_results)
            if isinstance(item, dict)
        ]
    toolchain_results = payload.get("toolchain_results")
    if isinstance(toolchain_results, list):
        summary["toolchain_results"] = [
            _command_result_summary(cast(dict[str, Any], item))
            for item in cast(list[object], toolchain_results)
            if isinstance(item, dict)
        ]
    return summary


def _setup_contract_summary(payload: dict[str, Any]) -> dict[str, object]:
    actions = payload.get("toolchain_actions")
    blocked_reasons = payload.get("blocked_reasons")
    return {
        "status": payload.get("status"),
        "toolchain_status": payload.get("toolchain_status"),
        "uv_command_present": bool(payload.get("uv_command")),
        "blocked_reasons": [
            _safe_public_text(str(reason))
            for reason in cast(list[object], blocked_reasons)
        ]
        if isinstance(blocked_reasons, list)
        else [],
        "toolchain_actions": [
            _command_result_summary(cast(dict[str, Any], action))
            for action in cast(list[object], actions)
            if isinstance(action, dict)
        ]
        if isinstance(actions, list)
        else [],
    }


def _validation_result_summary(payload: dict[str, Any]) -> dict[str, object]:
    return {
        "name": payload.get("name"),
        "display": _safe_public_text(str(payload.get("display", ""))),
        "returncode": payload.get("returncode"),
    }


def _command_result_summary(payload: dict[str, Any]) -> dict[str, object]:
    return {
        "name": payload.get("name"),
        "display": _safe_public_text(str(payload.get("display", ""))),
        "returncode": payload.get("returncode"),
    }


def _json_stdout_payload(command: CommandRecord) -> dict[str, Any] | None:
    try:
        payload: object = json.loads(command.stdout)
    except json.JSONDecodeError:
        return None
    return cast(dict[str, Any], payload) if isinstance(payload, dict) else None


def _dict_value(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _safe_public_text(value: str | None) -> str | None:
    """Redact path-like local details from sanitized proof text."""

    if value is None:
        return None
    text = re.sub(r"[A-Za-z]:[\\/][^\"'\r\n]+", "<local-path>", value)
    unc_pattern = (
        r"(?<![:\\\w])" + re.escape("\\\\") + r"(?!\.\.)[^\\/\s\"']+" + r"[\\/][^\"'\r\n]+"
    )
    text = re.sub(unc_pattern, "<local-path>", text)
    text = re.sub(
        r"(?<![\w.])/(?:tmp|var|home|Users|mnt|opt)/[^\"'\r\n]+",
        "<local-path>",
        text,
    )
    return text


def _emit_stdout(text: str) -> None:
    """Write proof output to stdout without using `print()`."""

    sys.stdout.write(text + "\n")


def main() -> int:
    """Run the requested core-runtime proof scenario and emit its transcript."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=("full-cli", "blocked-review"),
        default="full-cli",
        help="Proof scenario to execute.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Optional existing temp repo root to use for the proof run.",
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

    result = _run_scenario(args.scenario, args.repo_root)
    raw_payload = asdict(result)
    summary = public_proof_summary(result)
    payload = json.dumps(summary, indent=2)
    if args.output is not None:
        write_json_payload(args.output, summary)
    if args.raw_output is not None:
        reject_raw_output_path(args.raw_output)
        write_json_payload(args.raw_output, raw_payload)
    if args.json:
        _emit_stdout(payload)
    else:
        _emit_stdout(f"scenario={result.scenario}")
        _emit_stdout(f"success={result.success}")
        _emit_stdout(f"repo_root={result.repo_root}")
        if result.failure_reason:
            _emit_stdout(f"failure_reason={result.failure_reason}")
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
