"""Entrypoint tests for PyDex merge supervision."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import runpy
from types import SimpleNamespace

import click
import pytest
from typer.testing import CliRunner

import pydex.integration as integration_package
from pydex.integration import IntegrationService
from pydex.integration import app as integration_app_module
from pydex.integration.models import IntegrationPlanReport


def test_integration_package_exports_service_lazily() -> None:
    """The integration package should expose the service lazily."""

    assert IntegrationService is not None


def test_integration_package_getattr_and_main_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The integration package should lazy-load its service and run the module entrypoint."""

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    monkeypatch.setattr("pydex.integration.app.main", fake_main)

    assert integration_package.IntegrationService is IntegrationService
    runpy.run_module("pydex.integration.__main__", run_name="__main__")

    assert captured["called"] is True
    with pytest.raises(AttributeError):
        _ = integration_package.not_a_real_symbol


def test_integration_app_emit_report_validates_renderable_contract() -> None:
    """The CLI emitter should reject non-renderable report payloads."""

    with pytest.raises(ValueError):
        integration_app_module._emit_report(object(), json_output=False)


def test_integration_app_inspect_and_plan_exit_nonzero_on_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocked inspect and plan reports should translate into nonzero Typer exits."""

    blocked_report = IntegrationPlanReport(
        status="blocked",
        project_root="C:/repo",
        runtime_owner_root="C:/repo",
        blocked_reasons=["blocked"],
    )
    monkeypatch.setattr(
        integration_app_module,
        "IntegrationService",
        lambda: SimpleNamespace(
            inspect_current_integration=lambda: blocked_report,
            plan_current_integration=lambda: blocked_report,
        ),
    )

    with pytest.raises(click.exceptions.Exit):
        integration_app_module.integration_inspect(json_output=True)
    with pytest.raises(click.exceptions.Exit):
        integration_app_module.integration_plan(json_output=True)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (OSError("generic startup failure"), "generic startup failure"),
        (FileNotFoundError("git missing"), "git missing"),
        (PermissionError("git access denied"), "git access denied"),
    ],
)
def test_integration_app_translates_startup_failures_to_blocked_json(
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
    message: str,
) -> None:
    """Standalone CLI startup failures should render clean blocked JSON."""

    class BrokenService:
        def __init__(self) -> None:
            raise error

    monkeypatch.setattr(integration_app_module, "IntegrationService", BrokenService)

    result = CliRunner().invoke(integration_app_module.app, ["inspect", "--json"])

    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "blocked"
    assert payload["command"] == "inspect"
    assert payload["blocked_reasons"] == [message]
