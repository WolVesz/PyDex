"""Replay tests for canonical PyDex state."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.state import RuntimeStateService
from pydex.state.layout import CANONICAL_LEDGER_FILES
from pydex.state.ledger import read_decision_ledger, read_progress_ledger
from pydex.state.replay import derive_current_views, materialize_current_packets

type JsonRow = dict[str, Any]


def test_bootstrap_from_codex_memory_writes_current_views(tmp_path: Path) -> None:
    """Importing the bootstrap ledgers should produce deterministic current views."""

    _create_repo_shape(tmp_path)
    _write_bootstrap_ledgers(tmp_path)

    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()

    assert layout.compatibility_manifest_path.exists() is False
    snapshot = service.bootstrap_from_codex_memory()

    assert snapshot.intent.intent_id == "intent-pydex-core"
    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.work.next_ready_work_id == "work-010-runtime-state"
    assert "work-000-foundation-bootstrap" in snapshot.work.done_work_ids
    assert snapshot.blockers.blockers == []

    current_plan = json.loads(layout.current_view_path("current-plan").read_text(encoding="utf-8"))
    current_work = json.loads(layout.current_view_path("current-work").read_text(encoding="utf-8"))

    assert current_plan["plan_revision"] == "pydex-plan-r2"
    assert current_plan["packets"][0]["status"] == "done"
    assert current_work["next_ready_work_id"] == "work-010-runtime-state"


def test_replay_prefers_authoritative_plan_revision(tmp_path: Path) -> None:
    """Replay should ignore draft packets when authoritative rows exist."""

    _create_repo_shape(tmp_path)
    _write_bootstrap_ledgers(tmp_path)
    progress_path = tmp_path / ".codex-memory" / CANONICAL_LEDGER_FILES["progress-ledger"]
    with progress_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "timestamp": "2026-04-10T09:00:00-06:00",
                    "record_type": "work_packet",
                    "work_id": "work-010-runtime-state",
                    "status": "queued",
                    "title": "Obsolete draft packet",
                    "objective": "Old draft",
                    "plan_revision": "pydex-plan-r1",
                    "authoritative_packet": False,
                    "dependencies": ["work-000-foundation-bootstrap"],
                    "handoff_target": "$develop",
                },
                sort_keys=True,
            )
        )
        handle.write("\n")

    snapshot = RuntimeStateService(tmp_path).bootstrap_from_codex_memory()

    matching_packets = [
        packet
        for packet in snapshot.plan.packets
        if packet.work_id == "work-010-runtime-state"
    ]
    assert len(matching_packets) == 1
    assert matching_packets[0].title == "Implement the canonical PyDex runtime state model"


def test_replay_handles_empty_state_without_an_intent() -> None:
    """Replay should tolerate empty ledgers before planning has produced state."""

    snapshot = derive_current_views([], [])

    assert snapshot.intent.intent_id is None
    assert snapshot.plan.plan_revision is None
    assert snapshot.plan.packet_order == []
    assert snapshot.work.next_ready_work_id is None
    assert snapshot.blockers.blockers == []


def test_replay_clears_blockers_and_respects_unsatisfied_dependencies() -> None:
    """Blocked rows should clear once superseded, and unmet dependencies stay out of ready work."""

    progress_records: list[WorkPacketRecord | WorkStatusRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-a",
                "status": "queued",
                "title": "First packet",
                "objective": "Do the first thing.",
                "plan_revision": "pydex-plan-r2",
                "dependencies": [],
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet",
                "work_id": "work-b",
                "status": "queued",
                "title": "Dependent packet",
                "objective": "Do the second thing.",
                "plan_revision": "pydex-plan-r2",
                "dependencies": ["work-a"],
            }
        ),
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:19-06:00",
                "record_type": "work_status",
                "work_id": "work-a",
                "status": "blocked",
                "summary": "Waiting on input.",
                "plan_revision": "pydex-plan-r2",
            }
        ),
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:20-06:00",
                "record_type": "work_status",
                "work_id": "work-a",
                "status": "done",
                "summary": "Finished.",
                "plan_revision": "pydex-plan-r2",
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)

    assert snapshot.work.done_work_ids == ["work-a"]
    assert snapshot.work.ready_work_ids == ["work-b"]
    assert snapshot.work.next_ready_work_id == "work-b"
    assert snapshot.blockers.blockers == []


def test_replay_uses_latest_revision_when_no_authoritative_packet_exists() -> None:
    """Replay should still pick the newest revision when no packet is marked authoritative."""

    progress_records: list[WorkPacketRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-010-runtime-state",
                "status": "queued",
                "title": "Old packet",
                "objective": "Old packet objective.",
                "plan_revision": "pydex-plan-r1",
                "authoritative_packet": False,
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet",
                "work_id": "work-010-runtime-state",
                "status": "queued",
                "title": "Current packet",
                "objective": "Current packet objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": False,
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)

    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.plan.packets[0].title == "Current packet"


def test_replay_prefers_latest_non_null_authoritative_revision() -> None:
    """A later null revision should not widen replay to stale authoritative packets."""

    progress_records: list[WorkPacketRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-r1",
                "status": "queued",
                "title": "Older authoritative packet",
                "objective": "Older objective.",
                "plan_revision": "pydex-plan-r1",
                "authoritative_packet": True,
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet",
                "work_id": "work-r2",
                "status": "queued",
                "title": "Current authoritative packet",
                "objective": "Current objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:19-06:00",
                "record_type": "work_packet",
                "work_id": "work-unscoped",
                "status": "queued",
                "title": "Null revision packet",
                "objective": "Unscoped objective.",
                "plan_revision": None,
                "authoritative_packet": True,
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)

    assert snapshot.plan.plan_revision == "pydex-plan-r2"
    assert snapshot.plan.packet_order == ["work-r2"]


def test_replay_excludes_superseded_packets_from_the_current_plan() -> None:
    """Packet updates marked as superseded should remove old packets from the executable view."""

    progress_records: list[WorkPacketRecord | WorkPacketUpdateRecord | WorkStatusRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-040-workflow-engines",
                "status": "queued",
                "title": "Old combined packet",
                "objective": "Old combined objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet",
                "work_id": "work-040-planning-engine",
                "status": "queued",
                "title": "Planning engine packet",
                "objective": "Current packet objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:19-06:00",
                "record_type": "work_status",
                "work_id": "work-040-planning-engine",
                "status": "in_progress",
                "summary": "Started.",
                "plan_revision": "pydex-plan-r2",
            }
        ),
    ]
    progress_records.append(
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:20-06:00",
                "record_type": "work_packet",
                "work_id": "work-045-initialize-engine",
                "status": "queued",
                "title": "Initialize packet",
                "objective": "Initialize objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
                "dependencies": ["work-040-planning-engine"],
            }
        )
    )
    progress_records.append(
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:21-06:00",
                "record_type": "work_status",
                "work_id": "work-040-planning-engine",
                "status": "done",
                "summary": "Finished.",
                "plan_revision": "pydex-plan-r2",
            }
        )
    )
    progress_records.append(
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:22-06:00",
                "record_type": "work_status",
                "work_id": "work-045-initialize-engine",
                "status": "queued",
                "summary": "Waiting.",
                "plan_revision": "pydex-plan-r2",
            }
        )
    )

    progress_records.append(
        WorkPacketUpdateRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:23-06:00",
                "record_type": "work_packet_update",
                "work_id": "work-040-workflow-engines",
                "status": "superseded",
                "plan_revision": "pydex-plan-r2",
                "summary": "This packet was split.",
            }
        )
    )

    snapshot = derive_current_views([], progress_records)

    assert "work-040-workflow-engines" not in snapshot.plan.packet_order
    assert snapshot.work.next_ready_work_id == "work-045-initialize-engine"


def test_replay_ignores_non_authoritative_packets_within_the_same_revision() -> None:
    """Non-authoritative draft rows in the accepted revision should not leak into the plan view."""

    progress_records: list[WorkPacketRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-draft",
                "status": "queued",
                "title": "Draft packet",
                "objective": "Draft objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": False,
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet",
                "work_id": "work-authoritative",
                "status": "queued",
                "title": "Authoritative packet",
                "objective": "Authoritative objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)

    assert snapshot.plan.packet_order == ["work-authoritative"]


def test_replay_scopes_updates_statuses_and_blockers_to_the_current_revision() -> None:
    """Old revision updates and statuses should not leak into current plan, work, or blockers."""

    progress_records: list[WorkPacketRecord | WorkPacketUpdateRecord | WorkStatusRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-shared",
                "status": "queued",
                "title": "Current packet",
                "objective": "Current packet objective.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
        WorkPacketUpdateRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet_update",
                "work_id": "work-shared",
                "status": "superseded",
                "plan_revision": "pydex-plan-r1",
                "summary": "Old revision update.",
            }
        ),
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:19-06:00",
                "record_type": "work_status",
                "work_id": "work-shared",
                "status": "blocked",
                "summary": "Old blocked state.",
                "plan_revision": "pydex-plan-r1",
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)

    assert snapshot.plan.packet_order == ["work-shared"]
    assert snapshot.plan.packets[0].status == "queued"
    assert snapshot.work.blocked_work_ids == []
    assert snapshot.blockers.blockers == []


def test_materialize_current_packets_composes_same_revision_updates_in_order() -> None:
    """Canonical packet materialization should keep cumulative same-revision updates."""

    progress_records: list[WorkPacketRecord | WorkPacketUpdateRecord | WorkStatusRecord] = [
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-review",
                "status": "queued",
                "title": "Base packet",
                "objective": "Review the whole runtime.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
                "validation_commands": ["uv run pytest -q"],
            }
        ),
        WorkPacketUpdateRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_packet_update",
                "work_id": "work-review",
                "status": "ready",
                "plan_revision": "pydex-plan-r2",
                "title": "Updated title",
                "summary": "Retitle the packet.",
            }
        ),
        WorkPacketUpdateRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:19-06:00",
                "record_type": "work_packet_update",
                "work_id": "work-review",
                "status": "ready",
                "plan_revision": "pydex-plan-r2",
                "validation_commands": ["uv run pytest -q --no-cov", "uv run pyright"],
                "summary": "Narrow the harness.",
            }
        ),
    ]

    snapshot = derive_current_views([], progress_records)
    packets = materialize_current_packets(snapshot, progress_records)

    assert len(packets) == 1
    assert packets[0].title == "Updated title"
    assert packets[0].validation_commands == ["uv run pytest -q --no-cov", "uv run pyright"]
    assert packets[0].status == "ready"


def test_replay_collects_accepted_defaults_from_default_snapshot() -> None:
    """Current intent should preserve accepted defaults from the durable decision log."""

    decisions = [
        DecisionRecord.model_validate(
            {
                "decision_id": "dec-intent-contract-r2",
                "timestamp": "2026-04-11T14:29:17-06:00",
                "status": "accepted",
                "kind": "intent_contract",
                "intent_id": "intent-pydex-core",
                "target_outcome": "Build PyDex.",
                "desired_final_output": "A packaged runtime.",
                "purpose": "Replace the skill-only workflow.",
                "open_questions": ["Windows hook posture"],
            }
        ),
        DecisionRecord.model_validate(
            {
                "decision_id": "dec-pydex-accepted-defaults-01",
                "timestamp": "2026-04-11T14:29:18-06:00",
                "status": "accepted",
                "kind": "product_default_snapshot",
                "accepted_defaults": [
                    ".pydex is canonical runtime state.",
                    ".codex-memory is an opt-in compatibility bridge.",
                ],
            }
        ),
    ]

    snapshot = derive_current_views(decisions, [])

    assert snapshot.intent.accepted_defaults == [
        ".pydex is canonical runtime state.",
        ".codex-memory is an opt-in compatibility bridge.",
    ]


def test_replay_ignores_later_same_revision_intent_rows_after_authoritative_revision_timestamp(
) -> None:
    """Current intent should stay bound to the accepted revision timestamp until reaccepted."""

    decisions = [
        DecisionRecord.model_validate(
            {
                "decision_id": "dec-intent-good",
                "timestamp": "2026-04-11T14:29:17-06:00",
                "status": "accepted",
                "kind": "intent_contract",
                "plan_revision": "pydex-plan-r2",
                "intent_id": "intent-current",
                "target_outcome": "Build PyDex.",
                "desired_final_output": "A packaged runtime.",
                "purpose": "Ship the packaged runtime.",
            }
        ),
        DecisionRecord.model_validate(
            {
                "decision_id": "dec-intent-drift",
                "timestamp": "2026-04-11T14:29:19-06:00",
                "status": "accepted",
                "kind": "intent_contract",
                "plan_revision": "pydex-plan-r2",
                "intent_id": "intent-current",
                "target_outcome": "Build an unrelated API.",
                "desired_final_output": "A FastAPI service.",
                "purpose": "Ship the unrelated API.",
            }
        ),
    ]
    progress_records = [
        PlanRevisionRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "plan_revision",
                "plan_revision": "pydex-plan-r2",
                "status": "accepted",
                "summary": "Accepted plan revision.",
                "authoritative_projection": "pydex plan show",
            }
        ),
        WorkPacketRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:16-06:00",
                "record_type": "work_packet",
                "work_id": "work-040-planning-engine",
                "status": "ready",
                "title": "Planning engine",
                "objective": "Build the planning runtime.",
                "plan_revision": "pydex-plan-r2",
                "authoritative_packet": True,
            }
        ),
        WorkStatusRecord.model_validate(
            {
                "timestamp": "2026-04-11T14:29:16-06:00",
                "record_type": "work_status",
                "work_id": "work-040-planning-engine",
                "status": "ready",
                "summary": "Ready.",
                "plan_revision": "pydex-plan-r2",
            }
        ),
    ]

    snapshot = derive_current_views(decisions, progress_records)

    assert snapshot.intent.decision_id == "dec-intent-good"
    assert snapshot.intent.target_outcome == "Build PyDex."


def test_live_bootstrap_ledgers_materialize_consistent_current_views(tmp_path: Path) -> None:
    """The real repo bootstrap ledgers should materialize consistent current views."""

    repo_root = Path(__file__).resolve().parents[2]
    _create_repo_shape(tmp_path)
    shutil.copytree(repo_root / ".codex-memory", tmp_path / ".codex-memory")
    service = RuntimeStateService(tmp_path)
    snapshot = service.bootstrap_from_codex_memory()
    decisions = read_decision_ledger(tmp_path / ".codex-memory" / "decision-log.jsonl")
    progress = read_progress_ledger(tmp_path / ".codex-memory" / "progress-ledger.jsonl")
    expected_snapshot = derive_current_views(decisions, progress)
    canonical_progress = read_progress_ledger(
        tmp_path / ".pydex" / "state" / "progress-ledger.jsonl"
    )
    current_intent = json.loads(
        (tmp_path / ".pydex" / "current" / "current-intent.json").read_text(encoding="utf-8")
    )
    current_plan = json.loads(
        (tmp_path / ".pydex" / "current" / "current-plan.json").read_text(encoding="utf-8")
    )
    current_work = json.loads(
        (tmp_path / ".pydex" / "current" / "current-work.json").read_text(encoding="utf-8")
    )
    current_blockers = json.loads(
        (tmp_path / ".pydex" / "current" / "current-blockers.json").read_text(
            encoding="utf-8"
        )
    )

    assert _without_generated_at(current_intent) == _without_generated_at(
        snapshot.intent.model_dump(mode="json")
    )
    assert _without_generated_at(current_plan) == _without_generated_at(
        expected_snapshot.plan.model_dump(mode="json")
    )
    assert _without_generated_at(current_work) == _without_generated_at(
        expected_snapshot.work.model_dump(mode="json")
    )
    assert _without_generated_at(current_blockers) == _without_generated_at(
        expected_snapshot.blockers.model_dump(mode="json")
    )
    assert [record.model_dump(mode="json") for record in canonical_progress] == [
        record.model_dump(mode="json") for record in progress
    ]


def _create_repo_shape(project_root: Path) -> None:
    (project_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (project_root / "src" / "pydex").mkdir(parents=True)


def _write_bootstrap_ledgers(project_root: Path) -> None:
    codex_memory = project_root / ".codex-memory"
    codex_memory.mkdir()
    session_rows: list[JsonRow] = [
        {
            "session_id": "sess-1",
            "event": "checkpoint",
            "timestamp": "2026-04-11T14:29:17-06:00",
            "mode": "plan",
            "status": "ready_for_initialize",
            "summary": "Planning ready for runtime state work.",
        }
    ]
    decision_rows: list[JsonRow] = [
        {
            "decision_id": "dec-intent-contract-r2",
            "timestamp": "2026-04-11T14:29:17-06:00",
            "status": "accepted",
            "kind": "intent_contract",
            "intent_id": "intent-pydex-core",
            "target_outcome": "Build PyDex as the default Python-native Codex runtime.",
            "desired_final_output": "A production-grade Python package and runtime named PyDex.",
            "purpose": "Replace the ad hoc local skill-only workflow.",
            "accepted_defaults": [".pydex is canonical", ".codex-memory is opt-in"],
            "open_questions": ["Windows hook posture"],
        }
    ]
    repo_rows: list[JsonRow] = [
        {
            "entity_id": "repo-root",
            "timestamp": "2026-04-11T15:34:23-06:00",
            "kind": "repository",
            "status": "current",
            "path": ".",
            "summary": "Foundation complete.",
        }
    ]
    progress_rows: list[JsonRow] = [
        {
            "timestamp": "2026-04-11T14:29:17-06:00",
            "record_type": "plan_revision",
            "plan_revision": "pydex-plan-r2",
            "status": "accepted",
            "summary": "Current accepted plan revision.",
            "authoritative_projection": "docs/plans/pydex-work-packets.md",
        },
        {
            "timestamp": "2026-04-11T14:29:17-06:00",
            "record_type": "work_packet",
            "plan_revision": "pydex-plan-r2",
            "authoritative_packet": True,
            "work_id": "work-000-foundation-bootstrap",
            "status": "active",
            "title": "Bootstrap the PyDex package foundation",
            "objective": "Create the initial Python package foundation.",
            "dependencies": [],
            "handoff_target": "$initialize",
        },
        {
            "timestamp": "2026-04-11T14:29:17-06:00",
            "record_type": "work_packet",
            "plan_revision": "pydex-plan-r2",
            "authoritative_packet": True,
            "work_id": "work-010-runtime-state",
            "status": "queued",
            "title": "Implement the canonical PyDex runtime state model",
            "objective": "Create canonical ledgers and derived current views.",
            "dependencies": ["work-000-foundation-bootstrap"],
            "handoff_target": "$develop",
        },
        {
            "timestamp": "2026-04-11T15:34:23-06:00",
            "record_type": "work_status",
            "plan_revision": "pydex-plan-r2",
            "work_id": "work-000-foundation-bootstrap",
            "status": "done",
            "summary": "Foundation complete.",
        },
        {
            "timestamp": "2026-04-11T15:34:24-06:00",
            "record_type": "work_packet_update",
            "plan_revision": "pydex-plan-r2",
            "work_id": "work-000-foundation-bootstrap",
            "status": "ready",
            "summary": "Packet was ready before execution began.",
        },
    ]
    worktree_rows: list[JsonRow] = [
        {
            "timestamp": "2026-04-11T14:29:17-06:00",
            "event": "bootstrap",
            "status": "seeded",
            "summary": "No secondary worktrees yet.",
        }
    ]

    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["session-ledger"], session_rows)
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["decision-log"], decision_rows)
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["repo-map"], repo_rows)
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"], progress_rows)
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["worktree-ledger"], worktree_rows)


def _write_jsonl(path: Path, rows: Sequence[JsonRow]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n",
        encoding="utf-8",
    )


def _without_generated_at(payload: dict[str, object]) -> dict[str, object]:
    filtered = dict(payload)
    filtered.pop("generated_at", None)
    return filtered
