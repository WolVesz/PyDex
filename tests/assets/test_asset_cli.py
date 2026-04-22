"""CLI-oriented tests for the asset installation framework."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.assets import app
from pydex.assets.catalog import PROJECT_CODEX_ASSET_BUNDLE, AssetBundle, AssetTemplate
from pydex.assets.service import AssetInstallService


def test_install_materializes_project_local_assets(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should create the project-local asset root plus ownership manifest."""

    monkeypatch.chdir(asset_repo)

    result = CliRunner().invoke(app, ["install", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["action"] == "install"
    assert payload["installed"] is True
    assert (asset_repo / ".codex" / "pydex" / "README.md").is_file()
    assert (asset_repo / ".codex" / "pydex" / "project.json").is_file()
    assert (asset_repo / ".pydex" / "assets" / "ownership-manifest.json").is_file()
    project_payload = json.loads(
        (asset_repo / ".codex" / "pydex" / "project.json").read_text(encoding="utf-8")
    )
    assert project_payload["owner"] == "pydex"


def test_install_is_idempotent_when_assets_are_unchanged(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second install should not rewrite already-owned unchanged files."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()

    first = runner.invoke(app, ["install", "--json"])
    second = runner.invoke(app, ["install", "--json"])

    assert first.exit_code == 0
    assert second.exit_code == 0
    payload = json.loads(second.stdout)
    assert payload["installed_files"] == []
    assert payload["updated_files"] == []
    assert sorted(payload["unchanged_files"]) == [
        "README.md",
        "hooks/README.md",
        "mcp/README.md",
        "project.json",
        "prompts/README.md",
        "skills/README.md",
    ]


def test_install_rejects_unmanaged_conflicts(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should fail closed if an unmanaged target already exists."""

    monkeypatch.chdir(asset_repo)
    conflict_path = asset_repo / ".codex" / "pydex" / "README.md"
    conflict_path.parent.mkdir(parents=True)
    conflict_path.write_text("manual content\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["install"])

    assert result.exit_code == 2
    assert "Refusing to overwrite an unmanaged project-local asset" in result.stderr


def test_refresh_updates_owned_assets_from_new_bundle(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refresh should update PyDex-owned files when the bundled content changes."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    install_report = service.install()
    assert install_report.installed

    updated_bundle = AssetBundle(
        bundle_id="project-codex-adapters",
        bundle_version="2",
        description="Updated bundle",
        assets=tuple(
            AssetTemplate(
                asset_id=template.asset_id,
                relative_target_path=template.relative_target_path,
                description=template.description,
                content_template=(
                    "# Updated for {project_name}\n"
                    if template.relative_target_path == "README.md"
                    else template.content_template
                ),
            )
            for template in PROJECT_CODEX_ASSET_BUNDLE.assets
        ),
    )

    report = service.refresh(bundle=updated_bundle)

    assert sorted(report.updated_files) == ["README.md", "project.json"]
    assert (asset_repo / ".codex" / "pydex" / "README.md").read_text(encoding="utf-8") == (
        "# Updated for pydex\n"
    )


def test_refresh_rejects_partial_bundle_that_would_orphan_owned_assets(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refresh should fail closed if the provided bundle omits existing owned assets."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    partial_bundle = AssetBundle(
        bundle_id="project-codex-adapters",
        bundle_version="2",
        description="Invalid partial bundle",
        assets=(
            AssetTemplate(
                asset_id="pydex-root-readme",
                relative_target_path="README.md",
                description="Top-level project-local adapter overview.",
                content_template="# Updated for {project_name}\n",
            ),
        ),
    )

    with pytest.raises(ValueError, match="partial bundle"):
        service.refresh(bundle=partial_bundle)


def test_refresh_blocks_modified_owned_assets_without_force(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refresh should fail closed on locally modified owned files by default."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_text("manual edit\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["refresh"])

    assert result.exit_code == 2
    assert "Refusing to overwrite locally modified PyDex-owned assets" in result.stderr


def test_refresh_force_overwrites_modified_owned_assets(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forced refresh should restore modified owned files from the active bundle."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_text("manual edit\n", encoding="utf-8")

    result = runner.invoke(app, ["refresh", "--force", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert "README.md" in payload["updated_files"]
    assert "manual edit" not in readme_path.read_text(encoding="utf-8")


def test_remove_deletes_owned_assets_and_manifest(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should delete owned files and the ownership manifest when files are unmodified."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    install_result = runner.invoke(app, ["install"])
    assert install_result.exit_code == 0

    remove_result = runner.invoke(app, ["remove", "--json"])

    assert remove_result.exit_code == 0
    payload = json.loads(remove_result.stdout)
    assert payload["action"] == "remove"
    assert payload["installed"] is False
    assert not (asset_repo / ".codex" / "pydex").exists()
    assert not (asset_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()


def test_remove_blocks_modified_owned_assets_without_force(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should refuse to discard locally edited PyDex-owned files by default."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_text("manual edit\n", encoding="utf-8")

    remove_result = runner.invoke(app, ["remove"])

    assert remove_result.exit_code == 2
    assert "Refusing to remove PyDex-owned assets because local edits were detected" in (
        remove_result.stderr
    )


def test_remove_force_discards_modified_owned_assets(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forced remove should discard modified owned assets and clear ownership state."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_text("manual edit\n", encoding="utf-8")

    result = runner.invoke(app, ["remove", "--force", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["installed"] is False
    assert not (asset_repo / ".codex" / "pydex").exists()
    assert not (asset_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()


def test_install_rejects_target_path_escape(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should reject parent traversal or absolute bundle targets."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    escaping_bundle = AssetBundle(
        bundle_id="escape-bundle",
        bundle_version="1",
        description="Invalid target escape",
        assets=(
            AssetTemplate(
                asset_id="escape",
                relative_target_path="../outside.txt",
                description="Invalid target",
                content_template="bad\n",
            ),
        ),
    )

    with pytest.raises(ValueError, match="may not escape"):
        service.install(bundle=escaping_bundle)


def test_install_rejects_directory_alias_target(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should reject a target that points at the asset root itself."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    directory_bundle = AssetBundle(
        bundle_id="directory-bundle",
        bundle_version="1",
        description="Invalid directory alias",
        assets=(
            AssetTemplate(
                asset_id="directory",
                relative_target_path=".",
                description="Invalid target",
                content_template="bad\n",
            ),
        ),
    )

    with pytest.raises(ValueError, match="must target files below"):
        service.install(bundle=directory_bundle)


def test_install_rejects_nested_directory_alias_target(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should reject directory aliases hidden under subdirectories."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    directory_bundle = AssetBundle(
        bundle_id="nested-directory-bundle",
        bundle_version="1",
        description="Invalid nested directory alias",
        assets=(
            AssetTemplate(
                asset_id="directory",
                relative_target_path="prompts/.",
                description="Invalid target",
                content_template="bad\n",
            ),
        ),
    )

    with pytest.raises(ValueError, match="must target files below"):
        service.install(bundle=directory_bundle)


def test_install_rejects_duplicate_bundle_targets(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should reject duplicate relative target paths inside one bundle."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    duplicate_bundle = AssetBundle(
        bundle_id="duplicate-bundle",
        bundle_version="1",
        description="Invalid duplicate targets",
        assets=(
            AssetTemplate(
                asset_id="one",
                relative_target_path="README.md",
                description="First",
                content_template="one\n",
            ),
            AssetTemplate(
                asset_id="two",
                relative_target_path="README.md",
                description="Second",
                content_template="two\n",
            ),
        ),
    )

    with pytest.raises(ValueError, match="duplicate relative_target_path"):
        service.install(bundle=duplicate_bundle)


def test_refresh_and_remove_handle_non_utf8_owned_files_without_crashing(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refresh and remove should fail closed on corrupted bytes instead of decode crashes."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_bytes(b"\xff\xfe\x00")

    refresh_result = runner.invoke(app, ["refresh"])
    remove_result = runner.invoke(app, ["remove"])

    assert refresh_result.exit_code == 2
    assert "locally modified PyDex-owned assets" in refresh_result.stderr
    assert remove_result.exit_code == 2
    assert "local edits were detected" in remove_result.stderr
