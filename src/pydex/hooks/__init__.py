"""Standalone project-local hook surface for PyDex."""

from pydex.hooks.app import app, main
from pydex.hooks.service import HookService

__all__ = ["HookService", "app", "main"]
