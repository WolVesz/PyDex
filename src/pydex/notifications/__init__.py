"""Standalone best-effort notification surface for PyDex."""

from pydex.notifications.app import app, main
from pydex.notifications.service import NotificationService

__all__ = ["NotificationService", "app", "main"]
