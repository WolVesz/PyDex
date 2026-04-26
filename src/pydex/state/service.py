"""Service layer for canonical PyDex runtime state."""

from __future__ import annotations

from pathlib import Path

from pydex.models.state import CompatibilityBridgeManifest, StateSnapshot
from pydex.state.compatibility import (
    export_codex_memory_bridge,
    import_codex_memory_bridge_state,
)
from pydex.state.layout import RuntimeLayout, build_runtime_layout, ensure_runtime_layout
from pydex.state.ledger import (
    read_decision_ledger,
    read_progress_ledger,
    write_json_documents_atomically,
)
from pydex.state.replay import derive_current_views


class RuntimeStateService:
    """Facade for canonical runtime-state setup, replay, and compatibility bridging."""

    def __init__(self, start: Path | None = None, *, allow_uninitialized: bool = False):
        self.layout = build_runtime_layout(start, allow_uninitialized=allow_uninitialized)

    def ensure_layout(self) -> RuntimeLayout:
        """Create the canonical runtime-state layout if it does not exist yet."""

        return ensure_runtime_layout(self.layout)

    def derive_current_views(self) -> StateSnapshot:
        """Derive current-state views from the canonical ledgers."""

        self.ensure_layout()
        return self._derive_current_views_from_existing_ledgers()

    def derive_current_views_read_only(self) -> StateSnapshot:
        """Derive current-state views without creating runtime directories or ledgers."""

        if not self.layout.state_root.is_dir():
            raise ValueError(
                "Canonical runtime state is not initialized. Run `pydex setup` or a "
                "PyDex workflow that writes runtime state before serving MCP reads."
            )
        decision_path = self.layout.ledger_path("decision-log")
        progress_path = self.layout.ledger_path("progress-ledger")
        if not decision_path.is_file() or not progress_path.is_file():
            raise ValueError(
                "Canonical runtime ledgers are incomplete. Repair `.pydex/state` before "
                "serving MCP reads."
            )
        return self._derive_current_views_from_existing_ledgers()

    def write_current_views(self) -> StateSnapshot:
        """Derive and write the current-state views to `.pydex/current`."""

        snapshot = self.derive_current_views()
        self._write_snapshot(snapshot)
        return snapshot

    def bootstrap_from_codex_memory(self, compatibility_root: Path | None = None) -> StateSnapshot:
        """Seed canonical state from `.codex-memory` and write current views."""

        imported_state = import_codex_memory_bridge_state(self.layout, compatibility_root)
        snapshot = derive_current_views(imported_state.decisions, imported_state.progress)
        self._write_snapshot(snapshot)
        return snapshot

    def export_codex_memory_bridge(
        self,
        compatibility_root: Path | None = None,
    ) -> CompatibilityBridgeManifest:
        """Explicitly export canonical state into a `.codex-memory` bridge."""

        return export_codex_memory_bridge(self.layout, compatibility_root)

    def _write_snapshot(self, snapshot: StateSnapshot) -> None:
        """Persist a derived snapshot into `.pydex/current`."""

        write_json_documents_atomically(
            (
                (self.layout.current_view_path("current-intent"), snapshot.intent),
                (self.layout.current_view_path("current-plan"), snapshot.plan),
                (self.layout.current_view_path("current-work"), snapshot.work),
                (self.layout.current_view_path("current-blockers"), snapshot.blockers),
            )
        )

    def _derive_current_views_from_existing_ledgers(self) -> StateSnapshot:
        """Derive current-state views from the existing canonical ledgers."""

        decisions = read_decision_ledger(self.layout.ledger_path("decision-log"))
        progress = read_progress_ledger(self.layout.ledger_path("progress-ledger"))
        return derive_current_views(decisions, progress)
