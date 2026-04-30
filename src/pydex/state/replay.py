"""Deterministic replay for canonical PyDex runtime state."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from pydex.models.state import (
    CurrentBlocker,
    CurrentBlockersView,
    CurrentIntentView,
    CurrentPacketView,
    CurrentPlanView,
    CurrentWorkView,
    DecisionRecord,
    PlanRevisionRecord,
    ProgressRecord,
    StateSnapshot,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)

DONE_STATUSES = {"done", "completed", "resolved"}
BLOCKED_STATUSES = {"blocked"}
ACTIVE_STATUSES = {"in_progress", "active"}
READY_STATUSES = {"queued", "ready", "pending"}


@dataclass(frozen=True)
class ProgressReplayIndex:
    """Normalized replay inputs for the current executable packet set."""

    selected_revision: str | None
    selected_revision_timestamp: datetime | None
    current_packets: list[WorkPacketRecord]
    packet_views: list[CurrentPacketView]
    updates_by_work_id: dict[str, list[WorkPacketUpdateRecord]]
    latest_statuses_by_work_id: dict[str, WorkStatusRecord]
    resolved_statuses_by_work_id: dict[str, str]


def derive_current_views(
    decisions: Iterable[DecisionRecord],
    progress_records: Iterable[ProgressRecord],
) -> StateSnapshot:
    """Derive the canonical current-state views from append-only ledgers."""

    generated_at = datetime.now(tz=UTC)
    decision_list = list(decisions)
    progress_list = list(progress_records)
    replay_index = _build_progress_index(progress_list)
    current_intent = _derive_current_intent(
        decision_list,
        selected_revision=replay_index.selected_revision,
        selected_revision_timestamp=replay_index.selected_revision_timestamp,
        generated_at=generated_at,
    )
    current_plan = _derive_current_plan(replay_index, generated_at)
    current_work = _derive_current_work(replay_index, current_plan, generated_at)
    current_blockers = _derive_current_blockers(replay_index, generated_at)
    return StateSnapshot(
        intent=current_intent,
        plan=current_plan,
        work=current_work,
        blockers=current_blockers,
    )


def materialize_current_packets(
    snapshot: StateSnapshot,
    progress_records: Iterable[ProgressRecord],
) -> list[WorkPacketRecord]:
    """Return the current executable packets materialized from append-only progress history."""

    progress_list = list(progress_records)
    packet_records = [
        record for record in progress_list if isinstance(record, WorkPacketRecord)
    ]
    packet_updates = [
        record for record in progress_list if isinstance(record, WorkPacketUpdateRecord)
    ]
    selected_packets = _authoritative_packet_set(
        packet_records,
        snapshot.plan.plan_revision,
    )
    current_work_ids = {packet.work_id for packet in selected_packets}
    updates_by_work_id = _scoped_updates_by_work_id(
        packet_updates,
        current_work_ids,
        snapshot.plan.plan_revision,
    )
    current_statuses = {packet.work_id: packet.status for packet in snapshot.plan.packets}
    packets_by_id = {packet.work_id: packet for packet in selected_packets}
    ordered_packets: list[WorkPacketRecord] = []
    for work_id in snapshot.plan.packet_order:
        base_packet = packets_by_id.get(work_id)
        if base_packet is None:
            continue
        merged_packet = _merge_packet_updates(
            base_packet,
            updates_by_work_id.get(work_id, []),
        )
        ordered_packets.append(
            merged_packet.model_copy(
                update={"status": current_statuses.get(work_id, merged_packet.status)}
            )
        )
    return ordered_packets


def _derive_current_intent(
    decisions: list[DecisionRecord],
    *,
    selected_revision: str | None,
    selected_revision_timestamp: datetime | None,
    generated_at: datetime,
) -> CurrentIntentView:
    accepted_intents = [
        decision
        for decision in decisions
        if decision.kind == "intent_contract" and decision.status == "accepted"
    ]
    latest_intent = _select_intent_for_revision(
        accepted_intents,
        selected_revision=selected_revision,
        selected_revision_timestamp=selected_revision_timestamp,
    )
    if latest_intent is None:
        return CurrentIntentView(generated_at=generated_at)

    accepted_defaults = _accepted_defaults(decisions, latest_intent)
    return CurrentIntentView(
        generated_at=generated_at,
        plan_revision=selected_revision,
        decision_id=latest_intent.decision_id,
        intent_id=latest_intent.intent_id,
        target_outcome=latest_intent.target_outcome,
        desired_final_output=latest_intent.desired_final_output,
        purpose=latest_intent.purpose,
        target_users=latest_intent.target_users,
        primary_workflows=latest_intent.primary_workflows,
        failure_modes=latest_intent.failure_modes,
        validation_expectations=latest_intent.validation_expectations,
        architecture_assumptions=latest_intent.architecture_assumptions,
        autonomy_boundaries=latest_intent.autonomy_boundaries,
        qa_scope_input=latest_intent.qa_scope_input,
        material_open_questions=latest_intent.material_open_questions,
        material_open_questions_recorded=(
            "material_open_questions" in latest_intent.model_fields_set
        ),
        readiness_posture=latest_intent.readiness_posture,
        accepted_defaults=accepted_defaults,
        open_questions=latest_intent.open_questions,
        assumptions=latest_intent.assumptions,
        source_timestamp=latest_intent.timestamp,
    )


def _derive_current_plan(
    replay_index: ProgressReplayIndex,
    generated_at: datetime,
) -> CurrentPlanView:
    return CurrentPlanView(
        generated_at=generated_at,
        plan_revision=replay_index.selected_revision,
        packet_order=[packet.work_id for packet in replay_index.packet_views],
        packets=replay_index.packet_views,
    )


def _derive_current_work(
    replay_index: ProgressReplayIndex,
    current_plan: CurrentPlanView,
    generated_at: datetime,
) -> CurrentWorkView:
    packet_by_work_id = {packet.work_id: packet for packet in current_plan.packets}
    active_work_ids = [
        work_id
        for work_id, status in replay_index.resolved_statuses_by_work_id.items()
        if status in ACTIVE_STATUSES
    ]
    blocked_work_ids = [
        work_id
        for work_id, status in replay_index.resolved_statuses_by_work_id.items()
        if status in BLOCKED_STATUSES
    ]
    done_work_ids = [
        work_id
        for work_id, status in replay_index.resolved_statuses_by_work_id.items()
        if status in DONE_STATUSES
    ]
    ready_work_ids = [
        work_id
        for work_id in current_plan.packet_order
        if work_id in replay_index.resolved_statuses_by_work_id
        and replay_index.resolved_statuses_by_work_id[work_id] in READY_STATUSES
        and _dependencies_satisfied(
            packet_by_work_id[work_id].dependencies,
            replay_index.resolved_statuses_by_work_id,
        )
    ]

    return CurrentWorkView(
        generated_at=generated_at,
        active_work_ids=active_work_ids,
        ready_work_ids=ready_work_ids,
        blocked_work_ids=blocked_work_ids,
        done_work_ids=done_work_ids,
        next_ready_work_id=ready_work_ids[0] if ready_work_ids else None,
    )


def _derive_current_blockers(
    replay_index: ProgressReplayIndex,
    generated_at: datetime,
) -> CurrentBlockersView:
    blockers = [
        CurrentBlocker(
            work_id=record.work_id,
            summary=record.summary,
            source_timestamp=record.timestamp,
        )
        for record in replay_index.latest_statuses_by_work_id.values()
        if record.status in BLOCKED_STATUSES
    ]
    return CurrentBlockersView(generated_at=generated_at, blockers=blockers)


def _build_progress_index(progress_records: list[ProgressRecord]) -> ProgressReplayIndex:
    revision_records = [
        record for record in progress_records if isinstance(record, PlanRevisionRecord)
    ]
    packet_records = [
        record for record in progress_records if isinstance(record, WorkPacketRecord)
    ]
    packet_updates = [
        record for record in progress_records if isinstance(record, WorkPacketUpdateRecord)
    ]
    status_records = [
        record for record in progress_records if isinstance(record, WorkStatusRecord)
    ]
    selected_revision = _select_authoritative_plan_revision(revision_records, packet_records)
    selected_revision_timestamp = _selected_revision_timestamp(
        revision_records,
        selected_revision,
    )
    selected_packets = _authoritative_packet_set(packet_records, selected_revision)
    initial_work_ids = {record.work_id for record in selected_packets}
    scoped_updates = _scoped_updates_by_work_id(
        packet_updates,
        initial_work_ids,
        selected_revision,
    )
    current_packets = [
        record
        for record in selected_packets
        if not _is_superseded(record, scoped_updates.get(record.work_id, []))
    ]
    current_work_ids = {record.work_id for record in current_packets}
    updates_by_work_id = _scoped_updates_by_work_id(
        packet_updates,
        current_work_ids,
        selected_revision,
    )
    latest_statuses_by_work_id = _latest_scoped_statuses(
        status_records,
        current_work_ids,
        selected_revision,
    )

    packet_views: list[CurrentPacketView] = []
    for record in current_packets:
        merged_packet = _merge_packet_updates(
            record,
            updates_by_work_id.get(record.work_id, []),
        )
        packet_views.append(
            CurrentPacketView(
                work_id=record.work_id,
                title=merged_packet.title,
                status=_resolved_packet_status(
                    merged_packet,
                    latest_statuses_by_work_id.get(record.work_id),
                ),
                dependencies=merged_packet.dependencies,
                handoff_target=merged_packet.handoff_target,
                authoritative_packet=merged_packet.authoritative_packet,
            )
        )

    resolved_statuses_by_work_id = {
        packet.work_id: packet.status for packet in packet_views
    }
    return ProgressReplayIndex(
        selected_revision=selected_revision,
        selected_revision_timestamp=selected_revision_timestamp,
        current_packets=current_packets,
        packet_views=packet_views,
        updates_by_work_id=updates_by_work_id,
        latest_statuses_by_work_id=latest_statuses_by_work_id,
        resolved_statuses_by_work_id=resolved_statuses_by_work_id,
    )


def _select_authoritative_plan_revision(
    revision_records: list[PlanRevisionRecord],
    packet_records: list[WorkPacketRecord],
) -> str | None:
    accepted_revisions = [
        record.plan_revision for record in revision_records if record.status == "accepted"
    ]
    if accepted_revisions:
        return accepted_revisions[-1]

    authoritative_records = [record for record in packet_records if record.authoritative_packet]
    authoritative_revisions = [
        record.plan_revision
        for record in authoritative_records
        if record.plan_revision is not None
    ]
    if authoritative_revisions:
        return authoritative_revisions[-1]

    revisions = [
        record.plan_revision for record in packet_records if record.plan_revision is not None
    ]
    if not revisions:
        return None
    return revisions[-1]


def _authoritative_packet_set(
    packet_records: list[WorkPacketRecord],
    selected_revision: str | None,
) -> list[WorkPacketRecord]:
    selected_packets = [
        record
        for record in packet_records
        if selected_revision is None or record.plan_revision == selected_revision
    ]
    authoritative_packets = [record for record in selected_packets if record.authoritative_packet]
    if authoritative_packets:
        return authoritative_packets
    return selected_packets


def _selected_revision_timestamp(
    revision_records: list[PlanRevisionRecord],
    selected_revision: str | None,
) -> datetime | None:
    if selected_revision is None:
        return None
    accepted_records = [
        record
        for record in revision_records
        if record.status == "accepted" and record.plan_revision == selected_revision
    ]
    if not accepted_records:
        return None
    return accepted_records[-1].timestamp


def _scoped_updates_by_work_id(
    updates: list[WorkPacketUpdateRecord],
    current_work_ids: set[str],
    selected_revision: str | None,
) -> dict[str, list[WorkPacketUpdateRecord]]:
    updates_by_work_id: dict[str, list[WorkPacketUpdateRecord]] = {}
    best_priorities: dict[str, int] = {}
    for update in updates:
        if update.work_id not in current_work_ids:
            continue
        priority = _revision_priority(update.plan_revision, selected_revision)
        if priority == 0:
            continue
        current_priority = best_priorities.get(update.work_id, -1)
        if priority < current_priority:
            continue
        if priority > current_priority:
            updates_by_work_id[update.work_id] = [update]
            best_priorities[update.work_id] = priority
            continue
        updates_by_work_id.setdefault(update.work_id, []).append(update)
    return updates_by_work_id


def _latest_scoped_statuses(
    status_records: list[WorkStatusRecord],
    current_work_ids: set[str],
    selected_revision: str | None,
) -> dict[str, WorkStatusRecord]:
    return _latest_revision_scoped_records(
        status_records,
        current_work_ids,
        selected_revision,
    )


def _latest_revision_scoped_records[RecordT: WorkPacketUpdateRecord | WorkStatusRecord](
    records: list[RecordT],
    current_work_ids: set[str],
    selected_revision: str | None,
) -> dict[str, RecordT]:
    latest_records: dict[str, RecordT] = {}
    latest_priorities: dict[str, int] = {}
    for record in records:
        if record.work_id not in current_work_ids:
            continue
        priority = _revision_priority(record.plan_revision, selected_revision)
        if priority == 0:
            continue
        current_priority = latest_priorities.get(record.work_id, -1)
        if priority < current_priority:
            continue
        latest_records[record.work_id] = record
        latest_priorities[record.work_id] = priority
    return latest_records


def _revision_priority(record_revision: str | None, selected_revision: str | None) -> int:
    if selected_revision is None:
        return 1
    if record_revision == selected_revision:
        return 2
    if record_revision is None:
        return 1
    return 0


def _accepted_defaults(
    decisions: list[DecisionRecord],
    latest_intent: DecisionRecord,
) -> list[str]:
    if latest_intent.accepted_defaults:
        return latest_intent.accepted_defaults

    accepted_default_snapshots = [
        decision
        for decision in decisions
        if decision.kind in {"product_default_snapshot", "intent_defaults"}
        and decision.status == "accepted"
        and decision.accepted_defaults
    ]
    if accepted_default_snapshots:
        return accepted_default_snapshots[-1].accepted_defaults
    return []


def _select_intent_for_revision(
    accepted_intents: list[DecisionRecord],
    *,
    selected_revision: str | None,
    selected_revision_timestamp: datetime | None,
) -> DecisionRecord | None:
    if not accepted_intents:
        return None
    if selected_revision is not None and selected_revision_timestamp is not None:
        revision_bound = [
            decision
            for decision in accepted_intents
            if decision.plan_revision == selected_revision
            and decision.timestamp <= selected_revision_timestamp
        ]
        if revision_bound:
            return revision_bound[-1]
    if selected_revision_timestamp is not None:
        historical = [
            decision
            for decision in accepted_intents
            if decision.timestamp <= selected_revision_timestamp
        ]
        if historical:
            return historical[-1]
    if selected_revision is not None:
        revision_bound = [
            decision
            for decision in accepted_intents
            if decision.plan_revision == selected_revision
        ]
        if revision_bound:
            return revision_bound[-1]
    return accepted_intents[-1]


def _dependencies_satisfied(dependencies: list[str], resolved_statuses: dict[str, str]) -> bool:
    for dependency in dependencies:
        if resolved_statuses.get(dependency) not in DONE_STATUSES:
            return False
    return True


def _resolved_packet_status(
    merged_packet: WorkPacketRecord,
    latest_status: WorkStatusRecord | None,
) -> str:
    if latest_status is not None:
        return latest_status.status
    return merged_packet.status


def _merge_packet_updates(
    packet: WorkPacketRecord,
    updates: Sequence[WorkPacketUpdateRecord],
) -> WorkPacketRecord:
    """Compose append-only packet updates in ledger order."""

    merged = packet
    for update in updates:
        merged = merged.model_copy(
            update={
                "status": update.status,
                "title": update.title or merged.title,
                "why_now": update.why_now or merged.why_now,
                "allowed_write_paths": (
                    update.allowed_write_paths
                    if update.allowed_write_paths
                    else merged.allowed_write_paths
                ),
                "forbidden_write_paths": (
                    update.forbidden_write_paths
                    if update.forbidden_write_paths
                    else merged.forbidden_write_paths
                ),
                "validation_commands": (
                    update.validation_commands
                    if update.validation_commands
                    else merged.validation_commands
                ),
                "readiness_contract": (
                    update.readiness_contract
                    if update.readiness_contract is not None
                    else merged.readiness_contract
                ),
            }
        )
    return merged


def _is_superseded(
    packet: WorkPacketRecord,
    updates: Sequence[WorkPacketUpdateRecord],
) -> bool:
    return _merge_packet_updates(packet, updates).status == "superseded"
