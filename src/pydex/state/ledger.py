"""JSONL ledger IO and validation for canonical PyDex state."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, cast

from pydantic import BaseModel, TypeAdapter, ValidationError

from pydex.models.state import (
    DecisionRecord,
    EventLedgerRecord,
    ProgressRecord,
    RepoMapRecord,
    SessionRecord,
    ValidationEvidenceRecord,
    WorktreeLedgerRecord,
)

type JsonDict = dict[str, Any]
type JsonRow = tuple[int, JsonDict]

_REPLACE_RETRY_ATTEMPTS = 5
_REPLACE_RETRY_DELAY_SECONDS = 0.05


class StateValidationError(ValueError):
    """Raised when a canonical ledger row does not satisfy its schema."""


def read_jsonl_objects(path: Path) -> list[JsonRow]:
    """Read raw JSON objects from a JSONL file."""

    objects: list[JsonRow] = []
    if not path.exists():
        return objects

    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                loaded = json.loads(stripped)
            except json.JSONDecodeError as exc:
                message = f"Invalid JSON in {path} line {line_number}: {exc.msg}"
                raise StateValidationError(message) from exc
            if not isinstance(loaded, dict):
                message = f"Ledger row in {path} line {line_number} must be a JSON object."
                raise StateValidationError(message)
            objects.append((line_number, cast(JsonDict, loaded)))
    return objects


def read_model_ledger[ModelT: BaseModel](path: Path, model_type: type[ModelT]) -> list[ModelT]:
    """Read and validate a ledger of homogeneous rows."""

    rows = read_jsonl_objects(path)
    validated: list[ModelT] = []
    for line_number, row in rows:
        try:
            validated.append(model_type.model_validate(row))
        except ValidationError as exc:
            message = f"Invalid {model_type.__name__} row in {path} line {line_number}: {exc}"
            raise StateValidationError(message) from exc
    return validated


def read_progress_ledger(path: Path) -> list[ProgressRecord]:
    """Read and validate the progress ledger."""

    adapter: TypeAdapter[ProgressRecord] = TypeAdapter(ProgressRecord)
    rows = read_jsonl_objects(path)
    validated: list[ProgressRecord] = []
    for line_number, row in rows:
        try:
            validated.append(adapter.validate_python(row))
        except ValidationError as exc:
            message = f"Invalid progress-ledger row in {path} line {line_number}: {exc}"
            raise StateValidationError(message) from exc
    return validated


def write_model_ledger(path: Path, records: Sequence[BaseModel]) -> None:
    """Write validated rows back to a canonical JSONL ledger."""

    write_text_atomic(path, serialize_model_ledger(records))


def write_model_ledgers_atomically(
    ledgers: Sequence[tuple[Path, Sequence[BaseModel]]],
) -> None:
    """Write multiple JSONL ledgers with rollback if any replace fails."""

    write_text_documents_atomically(
        [(path, serialize_model_ledger(records)) for path, records in ledgers]
    )


def write_json_document(path: Path, payload: BaseModel) -> None:
    """Write a Pydantic document as formatted JSON."""

    write_text_atomic(path, payload.model_dump_json(indent=2))


def write_json_documents_atomically(documents: Sequence[tuple[Path, BaseModel]]) -> None:
    """Stage multiple JSON documents and replace them atomically per target."""

    write_text_documents_atomically(
        [
            (target_path, payload.model_dump_json(indent=2))
            for target_path, payload in documents
        ]
    )


def write_text_documents_atomically(documents: Sequence[tuple[Path, str]]) -> None:
    """Write multiple text files with rollback if any replace fails."""

    staged_paths: list[tuple[Path, Path]] = []
    backup_paths: list[tuple[Path | None, Path]] = []
    replaced_targets: list[Path] = []
    try:
        for target_path, payload in documents:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            staged_path = _write_temp_text(target_path, payload)
            staged_paths.append((staged_path, target_path))
            if target_path.exists():
                backup_paths.append(
                    (
                        _write_temp_text(
                            target_path,
                            target_path.read_text(encoding="utf-8"),
                        ),
                        target_path,
                    )
                )
            else:
                backup_paths.append((None, target_path))
        for staged_path, target_path in staged_paths:
            _replace_text_file(staged_path, target_path)
            replaced_targets.append(target_path)
    except Exception:
        for backup_path, target_path in reversed(backup_paths):
            if target_path not in replaced_targets:
                continue
            if backup_path is None:
                if target_path.exists():
                    target_path.unlink()
                continue
            _replace_text_file(backup_path, target_path)
        raise
    finally:
        for staged_path, _ in staged_paths:
            if staged_path.exists():
                staged_path.unlink()
        for backup_path, _ in backup_paths:
            if backup_path is not None and backup_path.exists():
                backup_path.unlink()


def write_text_atomic(path: Path, payload: str) -> None:
    """Write text to a target path via an atomic replace."""

    path.parent.mkdir(parents=True, exist_ok=True)
    staged_path = _write_temp_text(path, payload)
    try:
        _replace_text_file(staged_path, path)
    finally:
        if staged_path.exists():
            staged_path.unlink()


def _replace_text_file(source_path: Path, target_path: Path) -> None:
    """Replace one text file, retrying transient Windows permission races."""

    for attempt in range(_REPLACE_RETRY_ATTEMPTS):
        try:
            os.replace(source_path, target_path)
            return
        except PermissionError:
            if attempt == _REPLACE_RETRY_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_DELAY_SECONDS)


def _write_temp_text(target_path: Path, payload: str) -> Path:
    """Stage text in the target directory before replacing the real file."""

    target_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=target_path.parent,
        prefix=f".{target_path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        handle.write(payload)
        return Path(handle.name)


def serialize_model_ledger(records: Sequence[BaseModel]) -> str:
    """Serialize a ledger into canonical JSONL text."""

    lines = [json.dumps(record.model_dump(mode="json"), sort_keys=True) for record in records]
    payload = "\n".join(lines)
    if lines:
        payload += "\n"
    return payload


def read_decision_ledger(path: Path) -> list[DecisionRecord]:
    """Read the decision log."""

    return read_model_ledger(path, DecisionRecord)


def read_repo_map(path: Path) -> list[RepoMapRecord]:
    """Read the repo map."""

    return read_model_ledger(path, RepoMapRecord)


def read_session_ledger(path: Path) -> list[SessionRecord]:
    """Read the session ledger."""

    return read_model_ledger(path, SessionRecord)


def read_event_ledger(path: Path) -> list[EventLedgerRecord]:
    """Read a generic event ledger."""

    return read_model_ledger(path, EventLedgerRecord)


def read_worktree_ledger(path: Path) -> list[WorktreeLedgerRecord]:
    """Read the durable worktree lifecycle ledger."""

    adapter: TypeAdapter[WorktreeLedgerRecord] = TypeAdapter(WorktreeLedgerRecord)
    rows = read_jsonl_objects(path)
    validated: list[WorktreeLedgerRecord] = []
    for line_number, row in rows:
        try:
            validated.append(adapter.validate_python(row))
        except ValidationError as exc:
            message = f"Invalid worktree-ledger row in {path} line {line_number}: {exc}"
            raise StateValidationError(message) from exc
    return validated


def read_validation_ledger(path: Path) -> list[ValidationEvidenceRecord]:
    """Read the validation-evidence ledger."""

    return read_model_ledger(path, ValidationEvidenceRecord)
