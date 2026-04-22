"""Service tests for PyDex notifications."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError

import pytest

from pydex.integration.models import IntegrationLedgerRecord
from pydex.notifications.models import (
    NotificationDetailRecord,
    NotificationEmitReport,
    NotificationHistoryReport,
    NotificationScanReport,
)
from pydex.notifications.service import (
    NotificationService,
    _dedupe_preserve_order,
    _default_dedupe_key,
    _latest_matching_record,
)
from pydex.review.models import ReviewPassRecord
from pydex.state.ledger import (
    read_event_ledger,
    read_model_ledger,
    write_model_ledgers_atomically,
)

from .conftest import seed_notification_runtime


def test_emit_appends_canonical_event_and_detail_history(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Emit should write a canonical event row plus a richer local history record."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    report = NotificationService().emit(
        event="custom",
        summary="Session ended cleanly.",
        details={"phase": "work-070"},
    )

    assert report.status == "emitted"
    canonical = read_event_ledger(
        notification_repo / ".pydex" / "state" / "notification-ledger.jsonl"
    )
    assert canonical[0].event == "custom"
    assert canonical[0].status == "local_only"
    history = read_model_ledger(
        notification_repo / ".pydex" / "notifications" / "history.jsonl",
        NotificationDetailRecord,
    )
    assert history[0].details["phase"] == "work-070"


def test_emit_dedupes_matching_event(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated matching emits should reuse the existing durable notification."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = NotificationService()

    first = service.emit(event="custom", summary="Session ended cleanly.")
    second = service.emit(event="custom", summary="Session ended cleanly.")

    assert first.status == "emitted"
    assert second.status == "deduped"
    history = read_model_ledger(
        notification_repo / ".pydex" / "notifications" / "history.jsonl",
        NotificationDetailRecord,
    )
    assert len(history) == 1


def test_scan_surfaces_blocked_question_conflict_and_clean_review(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan should emit the full expected event set from canonical state."""

    seed_notification_runtime(
        notification_repo,
        blocked=True,
        open_question=True,
        review_clean=True,
        merge_conflict=True,
    )
    monkeypatch.chdir(notification_repo)

    report = NotificationService().scan()

    assert report.status == "emitted"
    assert report.detected_count == 4
    assert report.emitted_count == 4
    history = read_model_ledger(
        notification_repo / ".pydex" / "notifications" / "history.jsonl",
        NotificationDetailRecord,
    )
    assert [entry.event for entry in history] == [
        "blocked_state",
        "user_decision_checkpoint",
        "merge_conflict",
        "qa_clean",
    ]


def test_scan_surfaces_all_current_conflicts_and_clean_reviews(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan should emit every current conflicted integration and clean review."""

    seed_notification_runtime(notification_repo, review_clean=True, merge_conflict=True)
    monkeypatch.chdir(notification_repo)
    runtime = NotificationService(notification_repo).runtime
    timestamp = datetime.now(tz=UTC)
    review_history_path = notification_repo / ".pydex" / "review" / "pass-history.jsonl"
    integration_history_path = runtime.layout.ledger_path("integration-ledger")
    write_model_ledgers_atomically(
        [
            (
                review_history_path,
                [
                    *read_model_ledger(review_history_path, ReviewPassRecord),
                    ReviewPassRecord(
                        timestamp=timestamp,
                        pass_id="review-pass-work-080",
                        work_id="work-080-mcp-state-tooling",
                        plan_revision="plan-r1",
                        status="clean",
                        pass_number=1,
                        summary="MCP review is clean.",
                        in_scope_finding_ids=[],
                        out_of_scope_finding_ids=[],
                        reviewer_roles=["Testing Expert"],
                        latest_pass_path=str(
                            notification_repo / ".pydex" / "review" / "latest-pass.json"
                        ),
                    ),
                ],
            ),
            (
                integration_history_path,
                [
                    *read_model_ledger(integration_history_path, IntegrationLedgerRecord),
                    IntegrationLedgerRecord(
                        timestamp=timestamp,
                        integration_id="int-work-080-conflict",
                        work_id="work-080-mcp-state-tooling",
                        outcome="conflicted",
                        summary="Another conflict recorded.",
                        branch="codex/work-080",
                        base_branch="main",
                        merge_priority="normal",
                        integration_strategy="merge",
                        provenance=["manual merge dry run"],
                        conflict_paths=["src/pydex/mcp/service.py"],
                        notes=[],
                    ),
                ],
            ),
        ]
    )

    report = NotificationService().scan()

    assert report.status == "emitted"
    assert report.detected_count == 4
    history = read_model_ledger(
        notification_repo / ".pydex" / "notifications" / "history.jsonl",
        NotificationDetailRecord,
    )
    assert [entry.event for entry in history] == [
        "merge_conflict",
        "merge_conflict",
        "qa_clean",
        "qa_clean",
    ]


def test_scan_dedupes_repeated_candidates(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated scans should report deduped-only when state has not changed."""

    seed_notification_runtime(
        notification_repo,
        blocked=True,
        open_question=True,
        review_clean=True,
        merge_conflict=True,
    )
    monkeypatch.chdir(notification_repo)
    service = NotificationService()

    first = service.scan()
    second = service.scan()

    assert first.status == "emitted"
    assert second.status == "deduped_only"
    assert second.emitted_count == 0
    assert second.deduped_count == 4


def test_scan_ignores_resolved_merge_conflict(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolved integration outcomes should not keep emitting stale conflict events."""

    seed_notification_runtime(notification_repo, merge_conflict=True)
    monkeypatch.chdir(notification_repo)
    runtime = NotificationService(notification_repo).runtime
    timestamp = datetime.now(tz=UTC)
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("integration-ledger"),
                [
                    *read_model_ledger(
                        runtime.layout.ledger_path("integration-ledger"),
                        IntegrationLedgerRecord,
                    ),
                    IntegrationLedgerRecord(
                        timestamp=timestamp,
                        integration_id="int-work-070-merged",
                        work_id="work-070-hooks-and-notifications",
                        outcome="merged",
                        summary="Conflict resolved and merged.",
                        branch="codex/work-070",
                        base_branch="main",
                        merge_priority="normal",
                        integration_strategy="merge",
                        provenance=["manual merge"],
                        conflict_paths=[],
                        notes=[],
                    )
                ],
            )
        ]
    )

    report = NotificationService().scan()

    assert report.status == "clean"
    assert report.detected_count == 0


def test_scan_ignores_stale_clean_review_signal(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later non-clean review pass should suppress a stale clean notification."""

    seed_notification_runtime(notification_repo, review_clean=True)
    monkeypatch.chdir(notification_repo)
    review_history_path = notification_repo / ".pydex" / "review" / "pass-history.jsonl"
    existing = read_model_ledger(review_history_path, ReviewPassRecord)
    write_model_ledgers_atomically(
        [
            (
                review_history_path,
                [
                    *existing,
                    ReviewPassRecord(
                        timestamp=datetime.now(tz=UTC),
                        pass_id="review-pass-2",
                        work_id="work-070-hooks-and-notifications",
                        plan_revision="plan-r1",
                        status="needs_fixes",
                        pass_number=2,
                        summary="Follow-up pass found regressions.",
                        in_scope_finding_ids=["fix-1"],
                        out_of_scope_finding_ids=[],
                        reviewer_roles=["Testing Expert"],
                        latest_pass_path=str(
                            notification_repo / ".pydex" / "review" / "latest-pass.json"
                        ),
                    )
                ],
            )
        ]
    )

    report = NotificationService().scan()

    assert report.status == "clean"
    assert report.detected_count == 0


def test_emit_downgrades_webhook_failure_without_blocking(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Webhook delivery failures should degrade to local-only warnings."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    def fake_urlopen(*_args: object, **_kwargs: object) -> object:
        raise URLError("network down")

    monkeypatch.setattr("pydex.notifications.service.urlopen", fake_urlopen)

    report = NotificationService().emit(
        event="session_end",
        summary="Session ended cleanly.",
        webhook_url="https://example.test/hook",
    )

    assert report.status == "emitted"
    assert report.delivery_status == "delivery_failed"
    assert report.warnings
    assert "network down" not in report.warnings[0]


def test_scan_returns_blocked_when_review_history_is_malformed(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed external artifacts should fail closed for direct notification scans."""

    seed_notification_runtime(notification_repo, review_clean=True)
    monkeypatch.chdir(notification_repo)
    review_history_path = notification_repo / ".pydex" / "review" / "pass-history.jsonl"
    review_history_path.write_text("{bad json}\n", encoding="utf-8")

    report = NotificationService().scan()

    assert report.status == "blocked"
    assert report.blocked_reasons


def test_scan_returns_clean_when_no_candidates_exist(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scan should return clean when canonical state has no notifiable signals."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    report = NotificationService().scan()

    assert report.status == "clean"
    assert report.detected_count == 0


def test_scan_does_not_bootstrap_runtime_state_for_uninitialized_repo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read-only notification scans should not fabricate canonical runtime state."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    report = NotificationService().scan()

    assert report.status == "blocked"
    assert not (tmp_path / ".pydex").exists()


def test_history_returns_recent_entries(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """History should return recent detailed notification records."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = NotificationService()
    service.emit(event="custom", summary="One")
    service.emit(event="session_end", summary="Two")

    report = service.history(limit=1)

    assert len(report.entries) == 1
    assert report.entries[0].summary == "Two"


def test_emit_records_successful_webhook_delivery(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Successful webhook delivery should record a delivered status."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    class FakeResponse:
        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def fake_urlopen(*_args: object, **_kwargs: object) -> FakeResponse:
        return FakeResponse()

    monkeypatch.setattr("pydex.notifications.service.urlopen", fake_urlopen)

    report = NotificationService().emit(
        event="session_end",
        summary="Session ended cleanly.",
        webhook_url="https://example.test/hook",
    )

    assert report.delivery_status == "delivered"


def test_private_notification_helpers_cover_matching_and_dedupe() -> None:
    """Private notification helpers should behave deterministically."""

    record = NotificationDetailRecord(
        timestamp=datetime.now(tz=UTC),
        notification_id="note-1",
        event="custom",
        emit_status="emitted",
        delivery_status="local_only",
        summary="Hello",
        dedupe_key="custom:Hello",
    )

    assert _default_dedupe_key(event="custom", summary="Hello") == "custom:Hello"
    assert (
        _latest_matching_record(
            [record],
            event="custom",
            dedupe_key="custom:Hello",
            summary="Hello",
        )
        is record
    )
    assert (
        _latest_matching_record(
            [record],
            event="custom",
            dedupe_key="custom:Hello",
            summary="Different",
        )
        is None
    )
    assert _dedupe_preserve_order(["a", "a", "", "b"]) == ["a", "b"]


def test_notification_models_render_json_and_text() -> None:
    """Notification report models should render JSON-compatible and text views."""

    emit_report = NotificationEmitReport(
        status="emitted",
        project_root="C:/repo",
        event="custom",
        summary="Hello",
        dedupe_key="custom:Hello",
        notification_id="note-1",
        canonical_ledger_path="C:/repo/.pydex/state/notification-ledger.jsonl",
        history_path="C:/repo/.pydex/notifications/history.jsonl",
        latest_event_path="C:/repo/.pydex/notifications/latest-event.json",
        delivery_status="local_only",
    )
    scan_report = NotificationScanReport(
        status="clean",
        project_root="C:/repo",
        detected_count=0,
        emitted_count=0,
        deduped_count=0,
        latest_scan_path="C:/repo/.pydex/notifications/latest-scan.json",
    )
    history_report = NotificationHistoryReport(project_root="C:/repo", entries=[])

    assert emit_report.as_dict()["event"] == "custom"
    assert any(line.startswith("status=") for line in emit_report.as_lines())
    assert scan_report.as_dict()["status"] == "clean"
    assert any(line.startswith("project_root=") for line in scan_report.as_lines())
    assert history_report.as_dict()["entries"] == []
    assert history_report.as_lines() == ["project_root=C:/repo"]
