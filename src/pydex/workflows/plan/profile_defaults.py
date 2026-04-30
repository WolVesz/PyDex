"""Profile-specific planning defaults and setup-reuse checks."""

from __future__ import annotations

from pydex.workflows.plan.models import PlanningProfile

PYTHON_ACCEPTED_DEFAULTS = [
    "Use `uv` with a repo-local `.venv/`.",
    "Keep tool configuration in `pyproject.toml` and runtime config in `config/*.yaml`.",
    "Use Pyright, pytest with greater-than-95-percent coverage, Ruff, `pip-audit`, and PyPlexity.",
    "Prefer Typer for CLIs and FastAPI for APIs.",
    "Keep raw parameterized SQL in `sql/*.sql` and avoid ORM defaults.",
]
PROFILE_PHILOSOPHY: dict[PlanningProfile, list[str]] = {
    "cli": [
        "Optimize for accurate code first.",
        "Prefer a small reusable Python CLI over a larger mixed-purpose repo.",
        "Keep the operator surface explicit and project-scoped.",
    ],
    "api": [
        "Optimize for accurate code first.",
        "Use FastAPI with explicit async design and typed boundaries.",
        "Keep operational concerns visible in config, logging, and validation.",
    ],
    "data": [
        "Optimize for accurate code first.",
        "Prefer explicit SQL and reproducible pipeline steps over hidden ORM behavior.",
        "Keep metrics, assumptions, and failure states inspectable.",
    ],
    "ml": [
        "Optimize for accurate code first.",
        "Prefer reproducible training and evaluation over fast but opaque iteration.",
        "Keep model, data, and evaluation boundaries explicit.",
    ],
}
_PROFILE_SETUP_MARKERS: dict[PlanningProfile, tuple[str, ...]] = {
    "cli": ("cli", "command", "typer", "operator surface"),
    "api": ("api", "fastapi", "service endpoint", "http"),
    "data": ("data", "sql", "pipeline", "upload"),
    "ml": ("ml", "model", "training", "inference", "evaluation"),
}


def assumed_final_output(profile: PlanningProfile) -> str:
    """Return the default final artifact shape for a planning profile."""

    if profile == "cli":
        return "A packaged Python CLI with tests, docs, and a passing local harness."
    if profile == "api":
        return "A FastAPI service with typed boundaries, tests, and a passing local harness."
    if profile == "data":
        return "A Python data workflow with explicit SQL, tests, and a passing local harness."
    return "A Python ML workflow with reproducible validation, tests, and a passing local harness."


def default_success_criteria(profile: PlanningProfile) -> list[str]:
    """Return default success criteria for one profile."""

    common = [
        "The requested Python behavior exists and matches the accepted output shape.",
        "The local harness passes: tests, pyright, ruff, pip-audit, and PyPlexity.",
        "README or relevant examples reflect the delivered behavior.",
    ]
    if profile == "api":
        common.insert(1, "The FastAPI and async design choices remain explicit and typed.")
    if profile == "data":
        common.insert(1, "The SQL and data-path behavior remain explicit and reproducible.")
    if profile == "ml":
        common.insert(1, "The evaluation or inference path is explicit and reproducible.")
    return common


def profile_imperatives(profile: PlanningProfile) -> list[str]:
    """Return default implementation imperatives for one profile."""

    imperatives = [
        "Keep the implementation Python-first.",
        "Preserve a strong local validation harness.",
        "Prefer explicit, maintainable behavior over implicit magic.",
    ]
    if profile == "cli":
        imperatives.append(
            "Use Typer for the CLI surface unless a stronger reason is recorded later."
        )
    if profile == "api":
        imperatives.append("Use FastAPI with explicit async design and typed boundaries.")
    if profile == "data":
        imperatives.append("Keep raw parameterized SQL in `sql/*.sql` and avoid ORM defaults.")
    if profile == "ml":
        imperatives.append("Prefer PyTorch and PyTorch Lightning for neural-net surfaces.")
    return imperatives


def profile_anti_goals(profile: PlanningProfile) -> list[str]:
    """Return default anti-goals for one profile."""

    anti_goals = [
        "Do not widen scope into unrelated product features.",
        "Do not sacrifice correctness for speed.",
    ]
    if profile == "cli":
        anti_goals.append("Do not replace the CLI surface with a web UI.")
    if profile == "api":
        anti_goals.append("Do not hide API behavior behind untyped or sync-only shortcuts.")
    if profile == "data":
        anti_goals.append("Do not introduce ORM-heavy abstractions for core query behavior.")
    if profile == "ml":
        anti_goals.append("Do not leave the evaluation boundary implicit.")
    return anti_goals


def profile_explicit_out_of_scope(profile: PlanningProfile) -> list[str]:
    """Return default explicit out-of-scope boundaries for one profile."""

    if profile == "cli":
        return ["FastAPI service surfaces", "Non-Python runtime dependencies"]
    if profile == "api":
        return ["Desktop GUI surfaces", "Non-Python runtime dependencies"]
    if profile == "data":
        return ["ORM-heavy application architecture", "Non-Python runtime dependencies"]
    return ["Non-Python runtime dependencies", "Unplanned deployment infrastructure"]


def followup_profile_setup_changed(
    current_intent: object,
    profile: PlanningProfile,
) -> bool:
    """Return whether the prior intent is too different to reuse setup evidence."""

    text = " ".join(
        str(value)
        for value in [
            getattr(current_intent, "target_outcome", None),
            getattr(current_intent, "desired_final_output", None),
            getattr(current_intent, "purpose", None),
            *getattr(current_intent, "primary_workflows", []),
            *getattr(current_intent, "architecture_assumptions", []),
        ]
        if value
    ).casefold()
    if not text:
        return False
    markers = _PROFILE_SETUP_MARKERS[profile]
    return not any(marker in text for marker in markers)
