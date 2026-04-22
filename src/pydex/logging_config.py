"""Logging helpers for PyDex."""

from __future__ import annotations

import importlib
import json
import logging
import logging.config
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import yaml

from pydex.paths import logging_config_path


class JsonFormatter(logging.Formatter):
    """Format log records as compact JSON for production-oriented output."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as a JSON object."""

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        correlation_id = getattr(record, "correlation_id", None)
        if correlation_id is not None:
            payload["correlation_id"] = correlation_id
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, sort_keys=True)


def load_logging_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load the project logging configuration from YAML."""

    resolved_path = config_path or logging_config_path()
    try:
        with resolved_path.open("r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        message = f"Logging config at {resolved_path} is not valid YAML."
        raise ValueError(message) from exc
    if not isinstance(loaded, dict):
        message = f"Logging config at {resolved_path} must deserialize to a mapping."
        raise ValueError(message)
    return cast(dict[str, Any], loaded)


def _selected_handler_name(profile: str | None = None) -> str:
    """Return the active handler name for the requested logging profile."""

    resolved_profile = (profile or os.getenv("PYDEX_LOGGING_PROFILE", "dev")).strip().lower()
    if resolved_profile in {"prod", "production", "json"}:
        return "console_json"
    return "console"


def _apply_selected_handler(config: dict[str, Any], handler_name: str) -> None:
    """Point the root and PyDex loggers at the selected handler."""

    handlers = cast(dict[str, Any], config.get("handlers", {}))
    if handler_name not in handlers:
        message = f"Logging config does not define handler {handler_name!r}."
        raise ValueError(message)

    root = cast(dict[str, Any], config.get("root", {}))
    root["handlers"] = [handler_name]

    loggers = cast(dict[str, Any], config.get("loggers", {}))
    pydex_logger = loggers.get("pydex")
    if isinstance(pydex_logger, dict):
        pydex_logger["handlers"] = [handler_name]


def _has_selected_handler(config: dict[str, Any], handler_name: str) -> bool:
    """Return whether the selected handler exists in the loaded config."""

    handlers = cast(dict[str, Any], config.get("handlers", {}))
    return handler_name in handlers


def _normalize_formatter_factories(config: dict[str, Any]) -> None:
    """Rewrite unavailable formatter factories to the packaged PyDex formatter."""

    formatters = cast(dict[str, Any], config.get("formatters", {}))
    for formatter_config in cast(list[object], list(formatters.values())):
        if not isinstance(formatter_config, dict):
            continue
        formatter_mapping = cast(dict[str, Any], formatter_config)
        factory = cast(object, formatter_mapping.get("()"))
        if not isinstance(factory, str):
            continue
        if _formatter_target_available(factory):
            continue
        formatter_mapping["()"] = "pydex.logging_config.JsonFormatter"


def _formatter_target_available(target: str) -> bool:
    """Return whether a dotted formatter target can be imported."""

    module_name, _, attribute_name = target.rpartition(".")
    if not module_name or not attribute_name:
        return False
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        return False
    return hasattr(module, attribute_name)


def configure_logging(config_path: Path | None = None) -> dict[str, Any]:
    """Load and apply the project logging configuration."""

    config = load_logging_config(config_path)
    _normalize_formatter_factories(config)
    handler_name = _selected_handler_name()
    if not _has_selected_handler(config, handler_name):
        return config
    _apply_selected_handler(config, handler_name)
    logging.config.dictConfig(config)
    return config
