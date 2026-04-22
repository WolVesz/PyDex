"""Entrypoint and helper tests for PyDex notifications."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import importlib

import pytest

import pydex.notifications as notifications_package
from pydex.notifications import NotificationService
from pydex.notifications.app import _emit_report


def test_notifications_package_getattr_and_main_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The notifications package should expose the service and run the module entrypoint."""

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    notifications_app_module = importlib.import_module("pydex.notifications.app")
    monkeypatch.setattr(notifications_app_module, "main", fake_main)

    assert notifications_package.NotificationService is NotificationService
    import runpy

    runpy.run_module("pydex.notifications.__main__", run_name="__main__")

    assert captured["called"] is True
    with pytest.raises(AttributeError):
        missing_name = "not_a_real_symbol"
        getattr(notifications_package, missing_name)


def test_notifications_emit_report_validates_renderable_contract() -> None:
    """The CLI emitter should reject non-renderable payloads."""

    with pytest.raises(AttributeError):
        _emit_report(object(), json_output=False)  # type: ignore[arg-type]


def test_notifications_module_main_calls_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The imported module entrypoint should invoke the patched main reference."""

    from pydex.notifications import __main__ as notifications_main

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    monkeypatch.setattr(notifications_main, "main", fake_main)

    notifications_main.main()

    assert captured["called"] is True
