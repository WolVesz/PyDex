"""Bundled project-local asset definitions for PyDex."""

from __future__ import annotations

from dataclasses import dataclass
from textwrap import dedent


@dataclass(frozen=True)
class AssetTemplate:
    """Definition for one bundled asset file."""

    asset_id: str
    relative_target_path: str
    description: str
    content_template: str


@dataclass(frozen=True)
class AssetBundle:
    """A named bundle of project-local PyDex assets."""

    bundle_id: str
    bundle_version: str
    description: str
    assets: tuple[AssetTemplate, ...]


PROJECT_CODEX_ASSET_BUNDLE = AssetBundle(
    bundle_id="project-codex-adapters",
    bundle_version="1",
    description="Project-local Codex adapter skeleton owned by PyDex.",
    assets=(
        AssetTemplate(
            asset_id="pydex-root-readme",
            relative_target_path="README.md",
            description="Top-level project-local adapter overview.",
            content_template=dedent(
                """\
                # PyDex Project Assets

                These files are project-local Codex adapter assets
                owned by PyDex for `{project_name}`.

                Canonical runtime behavior lives in the PyDex Python
                package and canonical state lives in
                `{runtime_state_root}`.
                This adapter root exists so later PyDex packets can
                safely materialize project-local prompts, skills,
                hook wrappers, and MCP configuration without mutating
                unrelated personal Codex files by default.

                Paths:

                - Canonical runtime state: `{runtime_state_root}`
                - Compatibility bridge: `{compatibility_root}`
                - Ownership manifest: `{ownership_manifest_path}`
                - Project-local adapter root: `{project_asset_root}`
                """
            ),
        ),
        AssetTemplate(
            asset_id="pydex-project-json",
            relative_target_path="project.json",
            description="Machine-readable project-local asset metadata.",
            content_template="{project_manifest_json}\n",
        ),
        AssetTemplate(
            asset_id="pydex-prompts-readme",
            relative_target_path="prompts/README.md",
            description="Project-local prompt adapter placeholder.",
            content_template=dedent(
                """\
                # Prompts

                PyDex will materialize project-local prompt adapters
                here when later workflow packets land.

                This directory is intentionally owned by the PyDex
                asset manifest so future installs, refreshes, and
                removals remain reversible.
                """
            ),
        ),
        AssetTemplate(
            asset_id="pydex-skills-readme",
            relative_target_path="skills/README.md",
            description="Project-local skill adapter placeholder.",
            content_template=dedent(
                """\
                # Skills

                PyDex will materialize project-local skill adapters
                here when the planning, initialize, develop, and review
                runtime packets are ready for Codex-facing installation.

                These adapters are not the authoritative source of
                behavior. The Python runtime remains authoritative.
                """
            ),
        ),
        AssetTemplate(
            asset_id="pydex-hooks-readme",
            relative_target_path="hooks/README.md",
            description="Project-local hook adapter placeholder.",
            content_template=dedent(
                """\
                # Hooks

                PyDex will place project-local hook wrappers here once
                the hook-management packet is implemented.

                Hook installation remains explicit and reversible.
                """
            ),
        ),
        AssetTemplate(
            asset_id="pydex-mcp-readme",
            relative_target_path="mcp/README.md",
            description="Project-local MCP adapter placeholder.",
            content_template=dedent(
                """\
                # MCP

                PyDex will materialize read-mostly MCP service
                configuration here when the MCP packet is implemented.

                MCP surfaces remain adapters over canonical `.pydex`
                state rather than a competing source of truth.
                """
            ),
        ),
    ),
)
