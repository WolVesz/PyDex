"""Project-local hook management for PyDex."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO, TextIOWrapper
from pathlib import Path

from pydantic import ValidationError

from pydex.assets.service import AssetInstallError, AssetInstallService
from pydex.hooks.models import (
    HookInstallManifest,
    HookManagedFile,
    HookOperationReport,
    HookPostToolUseReport,
)
from pydex.notifications.service import NotificationService
from pydex.paths import project_runtime_root, require_auxiliary_operator_python
from pydex.state.ledger import write_text_documents_atomically

_HOOK_MATCHER = "Write|Edit|MultiEdit|ShellCommand"
_HOOK_EVENT = "PostToolUse"
_HOOK_MANAGED_PATHS = frozenset({"hooks.json"})


@dataclass(frozen=True)
class HookLayout:
    """Resolved filesystem layout for project-local hook management."""

    project_root: Path
    runtime_root: Path
    hook_state_root: Path
    manifest_path: Path
    project_hook_root: Path
    hooks_json_path: Path


@dataclass(frozen=True)
class RenderedHookFile:
    """One managed hook file ready for materialization."""

    relative_path: str
    target_path: Path
    content: str


class HookService:
    """Install, remove, inspect, and run project-local observational hooks."""

    def __init__(self, start: Path | None = None):
        asset_service = AssetInstallService(start)
        self.asset_service = asset_service
        asset_layout = asset_service.layout
        runtime_root = project_runtime_root(asset_layout.project_root)
        self.layout = HookLayout(
            project_root=asset_layout.project_root,
            runtime_root=runtime_root,
            hook_state_root=runtime_root / "hooks",
            manifest_path=runtime_root / "hooks" / "install-state.json",
            project_hook_root=asset_layout.project_asset_root / "hooks",
            hooks_json_path=asset_layout.project_asset_root / "hooks" / "hooks.json",
        )

    def install(self, *, force: bool = False) -> HookOperationReport:
        """Install project-local observational hooks."""

        rendered_files = self._render_files()
        existing_manifest = self._try_load_manifest()
        preflight_blockers = self._preflight_materialization(
            existing_manifest=existing_manifest,
            rendered_files=rendered_files,
            force=force,
        )
        if preflight_blockers:
            raise ValueError(" ".join(preflight_blockers))
        manifest_by_path = (
            {entry.relative_path: entry for entry in existing_manifest.managed_files}
            if existing_manifest is not None
            else {}
        )

        writes: list[tuple[Path, str]] = []
        managed_files: list[str] = []
        for rendered in rendered_files:
            managed_files.append(rendered.relative_path)
            if existing_manifest is None and rendered.target_path.exists():
                message = (
                    "Refusing to overwrite an unmanaged project-local hook file at "
                    f"{rendered.target_path}."
                )
                raise ValueError(message)
            existing_record = manifest_by_path.get(rendered.relative_path)
            desired_digest = _digest_text(rendered.content)
            if existing_record is None:
                writes.append((rendered.target_path, rendered.content))
                continue
            if not rendered.target_path.exists():
                writes.append((rendered.target_path, rendered.content))
                continue
            current_digest = _digest_path(rendered.target_path)
            if current_digest != existing_record.sha256 and not force:
                message = (
                    "Refusing to overwrite locally modified PyDex-owned hook files. "
                    f"Conflict at {rendered.relative_path}."
                )
                raise ValueError(message)
            if current_digest == desired_digest:
                continue
            writes.append((rendered.target_path, rendered.content))

        assets_previously_installed = self.asset_service.status().installed
        assets_installed_for_hook_run = False
        asset_backup_root = (
            self._snapshot_asset_state() if assets_previously_installed else None
        )
        try:
            asset_report = self.asset_service.install()
            assets_installed_for_hook_run = asset_report.installed
            operator_python = require_auxiliary_operator_python(self.layout.project_root)
            manifest = self._build_manifest(
                command=_command_string(
                    operator_python,
                    self.layout.project_root,
                ),
                installed_at=(
                    existing_manifest.installed_at if existing_manifest is not None else _utc_now()
                ),
                rendered_files=rendered_files,
            )
            writes.append((self.layout.manifest_path, manifest.model_dump_json(indent=2) + "\n"))
            write_text_documents_atomically(writes)
        except Exception as exc:
            try:
                if asset_backup_root is not None:
                    self._restore_asset_state(asset_backup_root)
                elif assets_installed_for_hook_run:
                    self.asset_service.remove(force=True)
            except (AssetInstallError, OSError, ValueError, shutil.Error) as rollback_exc:
                message = (
                    "Hook installation failed after mutating project-local PyDex assets, "
                    "and rollback also failed. "
                    f"Original error: {exc}. Rollback error: {rollback_exc}"
                )
                raise ValueError(message) from exc
            raise
        finally:
            if asset_backup_root is not None:
                shutil.rmtree(asset_backup_root, ignore_errors=True)
        return HookOperationReport(
            action="install",
            status="installed",
            project_root=str(self.layout.project_root),
            project_hook_root=str(self.layout.project_hook_root),
            manifest_path=str(self.layout.manifest_path),
            hooks_json_path=str(self.layout.hooks_json_path),
            managed_files=managed_files,
            blocked_reasons=[],
            notes=[
                "Hooks are explicit, project-local, and observational-only in this release.",
                "Notification failures remain non-blocking during hook execution.",
            ],
        )

    def remove(self, *, force: bool = False) -> HookOperationReport:
        """Remove project-local hooks while preserving unrelated project assets."""

        manifest = self._try_load_manifest()
        if manifest is None:
            return HookOperationReport(
                action="remove",
                status="absent",
                project_root=str(self.layout.project_root),
                project_hook_root=str(self.layout.project_hook_root),
                manifest_path=str(self.layout.manifest_path),
                hooks_json_path=str(self.layout.hooks_json_path),
                managed_files=[],
                blocked_reasons=[],
                notes=["No installed PyDex hook manifest exists for this project."],
            )

        blocked_reasons = self._manifest_ownership_blockers(manifest)
        managed_paths: list[Path] = []
        managed_files: list[str] = []
        for entry in manifest.managed_files:
            target_path = _resolve_managed_path(
                self.layout.project_hook_root,
                entry.relative_path,
            )
            managed_files.append(entry.relative_path)
            if not target_path.exists():
                continue
            if _digest_path(target_path) != entry.sha256 and not force:
                blocked_reasons.append(
                    f"Refusing to remove locally modified PyDex-owned hook file: "
                    f"{entry.relative_path}."
                )
                continue
            managed_paths.append(target_path)

        if blocked_reasons:
            return HookOperationReport(
                action="remove",
                status="blocked",
                project_root=str(self.layout.project_root),
                project_hook_root=str(self.layout.project_hook_root),
                manifest_path=str(self.layout.manifest_path),
                hooks_json_path=str(self.layout.hooks_json_path),
                managed_files=managed_files,
                blocked_reasons=blocked_reasons,
                notes=["PyDex refuses to remove hook files when manifest ownership is incomplete."],
            )

        for target_path in managed_paths:
            if target_path.exists():
                target_path.unlink()
        if self.layout.manifest_path.exists():
            self.layout.manifest_path.unlink()
        _prune_empty_directories(self.layout.project_hook_root, stop_at=self.layout.project_root)
        _prune_empty_directories(self.layout.hook_state_root, stop_at=self.layout.runtime_root)
        return HookOperationReport(
            action="remove",
            status="removed",
            project_root=str(self.layout.project_root),
            project_hook_root=str(self.layout.project_hook_root),
            manifest_path=str(self.layout.manifest_path),
            hooks_json_path=str(self.layout.hooks_json_path),
            managed_files=managed_files,
            blocked_reasons=[],
            notes=["Hook installation was removed without mutating unrelated project assets."],
        )

    def status(self) -> HookOperationReport:
        """Inspect project-local hook installation state."""

        manifest = self._try_load_manifest()
        if manifest is None:
            if self.layout.hooks_json_path.exists():
                return HookOperationReport(
                    action="status",
                    status="blocked",
                    project_root=str(self.layout.project_root),
                    project_hook_root=str(self.layout.project_hook_root),
                    manifest_path=str(self.layout.manifest_path),
                    hooks_json_path=str(self.layout.hooks_json_path),
                    managed_files=[],
                    blocked_reasons=[
                        "A project-local hooks.json exists but no PyDex hook manifest owns it."
                    ],
                    notes=[],
                )
            return HookOperationReport(
                action="status",
                status="absent",
                project_root=str(self.layout.project_root),
                project_hook_root=str(self.layout.project_hook_root),
                manifest_path=str(self.layout.manifest_path),
                hooks_json_path=str(self.layout.hooks_json_path),
                managed_files=[],
                blocked_reasons=[],
                notes=["No project-local PyDex hook installation is currently present."],
            )

        blocked_reasons = self._manifest_ownership_blockers(manifest)
        managed_files: list[str] = []
        for entry in manifest.managed_files:
            target_path = _resolve_managed_path(
                self.layout.project_hook_root,
                entry.relative_path,
            )
            managed_files.append(entry.relative_path)
            if not target_path.exists():
                blocked_reasons.append(f"Managed hook file is missing: {entry.relative_path}.")
                continue
            if _digest_path(target_path) != entry.sha256:
                blocked_reasons.append(
                    f"Managed hook file was modified outside PyDex: {entry.relative_path}."
                )

        try:
            operator_python = require_auxiliary_operator_python(self.layout.project_root)
            expected_command = _command_string(
                operator_python,
                self.layout.project_root,
            )
            expected_files = self._render_files(operator_python)
        except FileNotFoundError as exc:
            if _targets_checkout_local_operator_runtime(
                manifest.command,
                self.layout.runtime_root,
            ):
                blocked_reasons.append(
                    "Installed hook command no longer matches the current checkout-local "
                    "operator runtime for this checkout."
                )
            blocked_reasons.append(str(exc))
        else:
            if manifest.command != expected_command:
                blocked_reasons.append(
                    "Installed hook command no longer matches the current checkout-local "
                    "operator runtime for this checkout."
                )
            expected_by_path = {
                file.relative_path: _digest_text(file.content) for file in expected_files
            }
            for entry in manifest.managed_files:
                expected_digest = expected_by_path.get(entry.relative_path)
                if expected_digest is None:
                    blocked_reasons.append(
                        "Installed hook manifest contains an unexpected managed file: "
                        f"{entry.relative_path}."
                    )
                    continue
                target_path = _resolve_managed_path(
                    self.layout.project_hook_root,
                    entry.relative_path,
                )
                if target_path.exists() and _digest_path(target_path) != expected_digest:
                    blocked_reasons.append(
                        "Installed hook file no longer matches the current checkout-local "
                        f"operator runtime for this checkout: {entry.relative_path}."
                    )

        return HookOperationReport(
            action="status",
            status="blocked" if blocked_reasons else "present",
            project_root=str(self.layout.project_root),
            project_hook_root=str(self.layout.project_hook_root),
            manifest_path=str(self.layout.manifest_path),
            hooks_json_path=str(self.layout.hooks_json_path),
            managed_files=managed_files,
            blocked_reasons=blocked_reasons,
            notes=[
                f"Installed hooks are observational-only and execute `{manifest.command}`."
            ],
        )

    def post_tool_use(self, *, webhook_url: str | None = None) -> HookPostToolUseReport:
        """Run the observational post-tool-use hook without blocking the workflow."""

        warnings: list[str] = []
        notes = [
            "Post-tool-use hook execution is observational-only.",
            "Notification delivery failures never block the main workflow.",
        ]
        try:
            scan_report = NotificationService(self.layout.project_root).scan(
                webhook_url=webhook_url,
                delivery_mode="auto" if webhook_url else "local_only",
            )
        except (AssetInstallError, FileNotFoundError, OSError, ValueError) as exc:
            warnings.append(str(exc))
            scan_status = "blocked"
            emitted_count = 0
            deduped_count = 0
        else:
            scan_status = scan_report.status
            emitted_count = scan_report.emitted_count
            deduped_count = scan_report.deduped_count
            warnings.extend(scan_report.blocked_reasons)
            warnings.extend(scan_report.warnings)
        return HookPostToolUseReport(
            status="observed",
            project_root=str(self.layout.project_root),
            project_hook_root=str(self.layout.project_hook_root),
            notification_scan_status=scan_status,
            emitted_count=emitted_count,
            deduped_count=deduped_count,
            warnings=_dedupe_preserve_order(warnings),
            notes=notes,
        )

    @classmethod
    def startup_failure_report(
        cls,
        *,
        start: Path | None,
        warning: str,
    ) -> HookPostToolUseReport:
        """Return a bounded observational report for startup failures."""

        project_root = (start or Path.cwd()).resolve(strict=False)
        return HookPostToolUseReport(
            status="observed",
            project_root=str(project_root),
            project_hook_root=str(project_root / ".codex" / "pydex" / "hooks"),
            notification_scan_status="blocked",
            emitted_count=0,
            deduped_count=0,
            warnings=[warning],
            notes=[
                "Post-tool-use hook execution remains observational-only on startup failure.",
                "Notification delivery failures never block the main workflow.",
            ],
        )

    def _render_files(
        self,
        operator_python: Path | None = None,
    ) -> list[RenderedHookFile]:
        resolved_operator_python = operator_python or require_auxiliary_operator_python(
            self.layout.project_root
        )
        command = _command_string(
            resolved_operator_python,
            self.layout.project_root,
        )
        hooks_json = json.dumps(
            {
                "hooks": {
                    _HOOK_EVENT: [
                        {
                            "matcher": _HOOK_MATCHER,
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": command,
                                }
                            ],
                        }
                    ]
                }
            },
            indent=2,
        )
        return [
            RenderedHookFile(
                relative_path="hooks.json",
                target_path=self.layout.hooks_json_path,
                content=hooks_json + "\n",
            )
        ]

    def _build_manifest(
        self,
        *,
        command: str,
        installed_at: datetime,
        rendered_files: list[RenderedHookFile],
    ) -> HookInstallManifest:
        updated_at = _utc_now()
        return HookInstallManifest(
            installed_at=installed_at,
            updated_at=updated_at,
            matcher=_HOOK_MATCHER,
            command=command,
            managed_files=[
                HookManagedFile(
                    relative_path=file.relative_path,
                    sha256=_digest_text(file.content),
                    size_bytes=len(file.content.encode("utf-8")),
                )
                for file in rendered_files
            ],
        )

    def _preflight_materialization(
        self,
        *,
        existing_manifest: HookInstallManifest | None,
        rendered_files: list[RenderedHookFile],
        force: bool,
    ) -> list[str]:
        blockers: list[str] = []
        manifest_by_path = (
            {entry.relative_path: entry for entry in existing_manifest.managed_files}
            if existing_manifest is not None
            else {}
        )
        if existing_manifest is not None:
            blockers.extend(self._manifest_ownership_blockers(existing_manifest))
        for file in rendered_files:
            desired_digest = _digest_text(file.content)
            existing_record = manifest_by_path.get(file.relative_path)
            if existing_record is None and file.target_path.exists():
                blockers.append(
                    "Refusing to overwrite unmanaged project-local hook file at "
                    f"{file.target_path}."
                )
                continue
            if existing_record is None or not file.target_path.exists():
                continue
            current_digest = _digest_path(file.target_path)
            if current_digest != existing_record.sha256 and not force:
                blockers.append(
                    "Refusing to overwrite locally modified PyDex-owned hook files. "
                    f"Conflict at {file.relative_path}."
                )
                continue
            if current_digest == desired_digest:
                continue
        return blockers

    def _manifest_ownership_blockers(self, manifest: HookInstallManifest) -> list[str]:
        managed_paths = {entry.relative_path for entry in manifest.managed_files}
        missing_paths = sorted(_HOOK_MANAGED_PATHS.difference(managed_paths))
        unexpected_paths = sorted(managed_paths.difference(_HOOK_MANAGED_PATHS))
        blockers: list[str] = []
        if missing_paths:
            blockers.append(
                "The PyDex hook install manifest is incomplete and no longer owns required "
                f"hook files: {', '.join(missing_paths)}."
            )
        if unexpected_paths:
            blockers.append(
                "The PyDex hook install manifest contains unexpected managed hook files: "
                f"{', '.join(unexpected_paths)}."
            )
        return blockers

    def _try_load_manifest(self) -> HookInstallManifest | None:
        if not self.layout.manifest_path.is_file():
            return None
        try:
            return HookInstallManifest.model_validate_json(
                self.layout.manifest_path.read_text(encoding="utf-8")
            )
        except ValidationError as exc:
            message = (
                "The PyDex hook install manifest is malformed and cannot be trusted. "
                f"Inspect {self.layout.manifest_path}: {exc}"
            )
            raise ValueError(message) from exc

    def _snapshot_asset_state(self) -> Path:
        """Capture the current project-local asset state for rollback."""

        backup_root = Path(tempfile.mkdtemp(prefix="pydex-hook-assets-"))
        asset_layout = self.asset_service.layout
        if asset_layout.project_asset_root.exists():
            shutil.copytree(
                asset_layout.project_asset_root,
                backup_root / "project-assets",
                dirs_exist_ok=True,
            )
        if asset_layout.ownership_manifest_path.exists():
            manifest_backup = backup_root / "ownership-manifest.json"
            manifest_backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset_layout.ownership_manifest_path, manifest_backup)
        return backup_root

    def _restore_asset_state(self, backup_root: Path) -> None:
        """Restore a previously captured project-local asset state snapshot."""

        asset_layout = self.asset_service.layout
        project_asset_backup = backup_root / "project-assets"
        manifest_backup = backup_root / "ownership-manifest.json"

        if asset_layout.project_asset_root.exists():
            shutil.rmtree(asset_layout.project_asset_root)
        if project_asset_backup.exists():
            shutil.copytree(project_asset_backup, asset_layout.project_asset_root)

        if asset_layout.ownership_manifest_path.exists():
            asset_layout.ownership_manifest_path.unlink()
        if manifest_backup.exists():
            asset_layout.ownership_manifest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_backup, asset_layout.ownership_manifest_path)


def _command_string(python_executable: Path, project_root: Path) -> str:
    """Return a shell-safe command string for the installed hook."""

    argv = [
        str(python_executable),
        "-m",
        "pydex.hooks",
        "post-tool-use",
        "--project-root",
        str(project_root),
    ]
    if os.name == "nt":
        return subprocess.list2cmdline(argv)
    return " ".join(shlex.quote(part) for part in argv)


def _digest_path(path: Path) -> str:
    """Return the SHA-256 digest for an on-disk file."""

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _digest_text(content: str) -> str:
    """Return the SHA-256 digest for a managed text payload."""

    return hashlib.sha256(_encoded_text_bytes(content)).hexdigest()


def _targets_checkout_local_operator_runtime(command: str, runtime_root: Path) -> bool:
    """Return whether a hook command points at the checkout-local operator runtime."""

    normalized_command = command.replace("/", "\\").lower()
    normalized_runtime = str((runtime_root / "operator").resolve()).replace("/", "\\").lower()
    return normalized_runtime in normalized_command


def _dedupe_preserve_order(entries: list[str]) -> list[str]:
    """Return unique warnings or notes in first-seen order."""

    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        if not entry or entry in seen:
            continue
        seen.add(entry)
        ordered.append(entry)
    return ordered


def _prune_empty_directories(start: Path, *, stop_at: Path) -> None:
    """Prune empty directories upward until `stop_at` or the first non-empty directory."""

    current = start
    while current != stop_at and current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _resolve_managed_path(project_hook_root: Path, relative_path: str) -> Path:
    """Resolve a managed hook file and enforce containment inside the hook root."""

    root = project_hook_root.resolve(strict=False)
    candidate = (project_hook_root / Path(relative_path)).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            "The PyDex hook install manifest contains an unsafe managed path outside the "
            f"project-local hook root: {relative_path}"
        ) from exc
    if candidate == root:
        raise ValueError(
            "The PyDex hook install manifest contains an invalid managed path that does not "
            f"resolve to a file: {relative_path}"
        )
    return candidate


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)


def _encoded_text_bytes(content: str) -> bytes:
    """Encode text the same way atomic text writes persist it on disk."""

    buffer = BytesIO()
    with TextIOWrapper(buffer, encoding="utf-8", newline=None) as handle:
        handle.write(content)
        handle.flush()
        return buffer.getvalue()
