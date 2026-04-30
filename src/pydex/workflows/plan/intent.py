"""Intent-question and confidence helpers for the PyDex planning workflow."""

from __future__ import annotations

from pydex.workflows.plan.models import IntentContract, PlanningRequest, PlanQuestion


def blocking_questions(
    intent: IntentContract,
    questions: list[PlanQuestion],
) -> list[PlanQuestion]:
    """Return material questions that must stop non-prototype execution."""

    if intent.readiness_posture == "prototype_only":
        return []
    return [question for question in questions if question.blocks_execution]


def high_value_questions(request: PlanningRequest) -> list[PlanQuestion]:
    """Return material clarification questions for one planning request."""

    questions: list[PlanQuestion] = []
    if not request.target_users:
        questions.append(
            PlanQuestion(
                field_name="target_users",
                priority=1,
                question=(
                    "Who are the target users or operators, and whose workflow determines "
                    "whether the result is acceptable?"
                ),
                reason=(
                    "A production-grade plan needs named users so implementation and QA do "
                    "not optimize for the wrong experience."
                ),
                category="users",
            )
        )
    if not request.primary_workflows:
        questions.append(
            PlanQuestion(
                field_name="primary_workflows",
                priority=1,
                question=(
                    "What primary user workflows must work end to end, including the start "
                    "state, action, and expected outcome?"
                ),
                reason=(
                    "PyDex cannot claim one-shot readiness without observable journeys that "
                    "implementation and QA can prove."
                ),
                category="workflow",
            )
        )
    if request.desired_final_output is None:
        questions.append(
            PlanQuestion(
                field_name="desired_final_output",
                priority=2,
                question=(
                    "What exact final artifact should this produce: a packaged CLI, API service, "
                    "data pipeline, ML workflow, or another concrete deliverable?"
                ),
                reason="The plan cannot be judged later without a clear output shape.",
                category="intent",
            )
        )
    if not request.success_criteria:
        questions.append(
            PlanQuestion(
                field_name="success_criteria",
                priority=2,
                question=(
                    "What concrete acceptance criteria will prove the work is done and "
                    "acceptable?"
                ),
                reason=(
                    "A plan needs explicit success criteria before it can lock durable packets."
                ),
                category="acceptance",
            )
        )
    if not request.validation_expectations:
        questions.append(
            PlanQuestion(
                field_name="validation_expectations",
                priority=3,
                question=(
                    "What validation evidence should prove each important workflow or "
                    "acceptance criterion?"
                ),
                reason=(
                    "Generic passing checks are not enough when acceptance depends on user "
                    "workflows or product readiness."
                ),
                category="validation",
            )
        )
    if not request.failure_modes:
        questions.append(
            PlanQuestion(
                field_name="failure_modes",
                priority=3,
                question=(
                    "What edge cases, failure modes, and recovery behavior must be handled "
                    "before this can be called ready?"
                ),
                reason=(
                    "Late discovery of bad-input, error, or recovery behavior often changes "
                    "implementation and QA scope."
                ),
                category="failure_recovery",
            )
        )
    if request.purpose is None:
        questions.append(
            PlanQuestion(
                field_name="purpose",
                priority=4,
                question="Why does this work matter operationally or for the user?",
                reason="Delivery order and tradeoffs depend on the underlying reason for the work.",
                category="intent",
            )
        )
    if not request.architecture_assumptions:
        questions.append(
            PlanQuestion(
                field_name="architecture_assumptions",
                priority=4,
                question=(
                    "What architecture, integration, dependency, data, or design boundaries "
                    "must the implementer preserve?"
                ),
                reason=(
                    "Architecture ambiguity can make two reasonable implementations diverge "
                    "materially."
                ),
                category="architecture",
            )
        )
    if not request.autonomy_boundaries:
        questions.append(
            PlanQuestion(
                field_name="autonomy_boundaries",
                priority=5,
                question=(
                    "What decisions may the agent make independently, and what decisions "
                    "must come back to the user before implementation continues?"
                ),
                reason=(
                    "One-shot execution needs explicit autonomy limits so material choices "
                    "are not guessed."
                ),
                category="autonomy",
            )
        )
    return sorted(questions, key=lambda question: (question.priority, question.field_name))


def intent_confidence(
    *,
    target_outcome: str,
    desired_final_output: str | None,
    purpose: str | None,
    success_criteria: list[str],
    target_users: list[str],
    primary_workflows: list[str],
    failure_modes: list[str],
    validation_expectations: list[str],
    architecture_assumptions: list[str],
    autonomy_boundaries: list[str],
    questions: list[PlanQuestion],
    readiness_posture: str,
) -> float:
    """Score implementation readiness from journey and evidence completeness."""

    score = 0.2
    if target_outcome:
        score += 0.1
    if desired_final_output:
        score += 0.1
    if purpose:
        score += 0.08
    if success_criteria:
        score += 0.12
    if target_users:
        score += 0.1
    if primary_workflows:
        score += 0.14
    if validation_expectations:
        score += 0.12
    if failure_modes:
        score += 0.08
    if architecture_assumptions:
        score += 0.08
    if autonomy_boundaries:
        score += 0.06
    score -= 0.06 * len([question for question in questions if question.blocks_execution])
    if readiness_posture == "prototype_only":
        score = min(score, 0.74)
    return max(0.2, min(0.98, round(score, 2)))


def qa_scope_input(
    *,
    problem_statement: str,
    desired_final_output: str,
    imperatives: list[str],
    success_criteria: list[str],
    target_users: list[str],
    primary_workflows: list[str],
    failure_modes: list[str],
    validation_expectations: list[str],
    explicit_out_of_scope: list[str],
) -> str:
    """Return the compact QA grounding string for a planned intent."""

    preserved = "; ".join(imperatives)
    success = "; ".join(success_criteria)
    users = "; ".join(target_users)
    workflows = "; ".join(primary_workflows)
    failures = "; ".join(failure_modes)
    validation = "; ".join(validation_expectations)
    out_of_scope = "; ".join(explicit_out_of_scope)
    return (
        f"Solve: {problem_statement} Deliver: {desired_final_output} Preserve: {preserved} "
        f"Users: {users} Workflows: {workflows} Success: {success} "
        f"Failure/recovery: {failures} Evidence: {validation} Out of scope: {out_of_scope}"
    )
