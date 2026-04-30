"""Ledger IO tests for canonical PyDex state."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from pydex.models.state import CurrentIntentView, CurrentPlanView
from pydex.state.ledger import (
    StateValidationError,
    read_jsonl_objects,
    read_progress_ledger,
    read_repo_map,
    read_worktree_ledger,
    write_json_documents_atomically,
    write_text_atomic,
)


def test_read_jsonl_objects_rejects_invalid_json(tmp_path: Path) -> None:
    """Ledger parsing should fail loudly on invalid JSON rows."""

    ledger_path = tmp_path / "broken.jsonl"
    ledger_path.write_text("{not-valid-json}\n", encoding="utf-8")

    with pytest.raises(StateValidationError):
        read_jsonl_objects(ledger_path)


def test_read_jsonl_objects_rejects_non_object_rows(tmp_path: Path) -> None:
    """Canonical ledgers must be JSON objects, not arbitrary literals."""

    ledger_path = tmp_path / "broken.jsonl"
    ledger_path.write_text('"not-an-object"\n', encoding="utf-8")

    with pytest.raises(StateValidationError):
        read_jsonl_objects(ledger_path)


def test_read_progress_ledger_rejects_invalid_status_rows(tmp_path: Path) -> None:
    """Progress rows should be schema-validated through the discriminated union."""

    ledger_path = tmp_path / "progress.jsonl"
    ledger_path.write_text(
        (
            '{"timestamp":"2026-04-11T14:29:17-06:00","record_type":"work_status",'
            '"status":"done","summary":"missing work_id"}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(StateValidationError):
        read_progress_ledger(ledger_path)


def test_read_progress_ledger_rejects_unknown_fields(tmp_path: Path) -> None:
    """Canonical progress rows should be schema-strict, not extra-field tolerant."""

    ledger_path = tmp_path / "progress.jsonl"
    ledger_path.write_text(
        (
            '{"timestamp":"2026-04-11T14:29:17-06:00","record_type":"work_status",'
            '"work_id":"work-010-runtime-state","status":"done","summary":"ok",'
            '"unexpected":"should fail"}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(StateValidationError):
        read_progress_ledger(ledger_path)


def test_read_progress_ledger_reports_real_file_line_numbers(tmp_path: Path) -> None:
    """Validation errors should report physical JSONL line numbers, not filtered row indexes."""

    ledger_path = tmp_path / "progress.jsonl"
    ledger_path.write_text(
        (
            "\n"
            '{"timestamp":"2026-04-11T14:29:17-06:00","record_type":"work_status",'
            '"status":"done","summary":"missing work_id"}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(StateValidationError, match=r"line 2"):
        read_progress_ledger(ledger_path)


def test_read_repo_map_rejects_invalid_field_types(tmp_path: Path) -> None:
    """Repo-map rows should also be schema-strict with typed list fields."""

    ledger_path = tmp_path / "repo-map.jsonl"
    ledger_path.write_text(
        (
            '{"timestamp":"2026-04-11T14:29:17-06:00","entity_id":"repo-root",'
            '"kind":"repository","status":"current","path":".",'
            '"known_files":"should-be-a-list"}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(StateValidationError):
        read_repo_map(ledger_path)


def test_read_worktree_ledger_rejects_invalid_event_rows(tmp_path: Path) -> None:
    """Worktree lifecycle rows should enforce the typed event contract."""

    ledger_path = tmp_path / "worktree-ledger.jsonl"
    ledger_path.write_text(
        (
            '{"timestamp":"2026-04-12T10:00:00Z","worktree_id":"wt-1",'
            '"work_id":"work-055-team-orchestration","event":"provision",'
            '"status":"active","branch":"pydex/work-055","base_branch":"main"}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(StateValidationError):
        read_worktree_ledger(ledger_path)


def test_write_json_documents_atomically_rolls_back_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mid-sequence replace failure should restore the prior document set."""

    target_intent = tmp_path / "current-intent.json"
    target_plan = tmp_path / "current-plan.json"
    target_intent.write_text('{"version":"old-intent"}', encoding="utf-8")
    target_plan.write_text('{"version":"old-plan"}', encoding="utf-8")

    original_replace = os.replace
    replace_calls = {"count": 0}

    def flaky_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        destination = Path(dst)
        if destination.name.startswith("current-"):
            replace_calls["count"] += 1
            if replace_calls["count"] == 2:
                raise OSError("simulated replace failure")
        original_replace(src, dst)

    monkeypatch.setattr("pydex.state.ledger.os.replace", flaky_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        generated_at = datetime.fromisoformat("2026-04-11T17:46:25-06:00")
        write_json_documents_atomically(
            (
                (
                    target_intent,
                    CurrentIntentView(
                        generated_at=generated_at,
                        intent_id="intent-new",
                    ),
                ),
                (
                    target_plan,
                    CurrentPlanView(
                        generated_at=generated_at,
                        plan_revision="pydex-plan-r2",
                        packet_order=["work-010-runtime-state"],
                    ),
                ),
            )
        )

    assert json.loads(target_intent.read_text(encoding="utf-8")) == {"version": "old-intent"}
    assert json.loads(target_plan.read_text(encoding="utf-8")) == {"version": "old-plan"}


def test_write_text_atomic_retries_transient_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transient Windows replace lock should not fail the ledger write."""

    target = tmp_path / "validation-ledger.jsonl"
    original_replace = os.replace
    replace_calls = {"count": 0}

    def flaky_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        replace_calls["count"] += 1
        if replace_calls["count"] == 1:
            raise PermissionError("transient lock")
        original_replace(src, dst)

    monkeypatch.setattr("pydex.state.ledger.os.replace", flaky_replace)

    write_text_atomic(target, "ok\n")

    assert target.read_text(encoding="utf-8") == "ok\n"
    assert replace_calls["count"] == 2
