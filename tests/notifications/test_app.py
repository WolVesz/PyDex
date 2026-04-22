"""CLI tests for PyDex notifications."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.notifications.app import app

from .conftest import seed_notification_runtime


def test_emit_json_downgrades_malformed_detail_json_to_warning(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed detail JSON should not block emit or delivery logging."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    result = CliRunner().invoke(
        app,
        [
            "emit",
            "--event",
            "custom",
            "--summary",
            "Session ended cleanly.",
            "--detail-json",
            "{bad json}",
            "--json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "emitted"
    assert payload["warnings"]


def test_scan_json_surfaces_detected_events(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The standalone CLI should expose scan results in JSON mode."""

    seed_notification_runtime(
        notification_repo,
        blocked=True,
        open_question=True,
        review_clean=True,
        merge_conflict=True,
    )
    monkeypatch.chdir(notification_repo)

    result = CliRunner().invoke(app, ["scan", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "emitted"
    assert payload["detected_count"] == 4


def test_scan_json_exits_nonzero_on_blocked_runtime(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked scan results should translate into a nonzero CLI exit."""

    seed_notification_runtime(notification_repo, review_clean=True)
    monkeypatch.chdir(notification_repo)
    review_history_path = notification_repo / ".pydex" / "review" / "pass-history.jsonl"
    review_history_path.write_text("{bad json}\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["scan", "--json"])

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"


def test_history_json_fails_closed_on_malformed_history(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed durable notification history should produce a clean blocked exit."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    history_path = notification_repo / ".pydex" / "notifications" / "history.jsonl"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text("{bad json}\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["history", "--json"])

    assert result.exit_code == 2
    assert "Invalid JSON" in result.stderr


def test_history_json_returns_recent_entries(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """History should return recent entries through the standalone CLI."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    runner = CliRunner()
    assert runner.invoke(
        app,
        ["emit", "--event", "custom", "--summary", "Hello"],
    ).exit_code == 0

    result = runner.invoke(app, ["history", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert len(payload["entries"]) == 1


def test_scan_cli_reports_startup_failures_cleanly(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan should route notification startup failures through the bounded CLI error path."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    notifications_app_module = importlib.import_module("pydex.notifications.app")

    def broken_service(*_args: object, **_kwargs: object) -> object:
        raise ValueError("boom")

    monkeypatch.setattr(
        notifications_app_module,
        "NotificationService",
        broken_service,
    )

    result = CliRunner().invoke(app, ["scan"])

    assert result.exit_code == 2
    assert "boom" in result.stderr
