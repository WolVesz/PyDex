"""Planning helpers for readiness contracts and follow-up setup detection."""

from __future__ import annotations

from pydex.models.state import (
    AcceptanceEvidenceSpec,
    ProductSurface,
    ReadinessContract,
    UserJourneySpec,
)
from pydex.workflows.plan.models import PlanningProfile, PlanningRequest

_SETUP_ACTION_PHRASES = (
    "change setup",
    "setup change",
    "setup changed",
    "update setup",
    "modify setup",
    "redo setup",
    "rerun setup",
    "re-run setup",
    "reinitialize",
    "re-initialize",
)
_SETUP_CHANGE_PHRASES = (
    "add dependency",
    "add dependencies",
    "change dependency",
    "change dependencies",
    "install dependency",
    "install dependencies",
    "update dependency",
    "update dependencies",
    "upgrade dependency",
    "upgrade dependencies",
    "add package",
    "change package",
    "install package",
    "update package",
    "upgrade package",
    "change config",
    "change configuration",
    "config file",
    "configuration file",
    "runtime config",
    "runtime configuration",
    "environment setup",
    "setup environment",
    "update environment",
    "toolchain",
    "pyproject",
    "scaffold",
)
_SURFACE_BY_PROFILE: dict[PlanningProfile, ProductSurface] = {
    "cli": "cli",
    "api": "api",
    "data": "data",
    "ml": "ml",
}


def followup_setup_change_requested(request: PlanningRequest) -> bool:
    """Return whether a follow-up request asks to revisit setup-level inputs."""

    text_parts = [
        request.request,
        request.problem_statement or "",
        request.target_outcome or "",
        request.desired_final_output or "",
        request.purpose or "",
        request.user_goal or "",
        request.quality_bar or "",
        *request.imperatives,
        *request.success_criteria,
        *request.scope_constraints,
    ]
    text = " ".join(text_parts).casefold()
    return (
        any(phrase in text for phrase in _SETUP_ACTION_PHRASES)
        or any(phrase in text for phrase in _SETUP_CHANGE_PHRASES)
        or "python version" in text
        or ".python-version" in text
        or "uv.lock" in text
    )


def qa_readiness_contract(
    *,
    profile: PlanningProfile,
    baseline_validation: list[str],
) -> ReadinessContract:
    """Return a prototype-scoped review-readiness contract for generated packets."""

    surface = _SURFACE_BY_PROFILE[profile]
    failure_modes = [
        "Validation failures must block review handoff with actionable output.",
    ]
    evidence_requirements = [
        AcceptanceEvidenceSpec(
            evidence_id="harness-green",
            requirement="The full local harness passes for the packet scope.",
            validation_commands=baseline_validation,
            artifact_paths=[],
        ),
        AcceptanceEvidenceSpec(
            evidence_id="operator-docs",
            requirement="Operator-facing docs or examples explain the delivered behavior.",
            validation_commands=[],
            artifact_paths=["README.md", "examples/**", "docs/**"],
        ),
    ]
    if profile == "data":
        failure_modes.append(
            "Invalid input files or upload-like data paths must be validated and recoverable."
        )
        evidence_requirements.append(
            AcceptanceEvidenceSpec(
                evidence_id="data-recovery",
                requirement="Invalid data input recovery behavior is validated and explained.",
                validation_commands=[],
                artifact_paths=["README.md", "examples/**", "docs/**"],
            )
        )
    return ReadinessContract(
        production_tier="prototype",
        product_surfaces=[surface],
        target_users=["Project operator", "Reviewer"],
        journeys=[
            UserJourneySpec(
                journey_id=f"{profile}-review-handoff",
                actor="Project operator",
                goal="Review the delivered workflow before formal QA promotion.",
                steps=[
                    "Run the packet validation harness.",
                    "Inspect the updated README or example for the delivered workflow.",
                    "Confirm failures produce actionable blocker output.",
                ],
                expected_outcome=(
                    "The packet is ready for explicit review, but is not labeled QA-ready "
                    "without project-specific journey proof."
                ),
                evidence_refs=["harness-green"],
            )
        ],
        evidence_requirements=evidence_requirements,
        failure_modes=failure_modes,
        notes=[
            "Generated review-hardening packets stay prototype-scoped. Promote them to "
            "qa_ready only after project-specific browser, API, data, or ML journey proof "
            "is mapped; PyDex does not provide a browser driver dependency."
        ],
    )
