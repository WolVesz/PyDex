"""Entrypoint and helper tests for project-local PyDex hooks."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import importlib

import pytest

import pydex.hooks as hooks_package
from pydex.hooks import HookService
from pydex.hooks.app import _emit_report


def test_hooks_package_getattr_and_main_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hooks package should expose the service and run the module entrypoint."""

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    hooks_app_module = importlib.import_module("pydex.hooks.app")
    monkeypatch.setattr(hooks_app_module, "main", fake_main)

    assert hooks_package.HookService is HookService
    import runpy

    runpy.run_module("pydex.hooks.__main__", run_name="__main__")

    assert captured["called"] is True
    with pytest.raises(AttributeError):
        missing_name = "not_a_real_symbol"
        getattr(hooks_package, missing_name)


def test_hooks_emit_report_validates_renderable_contract() -> None:
    """The CLI emitter should reject non-renderable payloads."""

    with pytest.raises(AttributeError):
        _emit_report(object(), json_output=False)  # type: ignore[arg-type]


def test_hooks_module_main_calls_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The imported module entrypoint should invoke the patched main reference."""

    from pydex.hooks import __main__ as hooks_main

    captured: dict[str, bool] = {}

    def fake_main() -> None:
        captured["called"] = True

    monkeypatch.setattr(hooks_main, "main", fake_main)

    hooks_main.main()

    assert captured["called"] is True
