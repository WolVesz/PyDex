"""CLI tests for project-local PyDex hooks."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.hooks.app import app
from pydex.hooks.models import HookPostToolUseReport

from .conftest import seed_notification_runtime


def test_install_json_materializes_hook_files(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The standalone hook CLI should install project-local hooks."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    result = CliRunner().invoke(app, ["install", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "installed"


def test_status_json_exits_nonzero_for_unmanaged_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when hooks.json exists without a manifest."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.parent.mkdir(parents=True, exist_ok=True)
    hooks_json_path.write_text("{}", encoding="utf-8")

    result = CliRunner().invoke(app, ["status", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"


def test_remove_json_exits_nonzero_for_modified_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should return a blocked JSON payload when hook ownership is dirty."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.write_text("manual edit\n", encoding="utf-8")

    result = runner.invoke(app, ["remove", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"


def test_post_tool_use_json_stays_zero_and_surfaces_notification_status(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The post-tool-use CLI should stay non-blocking while surfacing scan status."""

    seed_notification_runtime(notification_repo, blocked=True)
    monkeypatch.chdir(notification_repo)

    result = CliRunner().invoke(app, ["post-tool-use", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "observed"
    assert payload["notification_scan_status"] in {"emitted", "deduped_only", "clean", "blocked"}


def test_hook_cli_reports_startup_failures_cleanly(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI startup failures should render a clean nonzero error path."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    class BrokenService:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            return None

        def install(self, *, force: bool = False) -> object:
            del force
            raise ValueError("boom")

    hooks_app_module = importlib.import_module("pydex.hooks.app")
    monkeypatch.setattr(hooks_app_module, "HookService", BrokenService)

    result = CliRunner().invoke(app, ["install"])

    assert result.exit_code == 2
    assert "boom" in result.stderr


def test_hook_status_cli_reports_startup_failures_cleanly(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should route startup failures through the bounded CLI error path."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    hooks_app_module = importlib.import_module("pydex.hooks.app")

    class BrokenService:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            return None

        def status(self) -> object:
            raise ValueError("boom")

    monkeypatch.setattr(hooks_app_module, "HookService", BrokenService)

    result = CliRunner().invoke(app, ["status"])

    assert result.exit_code == 2
    assert "boom" in result.stderr


def test_post_tool_use_json_stays_observational_on_startup_failure(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-tool-use should downgrade startup failures to an observational report."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    hooks_app_module = importlib.import_module("pydex.hooks.app")

    class BrokenHookService:
        @classmethod
        def startup_failure_report(
            cls,
            *,
            start: Path | None,
            warning: str,
        ) -> HookPostToolUseReport:
            del cls, start
            return HookPostToolUseReport(
                status="observed",
                project_root=str(notification_repo),
                project_hook_root=str(notification_repo / ".codex" / "pydex" / "hooks"),
                notification_scan_status="blocked",
                emitted_count=0,
                deduped_count=0,
                warnings=[warning],
                notes=[],
            )

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise ValueError("boom")

    monkeypatch.setattr(hooks_app_module, "HookService", BrokenHookService)

    result = CliRunner().invoke(app, ["post-tool-use", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "observed"
    assert payload["notification_scan_status"] == "blocked"
    assert payload["warnings"] == ["boom"]
