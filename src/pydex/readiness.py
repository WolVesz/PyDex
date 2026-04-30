"""Shared readiness-claim helpers for planning, develop, and review gates."""

from __future__ import annotations

import os
import shlex
from typing import Protocol

READINESS_CLAIM_MARKERS = (
    "user qa ready",
    "ready for user qa",
    "qa ready",
    "qa-ready",
    "ready for qa",
    "production ready",
    "production-ready",
    "production-grade",
    "release ready",
    "release-ready",
    "ready for release",
    "product ready",
    "product-ready",
    "business ready",
    "business-grade",
    "customer ready",
    "customer-ready",
    "guided ux",
)


class IntentAmbiguityView(Protocol):
    """Minimal accepted-intent fields needed by runtime ambiguity gates."""

    readiness_posture: str | None
    material_open_questions: list[str]
    material_open_questions_recorded: bool


def readiness_claimed(text: str) -> bool:
    """Return whether text claims QA, product, business, or production readiness."""

    lowered = text.casefold()
    return any(marker in lowered for marker in READINESS_CLAIM_MARKERS)


def intent_ambiguity_blockers(intent: IntentAmbiguityView) -> list[str]:
    """Return blockers for unresolved material ambiguity in accepted intent."""

    blockers: list[str] = []
    if intent.readiness_posture not in {"ready", "needs_clarification", "prototype_only"}:
        blockers.append(
            "Accepted plan is missing a valid readiness posture; rerun planning before "
            "non-prototype execution."
        )
        return blockers
    if intent.readiness_posture == "needs_clarification":
        blockers.append(
            "Accepted plan has unresolved material ambiguity; run planning clarification "
            "before non-prototype execution."
        )
    if (
        not intent.material_open_questions_recorded
        and intent.readiness_posture != "prototype_only"
    ):
        blockers.append(
            "Accepted plan is missing material ambiguity tracking; rerun planning before "
            "non-prototype execution."
        )
    if intent.material_open_questions and intent.readiness_posture != "prototype_only":
        blockers.extend(
            f"Material planning question is unresolved: {question}"
            for question in intent.material_open_questions
        )
    return blockers


def command_matches_requirement(required: str, display: str) -> bool:
    """Return whether an executed display satisfies a mapped command requirement."""

    if required == display:
        return True
    required_parts = _split_command_for_match(required)
    display_parts = _split_command_for_match(display)
    if not required_parts or len(required_parts) > len(display_parts):
        return False
    for start in range(0, len(display_parts) - len(required_parts) + 1):
        if display_parts[start : start + len(required_parts)] == required_parts:
            return True
    return False


def _split_command_for_match(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return [part for part in command.split() if part]
