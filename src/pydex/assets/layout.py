"""Filesystem layout for project-local PyDex asset installation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AssetLayout:
    """Resolved filesystem layout for project-local asset ownership."""

    project_root: Path
    runtime_root: Path
    asset_state_root: Path
    ownership_manifest_path: Path
    project_asset_root: Path


def build_asset_layout(start: Path | None = None) -> AssetLayout:
    """Resolve the asset layout for the active project."""

    project_root = _find_asset_project_root(start)
    runtime_root = project_root / ".pydex"
    asset_state_root = runtime_root / "assets"
    ownership_manifest_path = asset_state_root / "ownership-manifest.json"
    project_asset_root = project_root / ".codex" / "pydex"
    return AssetLayout(
        project_root=project_root,
        runtime_root=runtime_root,
        asset_state_root=asset_state_root,
        ownership_manifest_path=ownership_manifest_path,
        project_asset_root=project_asset_root,
    )


def ensure_asset_layout(layout: AssetLayout) -> AssetLayout:
    """Create the on-disk directories needed for asset ownership state."""

    layout.asset_state_root.mkdir(parents=True, exist_ok=True)
    return layout


def _find_asset_project_root(start: Path | None = None) -> Path:
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if _looks_like_asset_project_root(candidate):
            return candidate
    message = f"Could not find a managed project root from {current}."
    raise FileNotFoundError(message)


def _looks_like_asset_project_root(candidate: Path) -> bool:
    return (candidate / "pyproject.toml").is_file()
