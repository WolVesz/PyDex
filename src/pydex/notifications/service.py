"""Best-effort notification service for PyDex runtime events."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from pydantic import BaseModel

from pydex.integration.models import IntegrationLedgerRecord
from pydex.models.state import EventLedgerRecord, StateSnapshot
from pydex.notifications.models import (
    NotificationDeliveryStatus,
    NotificationDetailRecord,
    NotificationEmitReport,
    NotificationEvent,
    NotificationHistoryReport,
    NotificationScanReport,
)
from pydex.review.models import ReviewPassRecord
from pydex.state.ledger import (
    StateValidationError,
    read_event_ledger,
    read_model_ledger,
    serialize_model_ledger,
    write_text_documents_atomically,
)
from pydex.state.service import RuntimeStateService

_WEBHOOK_ENV_VAR = "PYDEX_NOTIFICATION_WEBHOOK_URL"
_DELIVERY_TIMEOUT_SECONDS = 5.0
type NotificationDeliveryTarget = Literal["local_only", "webhook"]


@dataclass(frozen=True)
class NotificationLayout:
    """Resolved filesystem layout for PyDex notifications."""

    project_root: Path
    runtime_root: Path
    canonical_ledger_path: Path
    notifications_root: Path
    history_path: Path
    latest_event_path: Path
    latest_scan_path: Path


@dataclass(frozen=True)
class NotificationCandidate:
    """One notifiable event derived from current PyDex state."""

    event: NotificationEvent
    summary: str
    dedupe_key: str
    source_ref: str | None
    details: dict[str, object]


class NotificationService:
    """Emit and scan best-effort notifications from canonical PyDex state."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)
        runtime_layout = self.runtime.layout
        self.layout = NotificationLayout(
            project_root=runtime_layout.project_root,
            runtime_root=runtime_layout.runtime_root,
            canonical_ledger_path=runtime_layout.ledger_path("notification-ledger"),
            notifications_root=runtime_layout.runtime_root / "notifications",
            history_path=runtime_layout.runtime_root / "notifications" / "history.jsonl",
            latest_event_path=runtime_layout.runtime_root / "notifications" / "latest-event.json",
            latest_scan_path=runtime_layout.runtime_root / "notifications" / "latest-scan.json",
        )

    def emit(
        self,
        *,
        event: NotificationEvent,
        summary: str,
        status: str | None = None,
        details: dict[str, object] | None = None,
        dedupe_key: str | None = None,
        source_ref: str | None = None,
        webhook_url: str | None = None,
        warnings: Sequence[str] | None = None,
    ) -> NotificationEmitReport:
        """Emit one best-effort notification and persist its durable artifacts."""

        self.runtime.ensure_layout()
        self._ensure_notification_layout()
        report, canonical_rows, history = self._emit_with_state(
            event=event,
            summary=summary,
            status=status,
            details=details,
            dedupe_key=dedupe_key,
            source_ref=source_ref,
            webhook_url=webhook_url,
            warnings=warnings,
            canonical_rows=self._read_canonical_rows(),
            history=self._read_history(),
            delivery_mode="auto",
        )
        self._persist_scan_outputs(
            canonical_rows=canonical_rows,
            history=history,
            latest_event_report=report,
            latest_scan_report=None,
        )
        return report

    def scan(
        self,
        *,
        webhook_url: str | None = None,
        delivery_mode: Literal["auto", "local_only"] = "auto",
    ) -> NotificationScanReport:
        """Scan current PyDex runtime state and emit relevant notifications."""

        notes = [
            "Blocked states, user-decision checkpoints, merge conflicts, and clean QA "
            "passes are scanned from canonical runtime state.",
            "Notification delivery is best-effort and never required for workflow correctness.",
        ]
        try:
            snapshot = self.runtime.derive_current_views_read_only()
            candidates = self._notification_candidates(snapshot)
        except (FileNotFoundError, StateValidationError, ValueError) as exc:
            report = NotificationScanReport(
                status="blocked",
                project_root=str(self.layout.project_root),
                detected_count=0,
                emitted_count=0,
                deduped_count=0,
                reports=[],
                blocked_reasons=[str(exc)],
                warnings=[],
                notes=notes,
                latest_scan_path=str(self.layout.latest_scan_path),
            )
            if self.layout.runtime_root.exists():
                self._ensure_notification_layout()
                self._persist_json(self.layout.latest_scan_path, report)
            return report

        self._ensure_notification_layout()
        if not candidates:
            report = NotificationScanReport(
                status="clean",
                project_root=str(self.layout.project_root),
                detected_count=0,
                emitted_count=0,
                deduped_count=0,
                reports=[],
                blocked_reasons=[],
                warnings=[],
                notes=notes,
                latest_scan_path=str(self.layout.latest_scan_path),
            )
            self._persist_json(self.layout.latest_scan_path, report)
            return report

        canonical_rows = self._read_canonical_rows()
        history = self._read_history()
        reports: list[NotificationEmitReport] = []
        warnings: list[str] = []
        emitted_count = 0
        deduped_count = 0
        for candidate in candidates:
            report, canonical_rows, history = self._emit_with_state(
                event=candidate.event,
                summary=candidate.summary,
                status=None,
                details=candidate.details,
                dedupe_key=candidate.dedupe_key,
                source_ref=candidate.source_ref,
                webhook_url=webhook_url,
                warnings=None,
                canonical_rows=canonical_rows,
                history=history,
                delivery_mode=delivery_mode,
            )
            reports.append(report)
            warnings.extend(report.warnings)
            if report.status == "emitted":
                emitted_count += 1
            else:
                deduped_count += 1

        scan_status = "emitted" if emitted_count else "deduped_only"
        scan_report = NotificationScanReport(
            status=scan_status,
            project_root=str(self.layout.project_root),
            detected_count=len(candidates),
            emitted_count=emitted_count,
            deduped_count=deduped_count,
            reports=reports,
            blocked_reasons=[],
            warnings=_dedupe_preserve_order(warnings),
            notes=notes,
            latest_scan_path=str(self.layout.latest_scan_path),
        )
        self._persist_scan_outputs(
            canonical_rows=canonical_rows,
            history=history,
            latest_event_report=reports[-1] if reports else None,
            latest_scan_report=scan_report,
        )
        return scan_report

    def history(self, *, limit: int = 10) -> NotificationHistoryReport:
        """Return recent durable detailed notification history."""

        entries = list(reversed(self._read_history()))[:limit]
        return NotificationHistoryReport(
            project_root=str(self.layout.project_root),
            entries=entries,
        )

    def _ensure_notification_layout(self) -> None:
        self.layout.notifications_root.mkdir(parents=True, exist_ok=True)
        self.layout.history_path.touch(exist_ok=True)

    def _notification_candidates(self, snapshot: StateSnapshot) -> list[NotificationCandidate]:
        candidates: list[NotificationCandidate] = []
        blockers_source = self.runtime.layout.current_view_path("current-blockers")
        intent_source = self.runtime.layout.current_view_path("current-intent")
        for blocker in snapshot.blockers.blockers:
            candidates.append(
                NotificationCandidate(
                    event="blocked_state",
                    summary=f"{blocker.work_id} is blocked: {blocker.summary}",
                    dedupe_key=f"blocked:{blocker.work_id}:{blocker.summary}",
                    source_ref=str(blockers_source),
                    details={
                        "work_id": blocker.work_id,
                        "source_timestamp": blocker.source_timestamp.isoformat(),
                    },
                )
            )
        for index, question in enumerate(snapshot.intent.open_questions, start=1):
            candidates.append(
                NotificationCandidate(
                    event="user_decision_checkpoint",
                    summary=f"User decision needed: {question}",
                    dedupe_key=(
                        f"user-decision:{snapshot.intent.plan_revision}:{index}:{question}"
                    ),
                    source_ref=str(intent_source),
                    details={
                        "plan_revision": snapshot.intent.plan_revision,
                        "question_index": index,
                    },
                )
            )

        for conflicted_integration in self._current_conflicted_integrations():
            candidates.append(
                NotificationCandidate(
                    event="merge_conflict",
                    summary=f"{conflicted_integration.work_id} has a recorded merge conflict.",
                    dedupe_key=f"merge-conflict:{conflicted_integration.integration_id}",
                    source_ref=str(
                        self.runtime.layout.ledger_path("integration-ledger")
                    ),
                    details={
                        "work_id": conflicted_integration.work_id,
                        "conflict_paths": conflicted_integration.conflict_paths,
                        "integration_strategy": conflicted_integration.integration_strategy,
                    },
                )
            )

        for clean_review in self._current_clean_reviews():
            candidates.append(
                NotificationCandidate(
                    event="qa_clean",
                    summary=(
                        f"Review pass {clean_review.pass_number} for "
                        f"{clean_review.work_id} is clean."
                    ),
                    dedupe_key=f"qa-clean:{clean_review.pass_id}",
                    source_ref=str(
                        self.runtime.layout.runtime_root / "review" / "pass-history.jsonl"
                    ),
                    details={
                        "work_id": clean_review.work_id,
                        "pass_number": clean_review.pass_number,
                        "summary": clean_review.summary,
                    },
                )
            )
        return candidates

    def _emit_with_state(
        self,
        *,
        event: NotificationEvent,
        summary: str,
        status: str | None,
        details: dict[str, object] | None,
        dedupe_key: str | None,
        source_ref: str | None,
        webhook_url: str | None,
        warnings: Sequence[str] | None,
        canonical_rows: list[EventLedgerRecord],
        history: list[NotificationDetailRecord],
        delivery_mode: Literal["auto", "local_only"],
    ) -> tuple[NotificationEmitReport, list[EventLedgerRecord], list[NotificationDetailRecord]]:
        resolved_dedupe_key = dedupe_key or _default_dedupe_key(event=event, summary=summary)
        existing = _latest_matching_record(
            history,
            event=event,
            dedupe_key=resolved_dedupe_key,
            summary=summary,
        )
        if existing is not None:
            return (
                NotificationEmitReport(
                    status="deduped",
                    project_root=str(self.layout.project_root),
                    event=event,
                    summary=summary,
                    dedupe_key=resolved_dedupe_key,
                    notification_id=existing.notification_id,
                    canonical_ledger_path=str(self.layout.canonical_ledger_path),
                    history_path=str(self.layout.history_path),
                    latest_event_path=str(self.layout.latest_event_path),
                    delivery_status=existing.delivery_status,
                    warnings=list(warnings or []),
                    notes=["A matching notification already exists in durable history."],
                ),
                canonical_rows,
                history,
            )

        warning_list = list(warnings or [])
        if delivery_mode == "local_only":
            delivery_status: NotificationDeliveryStatus = "local_only"
            delivery_target: NotificationDeliveryTarget = "local_only"
            delivery_warnings: list[str] = []
        else:
            delivery_status, delivery_target, delivery_warnings = self._deliver(
                webhook_url=webhook_url,
                payload={
                    "event": event,
                    "summary": summary,
                    "status": status,
                    "details": details or {},
                    "source_ref": source_ref,
                    "project_root": str(self.layout.project_root),
                },
            )
        warning_list.extend(delivery_warnings)
        timestamp = _utc_now()
        notification_id = _notification_id(event)
        updated_canonical_rows = list(canonical_rows)
        updated_history = list(history)
        updated_canonical_rows.append(
            EventLedgerRecord(
                timestamp=timestamp,
                event=event,
                status=delivery_status if status is None else status,
                summary=summary,
            )
        )
        updated_history.append(
            NotificationDetailRecord(
                timestamp=timestamp,
                notification_id=notification_id,
                event=event,
                emit_status="emitted",
                delivery_status=delivery_status,
                summary=summary,
                dedupe_key=resolved_dedupe_key,
                source_ref=source_ref,
                delivery_target=delivery_target,
                details=dict(details or {}),
                warnings=warning_list,
            )
        )
        return (
            NotificationEmitReport(
                status="emitted",
                project_root=str(self.layout.project_root),
                event=event,
                summary=summary,
                dedupe_key=resolved_dedupe_key,
                notification_id=notification_id,
                canonical_ledger_path=str(self.layout.canonical_ledger_path),
                history_path=str(self.layout.history_path),
                latest_event_path=str(self.layout.latest_event_path),
                delivery_status=delivery_status,
                warnings=warning_list,
                notes=[
                    "Notifications are best-effort and do not participate in workflow correctness.",
                ],
            ),
            updated_canonical_rows,
            updated_history,
        )

    def _current_conflicted_integrations(self) -> list[IntegrationLedgerRecord]:
        history_path = self.runtime.layout.ledger_path("integration-ledger")
        if not history_path.exists():
            return []
        entries = read_model_ledger(history_path, IntegrationLedgerRecord)
        latest_by_work_id: dict[str, IntegrationLedgerRecord] = {}
        for entry in entries:
            latest_by_work_id[entry.work_id] = entry
        return sorted(
            [entry for entry in latest_by_work_id.values() if entry.outcome == "conflicted"],
            key=lambda entry: (entry.timestamp, entry.work_id),
        )

    def _current_clean_reviews(self) -> list[ReviewPassRecord]:
        history_path = self.runtime.layout.runtime_root / "review" / "pass-history.jsonl"
        if not history_path.exists():
            return []
        entries = read_model_ledger(history_path, ReviewPassRecord)
        latest_by_work_id: dict[str, ReviewPassRecord] = {}
        for entry in entries:
            latest_by_work_id[entry.work_id] = entry
        return sorted(
            (entry for entry in latest_by_work_id.values() if entry.status == "clean"),
            key=lambda entry: (entry.timestamp, entry.work_id),
        )

    def _deliver(
        self,
        *,
        webhook_url: str | None,
        payload: dict[str, object],
    ) -> tuple[NotificationDeliveryStatus, NotificationDeliveryTarget, list[str]]:
        resolved_webhook = (webhook_url or os.getenv(_WEBHOOK_ENV_VAR, "")).strip()
        if not resolved_webhook:
            return "local_only", "local_only", []
        try:
            request = Request(
                resolved_webhook,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=_DELIVERY_TIMEOUT_SECONDS):
                return "delivered", "webhook", []
        except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
            _ = exc
            return (
                "delivery_failed",
                "webhook",
                ["Webhook delivery failed and was downgraded to local-only logging."],
            )

    def _persist_scan_outputs(
        self,
        *,
        canonical_rows: Sequence[BaseModel],
        history: Sequence[BaseModel],
        latest_event_report: NotificationEmitReport | None,
        latest_scan_report: NotificationScanReport | None,
    ) -> None:
        documents: list[tuple[Path, str]] = [
            (
                self.layout.canonical_ledger_path,
                serialize_model_ledger(canonical_rows),
            ),
            (
                self.layout.history_path,
                serialize_model_ledger(history),
            ),
        ]
        if latest_event_report is not None:
            documents.append(
                (
                    self.layout.latest_event_path,
                    latest_event_report.model_dump_json(indent=2),
                )
            )
        if latest_scan_report is not None:
            documents.append(
                (
                    self.layout.latest_scan_path,
                    latest_scan_report.model_dump_json(indent=2),
                )
            )
        write_text_documents_atomically(documents)

    def _persist_json(self, path: Path, payload: BaseModel) -> None:
        write_text_documents_atomically([(path, payload.model_dump_json(indent=2))])

    def _read_canonical_rows(self) -> list[EventLedgerRecord]:
        if not self.layout.canonical_ledger_path.exists():
            return []
        return read_event_ledger(self.layout.canonical_ledger_path)

    def _read_history(self) -> list[NotificationDetailRecord]:
        if not self.layout.history_path.exists():
            return []
        return read_model_ledger(self.layout.history_path, NotificationDetailRecord)


def _latest_matching_record(
    history: Sequence[NotificationDetailRecord],
    *,
    event: NotificationEvent,
    dedupe_key: str,
    summary: str,
) -> NotificationDetailRecord | None:
    """Return the latest matching durable notification record."""

    for entry in reversed(history):
        if entry.event != event:
            continue
        if entry.dedupe_key != dedupe_key:
            continue
        if entry.summary != summary:
            continue
        return entry
    return None


def _default_dedupe_key(*, event: NotificationEvent, summary: str) -> str:
    """Return the default dedupe key for a notification."""

    return f"{event}:{summary}"


def _notification_id(event: NotificationEvent) -> str:
    """Build a durable-enough notification identifier."""

    return (
        f"note-{event}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _dedupe_preserve_order(entries: Sequence[str]) -> list[str]:
    """Return unique warning strings in first-seen order."""

    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        if not entry or entry in seen:
            continue
        seen.add(entry)
        ordered.append(entry)
    return ordered


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
