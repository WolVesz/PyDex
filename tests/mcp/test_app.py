"""CLI tests for the standalone PyDex MCP surface."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.mcp.app import app


def test_install_status_and_remove_json(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The standalone CLI should install, report, and remove project-local MCP config."""

    monkeypatch.chdir(mcp_repo)
    runner = CliRunner()

    install = runner.invoke(app, ["install", "--json"])
    status = runner.invoke(app, ["status", "--json"])
    remove = runner.invoke(app, ["remove", "--json"])

    assert install.exit_code == 0
    assert json.loads(install.stdout)["status"] == "installed"
    assert status.exit_code == 0
    assert json.loads(status.stdout)["status"] == "present"
    assert remove.exit_code == 0
    assert json.loads(remove.stdout)["status"] == "removed"


def test_inspect_blocks_unknown_server(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inspect should return blocked JSON for an unknown server id."""

    monkeypatch.chdir(mcp_repo)

    result = CliRunner().invoke(app, ["inspect", "--server", "missing", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"


def test_status_json_exits_nonzero_for_unmanaged_servers_file(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should surface blocked JSON when an unmanaged servers file exists."""

    monkeypatch.chdir(mcp_repo)
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    servers_path.parent.mkdir(parents=True, exist_ok=True)
    servers_path.write_text("{}", encoding="utf-8")

    result = CliRunner().invoke(app, ["status", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "blocked"


def test_remove_json_exits_nonzero_for_unmanaged_servers_file(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should block when project-local servers config exists without MCP ownership."""

    monkeypatch.chdir(mcp_repo)
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    servers_path.parent.mkdir(parents=True, exist_ok=True)
    servers_path.write_text("{}", encoding="utf-8")

    result = CliRunner().invoke(app, ["remove", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "blocked"


def test_status_json_exits_nonzero_for_undecodable_manifest(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should return blocked JSON when the manifest bytes cannot be decoded."""

    monkeypatch.chdir(mcp_repo)
    manifest_path = mcp_repo / ".pydex" / "mcp" / "install-state.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_bytes(b"\xff\xfe\x00")

    result = CliRunner().invoke(app, ["status", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "blocked"


def test_remove_json_exits_nonzero_for_modified_owned_file(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should surface blocked JSON when the owned servers file is dirty."""

    monkeypatch.chdir(mcp_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install", "--json"]).exit_code == 0
    servers_path = mcp_repo / ".codex" / "pydex" / "mcp" / "servers.json"
    servers_path.write_text("manual edit\n", encoding="utf-8")

    result = runner.invoke(app, ["remove", "--json"])

    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "blocked"


def test_serve_passes_explicit_project_root(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The serve CLI should pass the explicit project root through to the server runner."""

    mcp_app_module = importlib.import_module("pydex.mcp.app")
    captured: dict[str, object] = {}

    def fake_run_stdio_server(
        server_id: str,
        *,
        start: Path | None = None,
        **_kwargs: object,
    ) -> None:
        captured["server_id"] = server_id
        captured["start"] = start

    monkeypatch.setattr(mcp_app_module, "run_stdio_server", fake_run_stdio_server)

    result = CliRunner().invoke(
        app,
        ["serve", "--server", "memory-state", "--project-root", str(mcp_repo)],
    )

    assert result.exit_code == 0
    assert captured == {"server_id": "memory-state", "start": mcp_repo}


def test_serve_reports_runner_failure(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serve should route runner failures through the bounded CLI error path."""

    mcp_app_module = importlib.import_module("pydex.mcp.app")

    def fake_run_stdio_server(*_args: object, **_kwargs: object) -> None:
        raise ValueError("boom")

    monkeypatch.setattr(mcp_app_module, "run_stdio_server", fake_run_stdio_server)

    result = CliRunner().invoke(
        app,
        ["serve", "--server", "memory-state", "--project-root", str(mcp_repo)],
    )

    assert result.exit_code == 2
    assert "boom" in result.stderr


def test_serve_help_describes_framed_stdio_transport() -> None:
    """Serve help should describe the current framed stdio transport contract."""

    result = CliRunner().invoke(app, ["serve", "--help"])

    assert result.exit_code == 0
    assert "Content-Length framed JSON-RPC" in result.stdout
    assert "stdio." in result.stdout
    assert "newline-delimited JSON-RPC stdio" not in result.stdout


def test_status_reports_startup_failures_cleanly(
    mcp_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI startup failures should route through the bounded error path."""

    monkeypatch.chdir(mcp_repo)
    mcp_app_module = importlib.import_module("pydex.mcp.app")

    class BrokenService:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            return None

        def status(self) -> object:
            raise ValueError("boom")

    monkeypatch.setattr(mcp_app_module, "MCPService", BrokenService)

    result = CliRunner().invoke(app, ["status"])

    assert result.exit_code == 2
    assert "boom" in result.stderr


def test_main_calls_typer_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    """The module main helper should invoke the Typer app."""

    mcp_app_module = importlib.import_module("pydex.mcp.app")
    captured: dict[str, bool] = {}

    def fake_app() -> None:
        captured["called"] = True

    monkeypatch.setattr(mcp_app_module, "app", fake_app)

    mcp_app_module.main()

    assert captured["called"] is True
