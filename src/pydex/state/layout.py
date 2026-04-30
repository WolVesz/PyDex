"""Filesystem layout for canonical PyDex runtime state."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydex.paths import find_project_root, runtime_owner_root

CANONICAL_LEDGER_FILES: dict[str, str] = {
    "session-ledger": "session-ledger.jsonl",
    "decision-log": "decision-log.jsonl",
    "repo-map": "repo-map.jsonl",
    "progress-ledger": "progress-ledger.jsonl",
    "worktree-ledger": "worktree-ledger.jsonl",
    "integration-ledger": "integration-ledger.jsonl",
    "notification-ledger": "notification-ledger.jsonl",
    "validation-ledger": "validation-ledger.jsonl",
}

CURRENT_VIEW_FILES: dict[str, str] = {
    "current-intent": "current-intent.json",
    "current-plan": "current-plan.json",
    "current-work": "current-work.json",
    "current-blockers": "current-blockers.json",
}


@dataclass(frozen=True)
class RuntimeLayout:
    """Resolved runtime-state paths for a PyDex project."""

    project_root: Path
    runtime_owner_root: Path
    runtime_root: Path
    state_root: Path
    current_root: Path
    compatibility_root: Path
    compatibility_manifest_path: Path

    def ledger_path(self, ledger_name: str) -> Path:
        """Return the path for a canonical ledger."""

        return self.state_root / CANONICAL_LEDGER_FILES[ledger_name]

    def current_view_path(self, view_name: str) -> Path:
        """Return the path for a derived current-state view."""

        return self.current_root / CURRENT_VIEW_FILES[view_name]


def build_runtime_layout(
    start: Path | None = None,
    *,
    allow_uninitialized: bool = False,
) -> RuntimeLayout:
    """Resolve the runtime layout for the active project."""

    project_root = find_project_root(start, allow_uninitialized=allow_uninitialized)
    owner_root = runtime_owner_root(
        project_root,
        allow_uninitialized=allow_uninitialized,
    )
    runtime_root = owner_root / ".pydex"
    state_root = runtime_root / "state"
    current_root = runtime_root / "current"
    compatibility_root = owner_root / ".codex-memory"
    compatibility_manifest_path = state_root / "compatibility-bridge.json"
    return RuntimeLayout(
        project_root=project_root,
        runtime_owner_root=owner_root,
        runtime_root=runtime_root,
        state_root=state_root,
        current_root=current_root,
        compatibility_root=compatibility_root,
        compatibility_manifest_path=compatibility_manifest_path,
    )


def ensure_runtime_layout(layout: RuntimeLayout) -> RuntimeLayout:
    """Create the canonical runtime-state directories and empty ledgers."""

    layout.state_root.mkdir(parents=True, exist_ok=True)
    layout.current_root.mkdir(parents=True, exist_ok=True)
    for ledger_name in CANONICAL_LEDGER_FILES:
        layout.ledger_path(ledger_name).touch(exist_ok=True)
    return layout
