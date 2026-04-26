"""Runtime-layout tests for canonical PyDex state."""

from __future__ import annotations

from pathlib import Path

import pytest

from pydex.state import RuntimeStateService
from pydex.state.layout import CANONICAL_LEDGER_FILES, CURRENT_VIEW_FILES


def _isolate_unmarked_target_root(
    monkeypatch: pytest.MonkeyPatch,
    target_root: Path,
) -> None:
    """Ignore parent repo markers so a tmp child can model a raw external checkout."""

    resolved_target = target_root.resolve()

    def looks_like_project_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and (
            (candidate / "pyproject.toml").is_file()
            or (candidate / ".pydex" / "state").is_dir()
        )

    def looks_like_uninitialized_project_root(candidate: Path) -> bool:
        return candidate.resolve() == resolved_target and (candidate / ".git").exists()

    monkeypatch.setattr("pydex.paths._looks_like_project_root", looks_like_project_root)
    monkeypatch.setattr(
        "pydex.paths._looks_like_uninitialized_project_root",
        looks_like_uninitialized_project_root,
    )


def test_ensure_layout_creates_runtime_directories(tmp_path: Path) -> None:
    """The runtime state service should create the canonical `.pydex` layout."""

    _create_repo_shape(tmp_path)

    service = RuntimeStateService(tmp_path)
    layout = service.ensure_layout()

    assert layout.runtime_root == tmp_path / ".pydex"
    assert layout.state_root.is_dir()
    assert layout.current_root.is_dir()
    assert layout.compatibility_manifest_path.exists() is False
    for ledger_name in CANONICAL_LEDGER_FILES:
        assert layout.ledger_path(ledger_name).exists()
    for filename in CURRENT_VIEW_FILES.values():
        assert not (layout.current_root / filename).exists()


def test_ensure_layout_can_bootstrap_uninitialized_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should be able to create runtime state before pyproject exists."""

    _isolate_unmarked_target_root(monkeypatch, tmp_path)
    service = RuntimeStateService(tmp_path, allow_uninitialized=True)
    layout = service.ensure_layout()

    assert layout.project_root == tmp_path
    assert layout.runtime_root == tmp_path / ".pydex"
    assert layout.state_root.is_dir()
    assert not (tmp_path / "pyproject.toml").exists()


def test_runtime_layout_uses_shared_root_pointer_when_present(tmp_path: Path) -> None:
    """Managed worktree pointers should redirect canonical state to the owner repo."""

    owner_root = tmp_path / "owner"
    _create_repo_shape(owner_root)
    worktree_root = owner_root.parent / ".pydex-worktrees" / owner_root.name / "lane-a"
    _create_repo_shape(worktree_root)
    (worktree_root / ".pydex").mkdir(parents=True)
    (worktree_root / ".pydex" / "shared-root.txt").write_text(
        str(owner_root),
        encoding="utf-8",
    )

    layout = RuntimeStateService(worktree_root).ensure_layout()

    assert layout.project_root == worktree_root
    assert layout.runtime_owner_root == owner_root
    assert layout.runtime_root == owner_root / ".pydex"
    assert layout.compatibility_root == owner_root / ".codex-memory"


def _create_repo_shape(project_root: Path) -> None:
    project_root.mkdir(parents=True, exist_ok=True)
    (project_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (project_root / "src" / "pydex").mkdir(parents=True)
