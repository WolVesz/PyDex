"""Service tests for project-local PyDex hooks."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pydex.hooks import service as hook_service_module
from pydex.hooks.service import HookService
from pydex.paths import operator_python_executable

from .conftest import seed_notification_runtime


def test_install_creates_hooks_json_manifest_and_asset_root(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should materialize project-local hook config and durable install state."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    operator_python = (
        notification_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    )
    operator_python.parent.mkdir(parents=True, exist_ok=True)
    operator_python.write_text("", encoding="utf-8")

    report = HookService().install()

    assert report.status == "installed"
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    assert hooks_json_path.is_file()
    payload = json.loads(hooks_json_path.read_text(encoding="utf-8"))
    command = payload["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
    assert ".pydex" in command
    assert "operator" in command
    assert "--project-root" in command
    assert (notification_repo / ".pydex" / "hooks" / "install-state.json").is_file()
    assert (notification_repo / ".pydex" / "assets" / "ownership-manifest.json").is_file()


def test_status_reports_present_after_install(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should show a clean present installation after install."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()

    report = service.status()

    assert report.status == "present"
    assert report.managed_files == ["hooks.json"]
    assert any("--project-root" in note for note in report.notes)


def test_install_and_status_allow_repo_local_venv_fallback(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hook install should accept a repo-local `.venv` when packaged operator is absent."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    operator_python = notification_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()
    venv_python = notification_repo / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True, exist_ok=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_true(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr("pydex.paths._interpreter_supports_pydex_module", probe_true)

    service = HookService()
    install_report = service.install()
    status_report = service.status()
    hooks_payload = json.loads(
        (notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json").read_text(
            encoding="utf-8"
        )
    )

    assert install_report.status == "installed"
    assert status_report.status == "present"
    assert ".venv" in hooks_payload["hooks"]["PostToolUse"][0]["hooks"][0]["command"]


def test_install_is_idempotent_when_hook_file_is_unchanged(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second install should preserve existing managed hook files cleanly."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()

    first = service.install()
    second = service.install()

    assert first.status == "installed"
    assert second.status == "installed"
    assert service.status().status == "present"


def test_install_blocks_unmanaged_existing_hooks_json(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should fail closed on an unmanaged existing hooks.json file."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.parent.mkdir(parents=True, exist_ok=True)
    hooks_json_path.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="unmanaged project-local hook file"):
        HookService().install()
    assert not (notification_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()
    assert not (notification_repo / ".codex" / "pydex" / "hooks" / "README.md").exists()


def test_install_force_restores_modified_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forced install should restore a locally modified managed hook file."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.write_text("manual edit\n", encoding="utf-8")

    report = service.install(force=True)

    assert report.status == "installed"
    assert "manual edit" not in hooks_json_path.read_text(encoding="utf-8")


def test_install_restores_missing_managed_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should recreate a missing managed hook file from the manifest."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.unlink()

    report = service.install()

    assert report.status == "installed"
    assert hooks_json_path.is_file()


def test_install_rolls_back_new_assets_when_hook_write_fails(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hook install should roll back newly introduced assets on a later write failure."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    def fail_write(_documents: object) -> None:
        raise OSError("simulated hook write failure")

    monkeypatch.setattr(hook_service_module, "write_text_documents_atomically", fail_write)

    with pytest.raises(OSError, match="simulated hook write failure"):
        HookService().install()

    assert not (notification_repo / ".pydex" / "assets" / "ownership-manifest.json").exists()
    assert not (notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json").exists()
    assert not (notification_repo / ".codex" / "pydex" / "hooks" / "README.md").exists()
    assert not (notification_repo / ".pydex" / "hooks" / "install-state.json").exists()


def test_install_restores_existing_assets_when_hook_write_fails_after_refresh(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hook install should restore preexisting asset state after a refresh-backed failure."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    asset_readme_path = notification_repo / ".codex" / "pydex" / "hooks" / "README.md"
    manifest_path = notification_repo / ".pydex" / "assets" / "ownership-manifest.json"
    original_asset_readme = asset_readme_path.read_text(encoding="utf-8")
    original_manifest = manifest_path.read_text(encoding="utf-8")

    def fake_asset_install() -> object:
        asset_readme_path.write_text("refreshed asset\n", encoding="utf-8")
        manifest_path.write_text('{"bundle_id":"mutated"}\n', encoding="utf-8")
        return SimpleNamespace(installed=True)

    def fail_write(_documents: object) -> None:
        raise OSError("simulated hook write failure")

    monkeypatch.setattr(service.asset_service, "install", fake_asset_install)
    monkeypatch.setattr(hook_service_module, "write_text_documents_atomically", fail_write)

    with pytest.raises(OSError, match="simulated hook write failure"):
        service.install()

    assert asset_readme_path.read_text(encoding="utf-8") == original_asset_readme
    assert manifest_path.read_text(encoding="utf-8") == original_manifest


def test_remove_blocks_modified_hook_without_force(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail closed when the managed hook file was edited locally."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.write_text("manual edit\n", encoding="utf-8")

    report = service.remove()

    assert report.status == "blocked"
    assert report.blocked_reasons


def test_remove_returns_absent_without_manifest(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should report an absent installation when no manifest exists."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    report = HookService().remove()

    assert report.status == "absent"


def test_remove_preserves_asset_readme_and_clears_hook_files(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should clear hook-managed files without deleting asset-owned placeholders."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()

    report = service.remove(force=True)

    assert report.status == "removed"
    assert not (notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json").exists()
    assert (notification_repo / ".codex" / "pydex" / "hooks" / "README.md").is_file()
    assert not (notification_repo / ".pydex" / "hooks" / "install-state.json").exists()


def test_status_returns_absent_without_installation(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should report absent when no managed hook installation exists."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    report = HookService().status()

    assert report.status == "absent"


def test_status_flags_missing_managed_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when a managed hook file disappears."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.unlink()

    report = service.status()

    assert report.status == "blocked"
    assert "Managed hook file is missing" in report.blocked_reasons[0]


def test_status_flags_modified_managed_hook_file(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when a managed hook file changes unexpectedly."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    hooks_json_path.write_text("manual edit\n", encoding="utf-8")

    report = service.status()

    assert report.status == "blocked"
    assert "modified outside PyDex" in report.blocked_reasons[0]


def test_install_fails_closed_without_any_local_auxiliary_interpreter(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should refuse to generate hook commands without any local auxiliary interpreter."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    operator_python = notification_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()
    venv_python = notification_repo / ".venv" / "Scripts" / "python.exe"
    if venv_python.exists():
        venv_python.unlink()

    with pytest.raises(FileNotFoundError, match="checkout-local auxiliary interpreter"):
        HookService().install()


def test_status_blocks_when_local_operator_runtime_is_missing(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed if the installed hook command no longer matches checkout."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    operator_python = notification_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    operator_python.unlink()

    report = service.status()

    assert report.status == "blocked"
    assert any(
        "current checkout-local operator runtime" in reason for reason in report.blocked_reasons
    )


def test_install_blocks_incomplete_manifest_ownership(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install should fail closed when the hook manifest omits hooks.json ownership."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="manifest is incomplete"):
        service.install()


def test_status_blocks_incomplete_manifest_ownership(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when the hook manifest omits hooks.json ownership."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.status()

    assert report.status == "blocked"
    assert any("manifest is incomplete" in reason for reason in report.blocked_reasons)


def test_remove_blocks_incomplete_manifest_ownership(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail closed when the hook manifest omits hooks.json ownership."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"] = []
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = service.remove()

    assert report.status == "blocked"
    assert any("manifest is incomplete" in reason for reason in report.blocked_reasons)
    assert (notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json").is_file()


def test_status_rejects_malformed_manifest(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed hook manifests should fail closed."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    manifest_path.write_text("{bad json}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="malformed"):
        service.status()


def test_status_rejects_manifest_path_escape(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status should fail closed when a manifest path escapes the managed hook root."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"][0]["relative_path"] = "..\\..\\outside.txt"
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="malformed"):
        service.status()


def test_remove_rejects_manifest_path_escape(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove should fail closed when a manifest path escapes the managed hook root."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    service = HookService()
    service.install()
    manifest_path = notification_repo / ".pydex" / "hooks" / "install-state.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["managed_files"][0]["relative_path"] = "..\\..\\outside.txt"
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="malformed"):
        service.remove()


def test_post_tool_use_remains_observational_when_notifications_block(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The post-tool-use hook should never block the workflow on notification failures."""

    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)

    def fake_scan(
        self: object,
        *,
        webhook_url: str | None = None,
        delivery_mode: str = "auto",
    ) -> object:
        del self, webhook_url, delivery_mode
        raise ValueError("notification state unavailable")

    monkeypatch.setattr("pydex.hooks.service.NotificationService.scan", fake_scan)

    report = HookService().post_tool_use()

    assert report.status == "observed"
    assert report.notification_scan_status == "blocked"
    assert report.warnings == ["notification state unavailable"]


def test_post_tool_use_keeps_webhook_delivery_off_the_hot_path(
    notification_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Installed hooks should stay local-only unless delivery is explicitly requested."""

    seed_notification_runtime(notification_repo, blocked=True)
    monkeypatch.chdir(notification_repo)
    monkeypatch.setenv("PYDEX_NOTIFICATION_WEBHOOK_URL", "https://example.test/hook")

    def fail_deliver(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("webhook delivery should not run from post-tool-use")

    monkeypatch.setattr("pydex.notifications.service.NotificationService._deliver", fail_deliver)

    report = HookService().post_tool_use()

    assert report.status == "observed"
    assert report.notification_scan_status == "emitted"
    assert report.warnings == []


def test_helper_paths_and_command_rendering_cover_platform_fallbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Private helpers should cover interpreter and command rendering edge cases."""

    repo_root = tmp_path
    (repo_root / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    windows_python = repo_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    posix_python = repo_root / ".pydex" / "operator" / "bin" / "python"
    windows_python.parent.mkdir(parents=True)
    posix_python.parent.mkdir(parents=True)
    posix_python.write_text("", encoding="utf-8")

    assert operator_python_executable(repo_root) == posix_python

    monkeypatch.setattr(hook_service_module.os, "name", "posix")
    windows_python.write_text("", encoding="utf-8")

    assert operator_python_executable(repo_root) == posix_python
    command = hook_service_module._command_string(posix_python, repo_root)
    assert " -m pydex.hooks post-tool-use --project-root " in command
    assert str(repo_root) in command
    assert hook_service_module._dedupe_preserve_order(["a", "a", "", "b"]) == ["a", "b"]


def test_install_uses_checkout_local_operator_when_runtime_state_is_shared(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worktree-local hook installs should point at the active checkout operator path."""

    owner_root = tmp_path / "owner"
    notification_repo = owner_root / "worktrees" / "lane-a"
    notification_repo.mkdir(parents=True)
    (owner_root / "pyproject.toml").write_text("[project]\nname='owner'\n", encoding="utf-8")
    (notification_repo / "pyproject.toml").write_text(
        "[project]\nname='sample-notify'\n",
        encoding="utf-8",
    )
    pointer_path = notification_repo / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")
    (notification_repo / "config").mkdir()
    (notification_repo / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (notification_repo / "config" / "pydex.yaml").write_text(
        "compatibility_bridge_mode: 'off'\nlogging_profile: dev\n",
        encoding="utf-8",
    )
    (notification_repo / "src" / "sample_notify").mkdir(parents=True)
    (notification_repo / "src" / "sample_notify" / "__init__.py").write_text("", encoding="utf-8")
    (notification_repo / ".venv" / "Scripts").mkdir(parents=True)
    (notification_repo / ".venv" / "Scripts" / "python.exe").write_text("", encoding="utf-8")
    seed_notification_runtime(notification_repo)
    monkeypatch.chdir(notification_repo)
    local_operator = notification_repo / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_operator = owner_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_operator.parent.mkdir(parents=True, exist_ok=True)
    owner_operator.write_text("", encoding="utf-8")
    local_operator.write_text("", encoding="utf-8")

    report = HookService().install()

    assert report.status == "installed"
    hooks_json_path = notification_repo / ".codex" / "pydex" / "hooks" / "hooks.json"
    command = json.loads(hooks_json_path.read_text(encoding="utf-8"))["hooks"]["PostToolUse"][0][
        "hooks"
    ][0]["command"]
    assert str(local_operator) in command
    assert str(owner_operator) not in command
