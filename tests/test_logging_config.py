"""Logging configuration tests for the PyDex package foundation."""

from __future__ import annotations

import json
import logging
import logging.config
from pathlib import Path
from typing import Any

import pytest

from pydex.logging_config import JsonFormatter, configure_logging, load_logging_config


def test_load_logging_config_reads_mapping(tmp_path: Path) -> None:
    """The logging loader should return the YAML mapping."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text(
        "version: 1\n"
        "root:\n"
        "  level: INFO\n"
        "  handlers: []\n"
        "handlers:\n"
        "  console:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: dev_console\n"
        "    stream: ext://sys.stdout\n",
        encoding="utf-8",
    )

    loaded = load_logging_config(config_path)

    assert loaded["version"] == 1
    assert loaded["root"]["level"] == "INFO"


def test_load_logging_config_rejects_non_mapping(tmp_path: Path) -> None:
    """The logging loader should reject YAML that is not a mapping."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text("- not-a-mapping\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_logging_config(config_path)


def test_load_logging_config_rejects_malformed_yaml(tmp_path: Path) -> None:
    """Malformed logging YAML should surface the stable ValueError contract."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text("version: [\n", encoding="utf-8")

    with pytest.raises(ValueError, match="not valid YAML"):
        load_logging_config(config_path)


def test_configure_logging_applies_loaded_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The logging configurator should forward the loaded mapping to dictConfig."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text(
        "version: 1\n"
        "root:\n"
        "  level: INFO\n"
        "  handlers: [console]\n"
        "handlers:\n"
        "  console:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: dev_console\n"
        "    stream: ext://sys.stdout\n",
        encoding="utf-8",
    )
    captured: dict[str, Any] = {}

    def fake_dict_config(config: dict[str, Any]) -> None:
        captured.update(config)

    monkeypatch.setattr(logging.config, "dictConfig", fake_dict_config)

    applied = configure_logging(config_path)

    assert applied["version"] == 1
    assert captured["root"]["level"] == "INFO"
    assert captured["root"]["handlers"] == ["console"]


def test_configure_logging_uses_json_handlers_for_prod(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The logging configurator should switch to JSON handlers for production mode."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text(
        "version: 1\n"
        "root:\n"
        "  level: INFO\n"
        "  handlers: [console]\n"
        "loggers:\n"
        "  pydex:\n"
        "    level: INFO\n"
        "    handlers: [console]\n"
        "handlers:\n"
        "  console:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: dev_console\n"
        "    stream: ext://sys.stdout\n"
        "  console_json:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: json\n"
        "    stream: ext://sys.stdout\n",
        encoding="utf-8",
    )
    captured: dict[str, Any] = {}

    def fake_dict_config(config: dict[str, Any]) -> None:
        captured.update(config)

    monkeypatch.setattr(logging.config, "dictConfig", fake_dict_config)
    monkeypatch.setenv("PYDEX_LOGGING_PROFILE", "prod")

    configure_logging(config_path)

    assert captured["root"]["handlers"] == ["console_json"]
    assert captured["loggers"]["pydex"]["handlers"] == ["console_json"]


def test_configure_logging_rewrites_unavailable_project_formatter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project-local formatter references should fall back to the packaged formatter."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text(
        "version: 1\n"
        "formatters:\n"
        "  json:\n"
        "    (): sample_cli.logging_config.JsonFormatter\n"
        "handlers:\n"
        "  console:\n"
        "    class: logging.StreamHandler\n"
        "    level: INFO\n"
        "    formatter: json\n"
        "    stream: ext://sys.stdout\n"
        "root:\n"
        "  level: INFO\n"
        "  handlers: [console]\n",
        encoding="utf-8",
    )
    captured: dict[str, Any] = {}

    def fake_dict_config(config: dict[str, Any]) -> None:
        captured.update(config)

    monkeypatch.setattr(logging.config, "dictConfig", fake_dict_config)

    configure_logging(config_path)

    assert captured["formatters"]["json"]["()"] == "pydex.logging_config.JsonFormatter"


def test_configure_logging_skips_incomplete_bootstrap_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bootstrap-safe configs should not block the CLI before initialize can normalize them."""

    config_path = tmp_path / "logging.yaml"
    config_path.write_text("version: 1\n", encoding="utf-8")
    called = False

    def fake_dict_config(config: dict[str, Any]) -> None:
        del config
        nonlocal called
        called = True

    monkeypatch.setattr(logging.config, "dictConfig", fake_dict_config)

    applied = configure_logging(config_path)

    assert applied["version"] == 1
    assert called is False


def test_json_formatter_emits_json_payload() -> None:
    """The JSON formatter should serialize stable structured output."""

    formatter = JsonFormatter()
    logger = logging.getLogger("pydex.tests")
    record = logger.makeRecord(
        name="pydex.tests",
        level=logging.INFO,
        fn=__file__,
        lno=1,
        msg="hello",
        args=(),
        exc_info=None,
        extra={"correlation_id": "corr-123"},
    )

    formatted = formatter.format(record)
    payload = json.loads(formatted)

    assert payload["logger"] == "pydex.tests"
    assert payload["message"] == "hello"
    assert payload["correlation_id"] == "corr-123"
