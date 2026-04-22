"""Compatibility-bridge tests for canonical PyDex state."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from pydex.integration.models import IntegrationLedgerRecord
from pydex.models.state import (
    DecisionRecord,
    EventLedgerRecord,
    RepoMapRecord,
    SessionRecord,
    WorkPacketRecord,
    WorkStatusRecord,
    WorktreeRecord,
)
from pydex.state import RuntimeStateService
from pydex.state.layout import CANONICAL_LEDGER_FILES
from pydex.state.ledger import (
    StateValidationError,
    read_model_ledger,
    read_progress_ledger,
    write_model_ledger,
)

type JsonRow = dict[str, Any]


def test_export_codex_memory_bridge_is_opt_in(tmp_path: Path) -> None:
    """The `.codex-memory` bridge should only be created when explicitly requested."""

    _create_repo_shape(tmp_path)
    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()

    compatibility_root = tmp_path / ".codex-memory-export"
    assert compatibility_root.exists() is False

    service.export_codex_memory_bridge(compatibility_root)

    assert compatibility_root.exists()
    assert (compatibility_root / CANONICAL_LEDGER_FILES["progress-ledger"]).exists()
    manifest = json.loads(layout.compatibility_manifest_path.read_text(encoding="utf-8"))
    assert manifest["mode"] == "export_codex_memory"
    assert manifest["opt_in"] is True


def test_export_codex_memory_bridge_preserves_rows_and_manifest_counts(tmp_path: Path) -> None:
    """Export should preserve ledger rows and record accurate manifest counts."""

    _create_repo_shape(tmp_path)
    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("session-ledger"),
        [
            SessionRecord.model_validate(
                {
                    "session_id": "sess-1",
                    "event": "checkpoint",
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "status": "ready",
                }
            )
        ],
    )
    write_model_ledger(
        layout.ledger_path("decision-log"),
        [
            DecisionRecord.model_validate(
                {
                    "decision_id": "dec-1",
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "status": "accepted",
                    "kind": "intent_contract",
                    "intent_id": "intent-pydex-core",
                    "target_outcome": "Build PyDex.",
                }
            )
        ],
    )
    write_model_ledger(
        layout.ledger_path("repo-map"),
        [
            RepoMapRecord.model_validate(
                {
                    "entity_id": "repo-root",
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "kind": "repository",
                    "status": "current",
                    "path": ".",
                }
            )
        ],
    )
    write_model_ledger(
        layout.ledger_path("progress-ledger"),
        [
            WorkPacketRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "record_type": "work_packet",
                    "work_id": "work-010-runtime-state",
                    "status": "queued",
                    "title": "Implement runtime state",
                    "objective": "Build canonical state.",
                }
            ),
            WorkStatusRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:18-06:00",
                    "record_type": "work_status",
                    "work_id": "work-010-runtime-state",
                    "status": "done",
                    "summary": "Finished.",
                }
            ),
        ],
    )
    write_model_ledger(
        layout.ledger_path("worktree-ledger"),
        [
            EventLedgerRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "event": "bootstrap",
                    "status": "seeded",
                }
            )
        ],
    )

    export_root = tmp_path / ".codex-memory-export"
    manifest = service.export_codex_memory_bridge(export_root)

    exported_progress = read_progress_ledger(
        export_root / CANONICAL_LEDGER_FILES["progress-ledger"]
    )

    assert len(exported_progress) == 2
    assert exported_progress[-1].status == "done"
    assert manifest.copied_ledgers["progress-ledger"] == 2
    assert manifest.copied_ledgers["session-ledger"] == 1


def test_export_codex_memory_bridge_supports_real_integration_rows(tmp_path: Path) -> None:
    """Compatibility export should preserve typed integration rows instead of event-only schemas."""

    _create_repo_shape(tmp_path)
    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("integration-ledger"),
        [
            IntegrationLedgerRecord(
                timestamp=datetime.now(tz=UTC),
                integration_id="int-1",
                work_id="work-055-team-orchestration",
                outcome="merged",
                summary="Merged cleanly.",
                branch="codex/work-055",
                base_branch="main",
                merge_priority="normal",
                integration_strategy="merge",
                provenance=["pytest"],
                conflict_paths=[],
                notes=[],
            )
        ],
    )

    export_root = tmp_path / ".codex-memory-export"
    service.export_codex_memory_bridge(export_root)

    exported = read_model_ledger(
        export_root / CANONICAL_LEDGER_FILES["integration-ledger"],
        IntegrationLedgerRecord,
    )

    assert len(exported) == 1
    assert exported[0].integration_id == "int-1"


def test_export_codex_memory_bridge_supports_real_worktree_rows(tmp_path: Path) -> None:
    """Compatibility export should preserve typed worktree rows."""

    _create_repo_shape(tmp_path)
    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("worktree-ledger"),
        [
            WorktreeRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "worktree_id": "wt-1",
                    "work_id": "work-055-team-orchestration",
                    "event": "provision",
                    "status": "active",
                    "branch": "pydex/work-055",
                    "base_branch": "main",
                    "path": str(tmp_path / ".." / ".pydex-worktrees" / "lane-a"),
                    "wave_id": "wave-1",
                    "merge_priority": "normal",
                    "integration_strategy": "merge",
                    "summary": "Provisioned lane A.",
                    "notes": ["Shared runtime pointer created."],
                }
            )
        ],
    )

    export_root = tmp_path / ".codex-memory-export"
    service.export_codex_memory_bridge(export_root)

    exported = read_model_ledger(
        export_root / CANONICAL_LEDGER_FILES["worktree-ledger"],
        WorktreeRecord,
    )

    assert len(exported) == 1
    assert exported[0].worktree_id == "wt-1"
    assert exported[0].event == "provision"


def test_import_codex_memory_bridge_rejects_invalid_progress_rows(tmp_path: Path) -> None:
    """Schema validation should fail loudly on malformed append-only rows."""

    _create_repo_shape(tmp_path)
    codex_memory = tmp_path / ".codex-memory"
    codex_memory.mkdir()
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["session-ledger"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["decision-log"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["repo-map"], [])
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"],
        [
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_status",
                "status": "done",
                "summary": "missing work_id should fail",
            }
        ],
    )
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["worktree-ledger"], [])

    service = RuntimeStateService(tmp_path)

    with pytest.raises(StateValidationError):
        service.bootstrap_from_codex_memory()
    assert (tmp_path / ".pydex").exists() is False
    assert (tmp_path / ".pydex" / "state" / "compatibility-bridge.json").exists() is False


def test_import_codex_memory_bridge_rejects_missing_source_root(tmp_path: Path) -> None:
    """Bootstrap import should fail closed when the compatibility source root is missing."""

    _create_repo_shape(tmp_path)
    service = RuntimeStateService(tmp_path)

    with pytest.raises(StateValidationError):
        service.bootstrap_from_codex_memory(tmp_path / ".missing-codex-memory")

    assert (tmp_path / ".missing-codex-memory").exists() is False
    assert (tmp_path / ".pydex").exists() is False
    assert (tmp_path / ".pydex" / "state" / "compatibility-bridge.json").exists() is False


def test_import_codex_memory_bridge_rejects_divergent_non_empty_canonical_state(
    tmp_path: Path,
) -> None:
    """Bootstrap import must not overwrite canonical `.pydex/state` history once it diverges."""

    _create_repo_shape(tmp_path)
    codex_memory = tmp_path / ".codex-memory"
    codex_memory.mkdir()
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["session-ledger"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["decision-log"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["repo-map"], [])
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"],
        [
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-010-runtime-state",
                "status": "queued",
                "title": "Implement runtime state",
                "objective": "Build canonical state.",
            }
        ],
    )
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["worktree-ledger"], [])

    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("progress-ledger"),
        [
            WorkPacketRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "record_type": "work_packet",
                    "work_id": "work-010-runtime-state",
                    "status": "queued",
                    "title": "Implement runtime state",
                    "objective": "Build canonical state.",
                }
            ),
            WorkStatusRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:18-06:00",
                    "record_type": "work_status",
                    "work_id": "work-010-runtime-state",
                    "status": "done",
                    "summary": "Canonical-only history.",
                }
            ),
        ],
    )

    with pytest.raises(StateValidationError):
        service.bootstrap_from_codex_memory()

    canonical_progress = read_progress_ledger(layout.ledger_path("progress-ledger"))
    assert len(canonical_progress) == 2
    assert canonical_progress[-1].status == "done"


def test_import_codex_memory_bridge_allows_appended_compatible_history(tmp_path: Path) -> None:
    """Bootstrap import should allow append-only compatibility history extensions."""

    _create_repo_shape(tmp_path)
    codex_memory = tmp_path / ".codex-memory"
    codex_memory.mkdir()
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["session-ledger"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["decision-log"], [])
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["repo-map"], [])
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"],
        [
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-010-runtime-state",
                "status": "queued",
                "title": "Implement runtime state",
                "objective": "Build canonical state.",
            },
            {
                "timestamp": "2026-04-11T14:29:18-06:00",
                "record_type": "work_status",
                "work_id": "work-010-runtime-state",
                "status": "done",
                "summary": "Appended state.",
            },
        ],
    )
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["worktree-ledger"], [])

    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("progress-ledger"),
        [
            WorkPacketRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "record_type": "work_packet",
                    "work_id": "work-010-runtime-state",
                    "status": "queued",
                    "title": "Implement runtime state",
                    "objective": "Build canonical state.",
                }
            )
        ],
    )

    service.bootstrap_from_codex_memory()

    canonical_progress = read_progress_ledger(layout.ledger_path("progress-ledger"))
    source_progress = read_progress_ledger(codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"])
    assert len(canonical_progress) == 2
    assert canonical_progress[-1].status == "done"
    assert [record.model_dump(mode="json") for record in canonical_progress] == [
        record.model_dump(mode="json") for record in source_progress
    ]


def test_import_codex_memory_bridge_rolls_back_if_a_ledger_replace_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed compatibility import should restore the prior canonical ledgers."""

    _create_repo_shape(tmp_path)
    codex_memory = tmp_path / ".codex-memory"
    codex_memory.mkdir()
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["session-ledger"],
        [
            {
                "session_id": "sess-2",
                "event": "checkpoint",
                "timestamp": "2026-04-11T14:29:17-06:00",
                "status": "ready",
            }
        ],
    )
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["decision-log"],
        [
            {
                "decision_id": "dec-new",
                "timestamp": "2026-04-11T14:29:17-06:00",
                "status": "accepted",
                "kind": "intent_contract",
                "intent_id": "intent-pydex-core",
                "target_outcome": "New state.",
            }
        ],
    )
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["repo-map"],
        [
            {
                "entity_id": "repo-root",
                "timestamp": "2026-04-11T14:29:17-06:00",
                "kind": "repository",
                "status": "current",
                "path": ".",
            }
        ],
    )
    _write_jsonl(
        codex_memory / CANONICAL_LEDGER_FILES["progress-ledger"],
        [
            {
                "timestamp": "2026-04-11T14:29:17-06:00",
                "record_type": "work_packet",
                "work_id": "work-010-runtime-state",
                "status": "queued",
                "title": "Imported packet",
                "objective": "Imported objective.",
            }
        ],
    )
    _write_jsonl(codex_memory / CANONICAL_LEDGER_FILES["worktree-ledger"], [])

    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()
    write_model_ledger(
        layout.ledger_path("progress-ledger"),
        [
            WorkPacketRecord.model_validate(
                {
                    "timestamp": "2026-04-11T14:29:17-06:00",
                    "record_type": "work_packet",
                    "work_id": "work-010-runtime-state",
                    "status": "queued",
                    "title": "Imported packet",
                    "objective": "Imported objective.",
                }
            ),
        ],
    )
    decision_before = layout.ledger_path("decision-log").read_text(encoding="utf-8")
    progress_before = layout.ledger_path("progress-ledger").read_text(encoding="utf-8")

    import os

    original_replace = os.replace

    def flaky_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        destination = Path(dst)
        if destination.name == "progress-ledger.jsonl":
            raise OSError("simulated ledger replace failure")
        original_replace(src, dst)

    monkeypatch.setattr("pydex.state.ledger.os.replace", flaky_replace)

    with pytest.raises(OSError, match="simulated ledger replace failure"):
        service.bootstrap_from_codex_memory()

    assert layout.ledger_path("decision-log").read_text(encoding="utf-8") == decision_before
    assert layout.ledger_path("progress-ledger").read_text(encoding="utf-8") == progress_before


def _create_repo_shape(project_root: Path) -> None:
    (project_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (project_root / "src" / "pydex").mkdir(parents=True)


def _write_jsonl(path: Path, rows: Sequence[JsonRow]) -> None:
    text = "\n".join(json.dumps(row, sort_keys=True) for row in rows)
    suffix = "\n" if rows else ""
    path.write_text(text + suffix, encoding="utf-8")
