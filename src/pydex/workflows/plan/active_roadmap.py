"""Active-roadmap compatibility checks for safe plan rebinding."""

from __future__ import annotations

from typing import cast

from pydex.models.state import WorkPacketRecord
from pydex.workflows.plan.models import IntentContract

_COMPATIBILITY_SHARED_TOKEN_MIN = 3
_COMPATIBILITY_JACCARD_MIN = 0.06
_REBIND_TEXT_SHARED_TOKEN_MIN = 2
_REBIND_TEXT_JACCARD_MIN = 0.4
_REBIND_TEXT_STRONG_COVERAGE_MIN = 0.75
_REBIND_TEXT_OTHER_COVERAGE_MIN = 0.5
_REBIND_MATERIAL_FIELDS = (
    "target_users",
    "primary_workflows",
    "success_criteria",
    "failure_modes",
    "validation_expectations",
    "architecture_assumptions",
    "autonomy_boundaries",
)
_REBIND_MATERIAL_TEXT_FIELDS = (
    "target_outcome",
    "desired_final_output",
    "purpose",
    "user_goal",
)
_SAFE_MATERIAL_ADDITIONS = {
    "success_criteria": {
        "the harness passes",
        "the local harness passes",
    }
}


def active_roadmap_rebind_allows_intent(
    current_intent: IntentContract,
    new_intent: IntentContract,
) -> bool:
    """Return whether the active packet set can be rebound to a new intent."""

    if current_intent.readiness_posture != "ready" or new_intent.readiness_posture != "ready":
        return False
    if not all(
        _material_text_compatible(
            getattr(current_intent, field_name),
            getattr(new_intent, field_name),
        )
        for field_name in _REBIND_MATERIAL_TEXT_FIELDS
    ):
        return False
    return all(
        _material_values_compatible(
            field_name,
            getattr(current_intent, field_name),
            getattr(new_intent, field_name),
        )
        for field_name in _REBIND_MATERIAL_FIELDS
    )


def active_roadmap_compatibility_allows_intent(
    new_intent: IntentContract,
    current_packets: list[WorkPacketRecord],
) -> bool:
    """Return whether a new intent matches the active packet-authoritative roadmap."""

    shared_token_count, jaccard_similarity = active_roadmap_compatibility_metrics(
        new_intent,
        current_packets,
    )
    return (
        shared_token_count >= _COMPATIBILITY_SHARED_TOKEN_MIN
        and jaccard_similarity >= _COMPATIBILITY_JACCARD_MIN
    )


def active_roadmap_compatibility_metrics(
    new_intent: IntentContract,
    current_packets: list[WorkPacketRecord],
) -> tuple[int, float]:
    """Measure packet-authoritative roadmap compatibility for a new intent."""

    packet_tokens = _meaningful_tokens(
        *[packet.title for packet in current_packets],
        *[packet.objective for packet in current_packets],
        *[packet.why_now or "" for packet in current_packets],
        *[
            deliverable
            for packet in current_packets
            for deliverable in packet.deliverables
        ],
        *[
            criterion
            for packet in current_packets
            for criterion in packet.acceptance_criteria
        ],
    )
    new_tokens = _meaningful_tokens(
        new_intent.target_outcome,
        new_intent.desired_final_output,
        new_intent.purpose,
    )
    if not packet_tokens or not new_tokens:
        return 0, 0.0
    packet_overlap = packet_tokens & new_tokens
    packet_jaccard = len(packet_overlap) / len(packet_tokens | new_tokens)
    return len(packet_overlap), packet_jaccard


def _normalized_material_values(values: object) -> tuple[str, ...]:
    if not isinstance(values, list):
        return ()
    material_values = cast(list[object], values)
    return tuple(
        sorted(
            _normalized_material_text(value)
            for value in material_values
            if str(value).strip()
        )
    )


def _material_values_compatible(
    field_name: str,
    current_values: object,
    new_values: object,
) -> bool:
    current_normalized = _normalized_material_values(current_values)
    new_normalized = _normalized_material_values(new_values)
    if current_normalized == new_normalized:
        return True
    if not current_normalized or not new_normalized:
        return False
    current_set = set(current_normalized)
    new_set = set(new_normalized)
    if not current_set.issubset(new_set):
        return False
    safe_additions = _SAFE_MATERIAL_ADDITIONS.get(field_name, set())
    return (new_set - current_set).issubset(safe_additions)


def _material_text_compatible(current_value: object, new_value: object) -> bool:
    current_normalized = _normalized_material_text(current_value)
    new_normalized = _normalized_material_text(new_value)
    if current_normalized == new_normalized:
        return True
    if not current_normalized or not new_normalized:
        return False
    return _token_sets_compatible(
        _meaningful_tokens(current_normalized),
        _meaningful_tokens(new_normalized),
    )


def _normalized_material_text(value: object) -> str:
    lowered = str(value or "").casefold()
    words = "".join(
        character if character.isalnum() or character.isspace() else " "
        for character in lowered
    ).split()
    return " ".join(words)


def _token_sets_compatible(current_tokens: set[str], new_tokens: set[str]) -> bool:
    if current_tokens == new_tokens:
        return True
    if not current_tokens or not new_tokens:
        return False
    shared = current_tokens & new_tokens
    shared_count = len(shared)
    if shared_count < _REBIND_TEXT_SHARED_TOKEN_MIN:
        return False
    jaccard_similarity = shared_count / len(current_tokens | new_tokens)
    if jaccard_similarity >= _REBIND_TEXT_JACCARD_MIN:
        return True
    current_coverage = shared_count / len(current_tokens)
    new_coverage = shared_count / len(new_tokens)
    return (
        current_coverage >= _REBIND_TEXT_STRONG_COVERAGE_MIN
        and new_coverage >= _REBIND_TEXT_OTHER_COVERAGE_MIN
    ) or (
        new_coverage >= _REBIND_TEXT_STRONG_COVERAGE_MIN
        and current_coverage >= _REBIND_TEXT_OTHER_COVERAGE_MIN
    )


def _meaningful_tokens(*values: str) -> set[str]:
    tokens: set[str] = set()
    stopwords = {
        "a",
        "an",
        "and",
        "as",
        "be",
        "for",
        "in",
        "into",
        "is",
        "of",
        "or",
        "the",
        "to",
        "with",
    }
    for value in values:
        for raw_token in value.lower().replace("-", " ").replace("/", " ").split():
            token = "".join(character for character in raw_token if character.isalnum())
            if len(token) < 3 or token in stopwords:
                continue
            tokens.add(token)
    return tokens
