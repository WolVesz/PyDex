"""Manifest and status tests for project-local asset ownership."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from pydex.assets import app
from pydex.assets.service import AssetInstallService


def test_status_reports_not_installed_before_first_install(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should report an uninstalled state before the asset bundle exists."""

    monkeypatch.chdir(asset_repo)

    report = AssetInstallService().status()

    assert report.installed is False
    assert report.bundle_id is None
    assert report.unchanged_files == []


def test_status_flags_missing_owned_files_as_blocked(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should surface missing owned files instead of silently passing."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    (asset_repo / ".codex" / "pydex" / "skills" / "README.md").unlink()

    report = service.status()

    assert report.installed is True
    assert report.blocked_files == ["skills/README.md"]


def test_status_flags_modified_owned_files_as_blocked(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should detect locally modified owned files."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    (asset_repo / ".codex" / "pydex" / "README.md").write_text("manual edit\n", encoding="utf-8")

    report = service.status()

    assert report.installed is True
    assert report.blocked_files == ["README.md"]


def test_remove_fails_when_manifest_is_missing(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail clearly when ownership has never been established."""

    monkeypatch.chdir(asset_repo)

    with pytest.raises(ValueError, match="No PyDex ownership manifest exists"):
        AssetInstallService().remove()
    assert not (asset_repo / ".pydex" / "assets").exists()


@pytest.mark.parametrize("command", [["install"], ["status"], ["refresh"], ["remove"]])
def test_cli_commands_fail_cleanly_on_malformed_manifest(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
) -> None:
    """CLI asset commands should fail closed when the ownership manifest is malformed."""

    monkeypatch.chdir(asset_repo)
    runner = CliRunner()
    assert runner.invoke(app, ["install"]).exit_code == 0
    manifest_path = asset_repo / ".pydex" / "assets" / "ownership-manifest.json"
    manifest_path.write_text("{bad json\n", encoding="utf-8")

    result = runner.invoke(app, command)

    assert result.exit_code == 2
    assert "ownership manifest is malformed" in result.stderr


def test_status_detects_newline_only_owned_file_edits(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should treat newline-only byte changes as local modifications."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    original_bytes = readme_path.read_bytes()
    if b"\r\n" in original_bytes:
        readme_path.write_bytes(original_bytes.replace(b"\r\n", b"\n"))
    else:
        readme_path.write_bytes(original_bytes.replace(b"\n", b"\r\n"))

    report = service.status()

    assert report.blocked_files == ["README.md"]


def test_status_flags_non_utf8_owned_files_as_blocked_without_crashing(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed on corrupted asset bytes without raising decode errors."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    readme_path = asset_repo / ".codex" / "pydex" / "README.md"
    readme_path.write_bytes(b"\xff\xfe\x00")

    report = service.status()

    assert report.blocked_files == ["README.md"]


def test_manifest_path_escape_fails_closed_for_status_and_remove(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forged manifest target paths must not escape the managed asset root."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()
    manifest_path = asset_repo / ".pydex" / "assets" / "ownership-manifest.json"
    manifest_path.write_text(
        """
{
  "schema_version": 1,
  "bundle_id": "project-codex-assets",
  "bundle_version": "test",
  "scope": "project",
  "installed_at": "2026-04-13T00:00:00Z",
  "updated_at": "2026-04-13T00:00:00Z",
  "project_root": "repo",
  "project_asset_root": ".codex/pydex",
  "ownership_manifest_path": ".pydex/assets/ownership-manifest.json",
  "managed_prefixes": [".codex/pydex"],
  "owned_files": [
    {
      "asset_id": "escaped",
      "relative_target_path": "../escaped.txt",
      "sha256": "deadbeef",
      "size_bytes": 1,
      "description": "escape",
      "installed_at": "2026-04-13T00:00:00Z"
    }
  ]
}
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="ownership manifest is malformed"):
        service.status()
    with pytest.raises(ValueError, match="ownership manifest is malformed"):
        service.remove(force=True)


def test_remove_restores_files_if_a_delete_stage_fails(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should roll back already-staged file removals if a later move fails."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()

    original_replace = Path.replace

    def flaky_replace(self: Path, target: Path) -> Path:
        if self.name == "project.json" and target.name.startswith(".project.json.remove-"):
            raise PermissionError("locked")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", flaky_replace)

    with pytest.raises(PermissionError, match="locked"):
        service.remove()

    assert (asset_repo / ".codex" / "pydex" / "README.md").exists()
    assert (asset_repo / ".codex" / "pydex" / "project.json").exists()
    assert (asset_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()


def test_remove_ignores_backup_cleanup_failures_after_successful_removal(
    asset_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should stay successful if hidden backup cleanup fails after state is gone."""

    monkeypatch.chdir(asset_repo)
    service = AssetInstallService()
    service.install()

    original_unlink = Path.unlink
    backup_unlink_calls = {"count": 0}

    def flaky_unlink(self: Path, missing_ok: bool = False) -> None:
        if ".remove-" in self.name:
            backup_unlink_calls["count"] += 1
            if backup_unlink_calls["count"] > 7:
                raise PermissionError("cleanup locked")
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", flaky_unlink)

    report = service.remove()

    assert report.installed is False
    assert not (asset_repo / ".codex" / "pydex").exists()
    assert not (asset_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()
    assert not list(asset_repo.rglob("*.remove-*"))
