"""Typed models for PyDex project-local asset ownership."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _empty_string_list() -> list[str]:
    """Return an empty list of strings with a concrete type."""

    return []


def _empty_owned_asset_list() -> list[OwnedAssetRecord]:
    """Return an empty list of owned-asset records with a concrete type."""

    return []


class OwnedAssetRecord(BaseModel):
    """One PyDex-owned installed asset file."""

    model_config = ConfigDict(extra="forbid")

    asset_id: str
    relative_target_path: str
    sha256: str
    size_bytes: int
    description: str
    installed_at: datetime

    @field_validator("relative_target_path")
    @classmethod
    def _validate_relative_target_path(cls, value: str) -> str:
        normalized = value.strip().replace("\\", "/")
        if not normalized:
            raise ValueError("relative_target_path must not be empty.")
        if normalized.endswith("/"):
            raise ValueError("relative_target_path must point to a file, not a directory.")
        target = Path(normalized)
        if target.is_absolute():
            raise ValueError("relative_target_path must stay relative to the asset root.")
        if target == Path(".") or any(part in {".", ".."} for part in target.parts):
            raise ValueError("relative_target_path must stay below the asset root.")
        return target.as_posix()


class AssetOwnershipManifest(BaseModel):
    """Project-local ownership manifest for installed PyDex assets."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    bundle_id: str
    bundle_version: str
    scope: Literal["project"] = "project"
    installed_at: datetime
    updated_at: datetime
    project_root: str
    project_asset_root: str
    ownership_manifest_path: str
    managed_prefixes: list[str] = Field(default_factory=_empty_string_list)
    owned_files: list[OwnedAssetRecord] = Field(default_factory=_empty_owned_asset_list)
