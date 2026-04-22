"""Project-local asset ownership and materialization service."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import ValidationError

from pydex.assets.catalog import PROJECT_CODEX_ASSET_BUNDLE, AssetBundle
from pydex.assets.layout import AssetLayout, build_asset_layout, ensure_asset_layout
from pydex.assets.models import AssetOwnershipManifest, OwnedAssetRecord
from pydex.state.ledger import write_text_documents_atomically


class AssetInstallError(ValueError):
    """Raised when project-local asset installation would be unsafe."""


@dataclass(frozen=True)
class RenderedAsset:
    """One rendered asset ready for filesystem materialization."""

    asset_id: str
    description: str
    relative_target_path: str
    target_path: Path
    content: str


@dataclass(frozen=True)
class AssetOperationReport:
    """Structured report for one asset-install lifecycle operation."""

    action: Literal["install", "refresh", "remove", "status"]
    project_root: Path
    project_asset_root: Path
    ownership_manifest_path: Path
    bundle_id: str | None
    bundle_version: str | None
    installed_files: list[str]
    updated_files: list[str]
    removed_files: list[str]
    unchanged_files: list[str]
    blocked_files: list[str]
    installed: bool

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-compatible view of the operation report."""

        return {
            "action": self.action,
            "project_root": str(self.project_root),
            "project_asset_root": str(self.project_asset_root),
            "ownership_manifest_path": str(self.ownership_manifest_path),
            "bundle_id": self.bundle_id,
            "bundle_version": self.bundle_version,
            "installed_files": self.installed_files,
            "updated_files": self.updated_files,
            "removed_files": self.removed_files,
            "unchanged_files": self.unchanged_files,
            "blocked_files": self.blocked_files,
            "installed": self.installed,
        }

    def as_lines(self) -> list[str]:
        """Return a plain-text rendering of the operation report."""

        return [f"{key}={value}" for key, value in self.as_dict().items()]


class AssetInstallService:
    """Own the project-local PyDex asset lifecycle."""

    def __init__(self, start: Path | None = None):
        self.layout = build_asset_layout(start)

    def install(
        self,
        *,
        bundle: AssetBundle = PROJECT_CODEX_ASSET_BUNDLE,
        force: bool = False,
    ) -> AssetOperationReport:
        """Install the project-local asset bundle into the current repo."""

        return self._materialize_bundle("install", bundle=bundle, force=force)

    def refresh(
        self,
        *,
        bundle: AssetBundle = PROJECT_CODEX_ASSET_BUNDLE,
        force: bool = False,
    ) -> AssetOperationReport:
        """Refresh already-owned project-local assets from the active bundle."""

        return self._materialize_bundle("refresh", bundle=bundle, force=force)

    def remove(self, *, force: bool = False) -> AssetOperationReport:
        """Remove the installed project-local assets when ownership is intact."""

        layout = self.layout
        manifest = self._load_manifest()
        blocked: list[str] = []
        removable_paths: list[tuple[str, Path]] = []
        already_missing: list[str] = []
        for record in manifest.owned_files:
            target_path = _owned_target_path(layout, record)
            if not target_path.exists():
                already_missing.append(record.relative_target_path)
                continue
            current_digest = _digest_path(target_path)
            if current_digest != record.sha256 and not force:
                blocked.append(record.relative_target_path)
                continue
            removable_paths.append((record.relative_target_path, target_path))

        if blocked:
            blocked_paths = ", ".join(blocked)
            message = (
                "Refusing to remove PyDex-owned assets because local edits were detected in: "
                f"{blocked_paths}. Re-run with force=True only if you intend "
                "to discard those edits."
            )
            raise AssetInstallError(message)

        backup_root = Path(tempfile.mkdtemp(prefix="pydex-remove-"))
        moved_backups: list[tuple[Path, Path]] = []
        manifest_backup_path: Path | None = None
        try:
            for _relative_target_path, target_path in removable_paths:
                backup_path = _reserve_backup_path(target_path, backup_directory=backup_root)
                target_path.replace(backup_path)
                moved_backups.append((target_path, backup_path))
            if layout.ownership_manifest_path.exists():
                manifest_backup_path = _reserve_backup_path(
                    layout.ownership_manifest_path,
                    backup_directory=backup_root,
                )
                layout.ownership_manifest_path.replace(manifest_backup_path)
        except Exception:
            if manifest_backup_path is not None and manifest_backup_path.exists():
                manifest_backup_path.replace(layout.ownership_manifest_path)
            for target_path, backup_path in reversed(moved_backups):
                if target_path.exists():
                    target_path.unlink()
                if backup_path.exists():
                    backup_path.replace(target_path)
            shutil.rmtree(backup_root, ignore_errors=True)
            raise

        removed = list(already_missing)
        for relative_target_path, _target_path in removable_paths:
            removed.append(relative_target_path)
        for _target_path, backup_path in moved_backups:
            if backup_path.exists():
                try:
                    backup_path.unlink()
                except OSError:
                    continue
        if manifest_backup_path is not None and manifest_backup_path.exists():
            try:
                manifest_backup_path.unlink()
            except OSError:
                pass
        shutil.rmtree(backup_root, ignore_errors=True)

        _prune_empty_tree(layout.project_asset_root)
        _prune_empty_directories(layout.project_asset_root, stop_at=layout.project_root)
        _prune_empty_directories(layout.asset_state_root, stop_at=layout.runtime_root)

        return AssetOperationReport(
            action="remove",
            project_root=layout.project_root,
            project_asset_root=layout.project_asset_root,
            ownership_manifest_path=layout.ownership_manifest_path,
            bundle_id=manifest.bundle_id,
            bundle_version=manifest.bundle_version,
            installed_files=[],
            updated_files=[],
            removed_files=removed,
            unchanged_files=[],
            blocked_files=[],
            installed=False,
        )

    def status(self) -> AssetOperationReport:
        """Summarize project-local asset ownership for the current repo."""

        manifest = self._try_load_manifest()
        if manifest is None:
            return AssetOperationReport(
                action="status",
                project_root=self.layout.project_root,
                project_asset_root=self.layout.project_asset_root,
                ownership_manifest_path=self.layout.ownership_manifest_path,
                bundle_id=None,
                bundle_version=None,
                installed_files=[],
                updated_files=[],
                removed_files=[],
                unchanged_files=[],
                blocked_files=[],
                installed=False,
            )

        blocked: list[str] = []
        unchanged: list[str] = []
        for record in manifest.owned_files:
            target_path = _owned_target_path(self.layout, record)
            if not target_path.exists():
                blocked.append(record.relative_target_path)
                continue
            if _digest_path(target_path) != record.sha256:
                blocked.append(record.relative_target_path)
                continue
            unchanged.append(record.relative_target_path)

        return AssetOperationReport(
            action="status",
            project_root=self.layout.project_root,
            project_asset_root=self.layout.project_asset_root,
            ownership_manifest_path=self.layout.ownership_manifest_path,
            bundle_id=manifest.bundle_id,
            bundle_version=manifest.bundle_version,
            installed_files=[],
            updated_files=[],
            removed_files=[],
            unchanged_files=unchanged,
            blocked_files=blocked,
            installed=True,
        )

    def _materialize_bundle(
        self,
        action: Literal["install", "refresh"],
        *,
        bundle: AssetBundle,
        force: bool,
    ) -> AssetOperationReport:
        layout = ensure_asset_layout(self.layout)
        existing_manifest = self._try_load_manifest()
        rendered_assets = self._render_bundle(bundle)
        manifest_by_path = (
            {record.relative_target_path: record for record in existing_manifest.owned_files}
            if existing_manifest is not None
            else {}
        )

        to_write: list[tuple[Path, str]] = []
        installed_files: list[str] = []
        updated_files: list[str] = []
        unchanged_files: list[str] = []
        rendered_paths = {asset.relative_target_path for asset in rendered_assets}

        if existing_manifest is not None:
            stale_owned_paths = sorted(
                set(manifest_by_path).difference(rendered_paths),
            )
            if stale_owned_paths:
                stale_paths = ", ".join(stale_owned_paths)
                message = (
                    "Refusing to refresh or reinstall from a partial bundle because it "
                    "would orphan currently owned assets: "
                    f"{stale_paths}."
                )
                raise AssetInstallError(message)

        for asset in rendered_assets:
            current_record = manifest_by_path.get(asset.relative_target_path)
            desired_digest = _digest_text(asset.content)
            if current_record is None and asset.target_path.exists():
                message = (
                    "Refusing to overwrite an unmanaged project-local asset at "
                    f"{asset.target_path}."
                )
                raise AssetInstallError(message)

            if current_record is None:
                installed_files.append(asset.relative_target_path)
                to_write.append((asset.target_path, asset.content))
                continue

            if not asset.target_path.exists():
                updated_files.append(asset.relative_target_path)
                to_write.append((asset.target_path, asset.content))
                continue

            current_digest = _digest_path(asset.target_path)
            if current_digest != current_record.sha256 and not force:
                message = (
                    "Refusing to overwrite locally modified PyDex-owned assets. "
                    f"Conflict at {asset.relative_target_path}."
                )
                raise AssetInstallError(message)

            if current_digest == desired_digest:
                unchanged_files.append(asset.relative_target_path)
                continue

            updated_files.append(asset.relative_target_path)
            to_write.append((asset.target_path, asset.content))

        manifest = self._build_manifest(
            bundle=bundle,
            rendered_assets=rendered_assets,
            installed_at=(
                existing_manifest.installed_at if existing_manifest is not None else _utc_now()
            ),
        )
        to_write.append(
            (
                layout.ownership_manifest_path,
                manifest.model_dump_json(indent=2, exclude_none=True) + "\n",
            )
        )
        write_text_documents_atomically(to_write)

        return AssetOperationReport(
            action=action,
            project_root=layout.project_root,
            project_asset_root=layout.project_asset_root,
            ownership_manifest_path=layout.ownership_manifest_path,
            bundle_id=bundle.bundle_id,
            bundle_version=bundle.bundle_version,
            installed_files=installed_files,
            updated_files=updated_files,
            removed_files=[],
            unchanged_files=unchanged_files,
            blocked_files=[],
            installed=True,
        )

    def _build_manifest(
        self,
        *,
        bundle: AssetBundle,
        rendered_assets: list[RenderedAsset],
        installed_at: datetime,
    ) -> AssetOwnershipManifest:
        updated_at = _utc_now()
        managed_prefix = str(self.layout.project_asset_root.relative_to(self.layout.project_root))
        return AssetOwnershipManifest(
            bundle_id=bundle.bundle_id,
            bundle_version=bundle.bundle_version,
            installed_at=installed_at,
            updated_at=updated_at,
            project_root=str(self.layout.project_root),
            project_asset_root=str(self.layout.project_asset_root),
            ownership_manifest_path=str(self.layout.ownership_manifest_path),
            managed_prefixes=[managed_prefix],
            owned_files=[
                OwnedAssetRecord(
                    asset_id=asset.asset_id,
                    relative_target_path=asset.relative_target_path,
                    sha256=_digest_text(asset.content),
                    size_bytes=len(asset.content.encode("utf-8")),
                    description=asset.description,
                    installed_at=updated_at,
                )
                for asset in rendered_assets
            ],
        )

    def _render_bundle(self, bundle: AssetBundle) -> list[RenderedAsset]:
        context = _build_render_context(self.layout, bundle)
        rendered_assets: list[RenderedAsset] = []
        seen_paths: set[str] = set()
        for template in bundle.assets:
            relative_target_path = _validated_relative_target_path(
                template.relative_target_path,
                project_asset_root=self.layout.project_asset_root,
            )
            if relative_target_path in seen_paths:
                message = (
                    "Asset bundles may not contain duplicate relative_target_path entries. "
                    f"Duplicate target: {relative_target_path}."
                )
                raise AssetInstallError(message)
            seen_paths.add(relative_target_path)
            target_path = self.layout.project_asset_root / Path(relative_target_path)
            content = template.content_template.format(**context)
            rendered_assets.append(
                RenderedAsset(
                    asset_id=template.asset_id,
                    description=template.description,
                    relative_target_path=relative_target_path,
                    target_path=target_path,
                    content=content,
                )
            )
        return rendered_assets

    def _try_load_manifest(self) -> AssetOwnershipManifest | None:
        if not self.layout.ownership_manifest_path.is_file():
            return None
        return self._load_manifest()

    def _load_manifest(self) -> AssetOwnershipManifest:
        if not self.layout.ownership_manifest_path.is_file():
            message = (
                "No PyDex ownership manifest exists for this project. "
                "Run the install action first."
            )
            raise AssetInstallError(message)
        try:
            return AssetOwnershipManifest.model_validate_json(
                self.layout.ownership_manifest_path.read_text(encoding="utf-8")
            )
        except ValidationError as exc:
            message = (
                "The PyDex ownership manifest is malformed and cannot be trusted. "
                f"Inspect {self.layout.ownership_manifest_path}: {exc}"
            )
            raise AssetInstallError(message) from exc


def _build_render_context(layout: AssetLayout, bundle: AssetBundle) -> dict[str, str]:
    project_name = _project_name(layout.project_root)
    project_manifest = {
        "schema_version": 1,
        "owner": "pydex",
        "project_name": project_name,
        "project_root": str(layout.project_root),
        "runtime_state_root": str(layout.runtime_root),
        "compatibility_root": str(layout.project_root / ".codex-memory"),
        "ownership_manifest_path": str(layout.ownership_manifest_path),
        "asset_root": str(layout.project_asset_root),
        "bundle_id": bundle.bundle_id,
        "bundle_version": bundle.bundle_version,
    }
    return {
        "bundle_id": bundle.bundle_id,
        "bundle_version": bundle.bundle_version,
        "compatibility_root": str(layout.project_root / ".codex-memory"),
        "ownership_manifest_path": str(layout.ownership_manifest_path),
        "project_asset_root": str(layout.project_asset_root),
        "project_manifest_json": json.dumps(project_manifest, indent=2),
        "project_name": project_name,
        "project_root": str(layout.project_root),
        "runtime_state_root": str(layout.runtime_root),
    }


def _project_name(project_root: Path) -> str:
    pyproject_path = project_root / "pyproject.toml"
    if not pyproject_path.is_file():
        return project_root.name
    try:
        import tomllib

        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        project_obj: Any = data.get("project")
        if isinstance(project_obj, dict):
            project = cast(dict[str, Any], project_obj)
            name = project.get("name")
            if isinstance(name, str) and name:
                return name
    except (ValueError, OSError):
        return project_root.name
    return project_root.name


def _digest_text(content: str) -> str:
    return hashlib.sha256(_encoded_text_bytes(content)).hexdigest()


def _digest_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _encoded_text_bytes(content: str) -> bytes:
    """Encode text the same way the atomic text writer persists it on disk."""

    buffer = io.BytesIO()
    with io.TextIOWrapper(buffer, encoding="utf-8", newline=None) as handle:
        handle.write(content)
        handle.flush()
        return buffer.getvalue()


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _validated_relative_target_path(
    raw_relative_target_path: str,
    *,
    project_asset_root: Path,
) -> str:
    if not raw_relative_target_path.strip():
        message = "Asset bundles may not contain empty relative_target_path values."
        raise AssetInstallError(message)

    relative_path = Path(raw_relative_target_path)
    if relative_path.is_absolute():
        message = (
            "Asset bundles may not contain absolute relative_target_path values. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)
    if relative_path == Path("."):
        message = (
            "Asset bundles must target files below the project-local asset root. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)
    raw_segments = raw_relative_target_path.replace("\\", "/").split("/")
    if any(segment == "." for segment in raw_segments):
        message = (
            "Asset bundles must target files below the project-local asset root. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)
    if raw_relative_target_path.endswith(("/", "\\")):
        message = (
            "Asset bundles must target files, not directories. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)
    if any(part == ".." for part in relative_path.parts):
        message = (
            "Asset bundles may not escape the project-local asset root. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)

    normalized = relative_path.as_posix()
    target_path = (project_asset_root / relative_path).resolve()
    asset_root = project_asset_root.resolve()
    if not target_path.is_relative_to(asset_root):
        message = (
            "Asset bundles may not escape the project-local asset root. "
            f"Got: {raw_relative_target_path}."
        )
        raise AssetInstallError(message)
    return normalized


def _owned_target_path(layout: AssetLayout, record: OwnedAssetRecord) -> Path:
    """Resolve one manifest-owned asset path while enforcing asset-root containment."""

    relative_target_path = _validated_relative_target_path(
        record.relative_target_path,
        project_asset_root=layout.project_asset_root,
    )
    return (layout.project_asset_root / Path(relative_target_path)).resolve()


def _reserve_backup_path(target_path: Path, *, backup_directory: Path | None = None) -> Path:
    directory = backup_directory if backup_directory is not None else target_path.parent
    directory.mkdir(parents=True, exist_ok=True)
    file_descriptor, backup_name = tempfile.mkstemp(
        dir=directory,
        prefix=f".{target_path.name}.remove-",
    )
    os.close(file_descriptor)
    backup_path = Path(backup_name)
    backup_path.unlink()
    return backup_path


def _prune_empty_directories(start: Path, *, stop_at: Path) -> None:
    current = start
    while current != stop_at and current.exists():
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def _prune_empty_tree(root: Path) -> None:
    if not root.exists():
        return
    directories = [path for path in root.rglob("*") if path.is_dir()]
    for directory in sorted(directories, key=lambda path: len(path.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            continue
