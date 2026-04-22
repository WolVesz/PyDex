"""Path resolution tests for the PyDex package foundation."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from pydex import paths as paths_module
from pydex.paths import (
    compatibility_state_root,
    find_project_root,
    logging_config_path,
    operator_command,
    operator_python_executable,
    package_root,
    project_operator_root,
    project_python_executable,
    require_auxiliary_operator_python,
    require_local_operator_python,
    runtime_owner_root,
    runtime_state_root,
)


def _repo_root() -> Path:
    """Return the repository root for packaging-backed path tests."""

    return Path(__file__).resolve().parents[1]


def _venv_python(venv_root: Path) -> Path:
    """Return the Python executable inside one temporary virtual environment."""

    windows_candidate = venv_root / "Scripts" / "python.exe"
    if windows_candidate.exists():
        return windows_candidate
    return venv_root / "bin" / "python"


def _create_venv(venv_root: Path) -> Path:
    """Create one temporary virtual environment and return its Python executable."""

    create_venv = subprocess.run(
        ["py", "-3.14", "-m", "venv", str(venv_root)],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert create_venv.returncode == 0, create_venv.stdout + create_venv.stderr
    return _venv_python(venv_root)


def _install_committed_wheel(
    python: Path,
    wheel_path: Path,
    *,
    no_deps: bool,
) -> None:
    """Install the committed wheel into one temporary environment."""

    argv = [str(python), "-m", "pip", "install"]
    if no_deps:
        argv.append("--no-deps")
    argv.append(str(wheel_path))
    install = subprocess.run(
        argv,
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert install.returncode == 0, install.stdout + install.stderr


def test_find_project_root_walks_up_from_nested_path(tmp_path: Path) -> None:
    """Project root detection should work from nested directories."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "sample_app").mkdir(parents=True)
    nested = tmp_path / "src" / "sample_app" / "nested"
    nested.mkdir(parents=True)

    assert find_project_root(nested) == tmp_path


def test_find_project_root_raises_when_repo_shape_is_missing(tmp_path: Path) -> None:
    """Project root detection should fail loudly outside a PyDex repo."""

    with pytest.raises(FileNotFoundError):
        find_project_root(tmp_path)


def test_helper_paths_are_resolved_from_project_root(tmp_path: Path) -> None:
    """Derived config and runtime paths should stay under the repo root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    (tmp_path / "src" / "sample_app").mkdir(parents=True)

    assert logging_config_path(tmp_path) == tmp_path / "config" / "logging.yaml"
    assert runtime_state_root(tmp_path) == tmp_path / ".pydex"
    assert compatibility_state_root(tmp_path) == tmp_path / ".codex-memory"


def test_runtime_owner_root_rejects_empty_pointer(tmp_path: Path) -> None:
    """An empty shared-root pointer should fail closed."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = tmp_path / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("\n", encoding="utf-8")

    with pytest.raises(ValueError, match="is empty"):
        runtime_owner_root(tmp_path)


def test_runtime_owner_root_rejects_invalid_pointer_target(tmp_path: Path) -> None:
    """A shared-root pointer should resolve to a valid PyDex project root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = tmp_path / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text(str(tmp_path / "missing-owner"), encoding="utf-8")

    with pytest.raises(ValueError, match="does not resolve to a valid PyDex project root"):
        runtime_owner_root(tmp_path)


def test_runtime_owner_root_resolves_relative_pointer(tmp_path: Path) -> None:
    """A relative shared-root pointer should resolve from the current project root."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    worktree_root = owner_root / "worktrees" / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")

    assert runtime_owner_root(worktree_root) == owner_root.resolve()
    assert runtime_state_root(worktree_root) == owner_root.resolve() / ".pydex"
    assert compatibility_state_root(worktree_root) == owner_root.resolve() / ".codex-memory"


def test_runtime_owner_root_rejects_pointer_to_unrelated_valid_repo(tmp_path: Path) -> None:
    """A shared-root pointer must only target the owner for this checkout, not any valid repo."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    unrelated_root = tmp_path / "other-owner"
    unrelated_root.mkdir()
    (unrelated_root / "pyproject.toml").write_text(
        "[project]\nname='pydex-other'\n",
        encoding="utf-8",
    )

    worktree_root = owner_root.parent / ".pydex-worktrees" / owner_root.name / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text(str(unrelated_root), encoding="utf-8")

    with pytest.raises(ValueError, match="managed PyDex owner root"):
        runtime_owner_root(worktree_root)


def test_operator_helpers_prefer_checkout_local_operator_over_shared_runtime(
    tmp_path: Path,
) -> None:
    """Operator helpers should stay anchored to the active checkout even with shared state."""

    owner_root = tmp_path / "owner"
    owner_root.mkdir()
    (owner_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    owner_python = owner_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    owner_python.parent.mkdir(parents=True)
    owner_python.write_text("", encoding="utf-8")

    worktree_root = owner_root / "worktrees" / "lane-a"
    worktree_root.mkdir(parents=True)
    (worktree_root / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    pointer_path = worktree_root / ".pydex" / "shared-root.txt"
    pointer_path.parent.mkdir(parents=True)
    pointer_path.write_text("..\\..", encoding="utf-8")
    local_python = worktree_root / ".pydex" / "operator" / "Scripts" / "python.exe"
    local_python.parent.mkdir(parents=True, exist_ok=True)
    local_python.write_text("", encoding="utf-8")
    local_launcher = worktree_root / ".pydex" / "operator" / "Scripts" / "pydex.exe"
    local_launcher.write_text("", encoding="utf-8")

    assert project_operator_root(worktree_root) == worktree_root / ".pydex" / "operator"
    assert operator_python_executable(worktree_root) == local_python
    assert require_local_operator_python(worktree_root) == local_python
    assert operator_command(worktree_root) == [str(local_launcher)]


def test_require_local_operator_python_fails_closed_when_missing(tmp_path: Path) -> None:
    """Checkout-local packaged-operator helpers should fail closed when absent."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError, match="checkout-local packaged operator"):
        require_local_operator_python(tmp_path)


def test_require_auxiliary_operator_python_falls_back_to_repo_local_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auxiliary operator helpers should accept a repo-local `.venv` fallback."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_true(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_true)

    assert require_auxiliary_operator_python(tmp_path) == venv_python


def test_require_auxiliary_operator_python_rejects_nonimportable_repo_local_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repo-local `.venv` fallback must actually be able to run the PyDex module."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_false(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_false)

    with pytest.raises(FileNotFoundError, match="can run `python -m pydex`"):
        require_auxiliary_operator_python(tmp_path)


def test_project_python_executable_falls_back_when_repo_local_venv_is_not_runnable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Launch fallback should ignore a repo-local `.venv` that cannot import PyDex."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='pydex'\n", encoding="utf-8")
    venv_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    def probe_false(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr(paths_module, "_interpreter_supports_pydex_module", probe_false)

    assert project_python_executable(tmp_path) == Path(sys.executable)


def test_interpreter_supports_pydex_module_requires_a_runnable_cli(tmp_path: Path) -> None:
    """The readiness probe should fail when a local wheel install is missing runtime deps."""

    committed = sorted((_repo_root() / "dist").glob("pydex-*.whl"))
    assert committed
    venv_root = tmp_path / "broken-runtime"
    python = _create_venv(venv_root)
    _install_committed_wheel(python, committed[-1], no_deps=True)

    assert (
        paths_module._interpreter_supports_pydex_module(
            python,
            project_root=_repo_root(),
        )
        is False
    )


def test_repo_local_venv_probe_prefers_installed_wheel_even_when_project_shadows_pydex(
    tmp_path: Path,
) -> None:
    """Interpreter selection should not be fooled by a project-local `pydex` shadow package."""

    committed = sorted((_repo_root() / "dist").glob("pydex-*.whl"))
    assert committed
    (tmp_path / "pyproject.toml").write_text("[project]\nname='shadow-app'\n", encoding="utf-8")
    (tmp_path / "pydex").mkdir(parents=True)
    (tmp_path / "pydex" / "__init__.py").write_text(
        'raise RuntimeError("shadowed local pydex package")\n',
        encoding="utf-8",
    )
    venv_root = tmp_path / ".venv"
    python = _create_venv(venv_root)
    _install_committed_wheel(python, committed[-1], no_deps=False)

    assert (
        paths_module._interpreter_supports_pydex_module(
            python,
            project_root=tmp_path,
        )
        is True
    )
    assert project_python_executable(tmp_path) == python
    assert require_auxiliary_operator_python(tmp_path) == python


def test_package_root_points_to_installed_package_dir() -> None:
    """The package root helper should resolve to the package directory."""

    assert package_root().name == "pydex"
