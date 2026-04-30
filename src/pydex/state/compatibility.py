"""Explicit compatibility bridge actions for Codex interoperability."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, cast

from pydantic import BaseModel

from pydex.integration.models import IntegrationLedgerRecord
from pydex.models.state import CompatibilityBridgeManifest, DecisionRecord, ProgressRecord
from pydex.state.layout import CANONICAL_LEDGER_FILES, RuntimeLayout, ensure_runtime_layout
from pydex.state.ledger import (
    StateValidationError,
    read_decision_ledger,
    read_event_ledger,
    read_model_ledger,
    read_progress_ledger,
    read_repo_map,
    read_session_ledger,
    read_validation_ledger,
    read_worktree_ledger,
    serialize_model_ledger,
    write_text_documents_atomically,
)

type SupportedLedgerRecords = Sequence[BaseModel]


class LedgerReader(Protocol):
    """Callable reader for one compatibility-bridge ledger type."""

    def __call__(self, path: Path) -> SupportedLedgerRecords: ...
REQUIRED_IMPORT_LEDGERS = {
    "session-ledger",
    "decision-log",
    "repo-map",
    "progress-ledger",
    "worktree-ledger",
}


@dataclass(frozen=True)
class ImportedCompatibilityState:
    """Imported compatibility ledgers plus the resulting manifest."""

    manifest: CompatibilityBridgeManifest
    decisions: Sequence[DecisionRecord]
    progress: Sequence[ProgressRecord]


_LEDGER_READERS: dict[str, LedgerReader] = {
    "session-ledger": read_session_ledger,
    "decision-log": read_decision_ledger,
    "repo-map": read_repo_map,
    "progress-ledger": read_progress_ledger,
    "worktree-ledger": read_worktree_ledger,
    "integration-ledger": lambda path: read_model_ledger(path, IntegrationLedgerRecord),
    "notification-ledger": read_event_ledger,
    "validation-ledger": read_validation_ledger,
}


def import_codex_memory_bridge(
    layout: RuntimeLayout,
    compatibility_root: Path | None = None,
) -> CompatibilityBridgeManifest:
    """Import supported `.codex-memory` ledgers into canonical `.pydex/state`."""

    return import_codex_memory_bridge_state(layout, compatibility_root).manifest


def import_codex_memory_bridge_state(
    layout: RuntimeLayout,
    compatibility_root: Path | None = None,
) -> ImportedCompatibilityState:
    """Import compatibility ledgers and return the imported state bundle."""

    source_root = compatibility_root or layout.compatibility_root
    _validate_import_source(source_root)
    copied_ledgers: dict[str, int] = {}
    imported_ledgers: dict[str, SupportedLedgerRecords] = {}
    canonical_ledgers: dict[str, SupportedLedgerRecords] = {}

    for ledger_name, filename in CANONICAL_LEDGER_FILES.items():
        source_path = source_root / filename
        target_path = layout.ledger_path(ledger_name)
        imported_ledgers[ledger_name] = _read_compatible_ledger(ledger_name, source_path)
        canonical_ledgers[ledger_name] = _read_compatible_ledger(ledger_name, target_path)

    for ledger_name, canonical_records in canonical_ledgers.items():
        imported_records = imported_ledgers[ledger_name]
        if canonical_records and not _import_is_safe(canonical_records, imported_records):
            message = (
                "Refusing compatibility import because canonical `.pydex/state` already "
                f"contains divergent `{ledger_name}` history."
            )
            raise StateValidationError(message)

    copied_ledgers.update(
        {
            ledger_name: len(imported_records)
            for ledger_name, imported_records in imported_ledgers.items()
        }
    )
    manifest = CompatibilityBridgeManifest(
        generated_at=datetime.now(tz=UTC),
        mode="import_codex_memory",
        canonical_root=str(layout.state_root),
        compatibility_root=str(source_root),
        copied_ledgers=copied_ledgers,
        notes=["Compatibility import is explicit and opt-in."],
    )
    write_text_documents_atomically(
        [
            (
                layout.ledger_path(ledger_name),
                serialize_model_ledger(imported_records),
            )
            for ledger_name, imported_records in imported_ledgers.items()
        ]
        + [
            (
                layout.compatibility_manifest_path,
                manifest.model_dump_json(indent=2),
            )
        ]
    )
    return ImportedCompatibilityState(
        manifest=manifest,
        decisions=cast(Sequence[DecisionRecord], imported_ledgers["decision-log"]),
        progress=cast(Sequence[ProgressRecord], imported_ledgers["progress-ledger"]),
    )


def export_codex_memory_bridge(
    layout: RuntimeLayout,
    compatibility_root: Path | None = None,
) -> CompatibilityBridgeManifest:
    """Export canonical `.pydex/state` ledgers into a `.codex-memory` bridge."""

    ensure_runtime_layout(layout)
    target_root = compatibility_root or layout.compatibility_root
    target_root.mkdir(parents=True, exist_ok=True)
    copied_ledgers: dict[str, int] = {}

    exported_ledgers: dict[str, SupportedLedgerRecords] = {}
    for ledger_name, _filename in CANONICAL_LEDGER_FILES.items():
        source_path = layout.ledger_path(ledger_name)
        records = _read_compatible_ledger(ledger_name, source_path)
        exported_ledgers[ledger_name] = records
        copied_ledgers[ledger_name] = len(records)

    manifest = CompatibilityBridgeManifest(
        generated_at=datetime.now(tz=UTC),
        mode="export_codex_memory",
        canonical_root=str(layout.state_root),
        compatibility_root=str(target_root),
        copied_ledgers=copied_ledgers,
        notes=["Compatibility export is explicit and opt-in."],
    )
    write_text_documents_atomically(
        [
            (
                target_root / CANONICAL_LEDGER_FILES[ledger_name],
                serialize_model_ledger(records),
            )
            for ledger_name, records in exported_ledgers.items()
        ]
        + [
            (
                layout.compatibility_manifest_path,
                manifest.model_dump_json(indent=2),
            )
        ]
    )
    return manifest


def _read_compatible_ledger(ledger_name: str, path: Path) -> SupportedLedgerRecords:
    reader = _LEDGER_READERS.get(ledger_name)
    if reader is not None:
        return reader(path)
    message = f"Unsupported compatibility ledger: {ledger_name}"
    raise KeyError(message)


def _records_match(
    canonical_records: SupportedLedgerRecords,
    compatibility_records: SupportedLedgerRecords,
) -> bool:
    return _records_dump(canonical_records) == _records_dump(compatibility_records)


def _import_is_safe(
    canonical_records: SupportedLedgerRecords,
    compatibility_records: SupportedLedgerRecords,
) -> bool:
    if not canonical_records:
        return True
    if _records_match(canonical_records, compatibility_records):
        return True
    if len(compatibility_records) < len(canonical_records):
        return False

    canonical_dump = _records_dump(canonical_records)
    compatibility_dump = _records_dump(compatibility_records)
    return compatibility_dump[: len(canonical_dump)] == canonical_dump


def _validate_import_source(source_root: Path) -> None:
    if not source_root.exists():
        message = f"Compatibility source root does not exist: {source_root}"
        raise StateValidationError(message)

    missing_ledgers = [
        CANONICAL_LEDGER_FILES[ledger_name]
        for ledger_name in REQUIRED_IMPORT_LEDGERS
        if not (source_root / CANONICAL_LEDGER_FILES[ledger_name]).exists()
    ]
    if missing_ledgers:
        message = (
            "Compatibility source root is missing required ledgers: "
            + ", ".join(sorted(missing_ledgers))
        )
        raise StateValidationError(message)


def _records_dump(records: SupportedLedgerRecords) -> list[dict[str, object]]:
    """Return a stable JSON-compatible dump for record comparisons."""

    return [record.model_dump(mode="json") for record in records]
