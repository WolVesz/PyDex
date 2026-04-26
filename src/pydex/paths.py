"""Path helpers for PyDex project discovery and operator execution."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_SHARED_RUNTIME_POINTER = Path(".pydex") / "shared-root.txt"
_MANAGED_WORKTREE_ROOT = ".pydex-worktrees"
_LEGACY_WORKTREE_ROOT = "worktrees"
PYDEX_MODULE_PROBE_TIMEOUT_SECONDS = 30


def find_project_root(start: Path | None = None, *, allow_uninitialized: bool = False) -> Path:
    """Return the nearest PyDex project root from ``start`` or the current directory."""

    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if _looks_like_project_root(candidate):
            return candidate
        if _looks_like_uninitialized_project_root(candidate):
            if allow_uninitialized:
                return candidate
            break
    if allow_uninitialized:
        return current
    message = f"Could not find a PyDex project root from {current}."
    raise FileNotFoundError(message)


def package_root() -> Path:
    """Return the installed package root."""

    return Path(__file__).resolve().parent


def runtime_owner_root(start: Path | None = None, *, allow_uninitialized: bool = False) -> Path:
    """Return the project root that owns the canonical `.pydex` runtime state."""

    project_root = find_project_root(start, allow_uninitialized=allow_uninitialized)
    pointer_path = project_root / _SHARED_RUNTIME_POINTER
    if not pointer_path.is_file():
        return project_root

    raw_target = pointer_path.read_text(encoding="utf-8").strip()
    if not raw_target:
        message = f"Runtime pointer at {pointer_path} is empty."
        raise ValueError(message)

    owner_root = Path(raw_target)
    if not owner_root.is_absolute():
        owner_root = (project_root / owner_root).resolve()
    else:
        owner_root = owner_root.resolve()

    if not _looks_like_project_root(owner_root):
        message = (
            f"Runtime pointer at {pointer_path} does not resolve to a valid PyDex project root: "
            f"{owner_root}"
        )
        raise ValueError(message)
    if owner_root != project_root and not _is_managed_checkout_for_owner(
        checkout_root=project_root,
        owner_root=owner_root,
    ):
        message = (
            f"Runtime pointer at {pointer_path} does not resolve to a managed PyDex owner root "
            f"for this checkout: {owner_root}"
        )
        raise ValueError(message)
    return owner_root


def logging_config_path(start: Path | None = None) -> Path:
    """Return the logging configuration path for the active project."""

    return find_project_root(start) / "config" / "logging.yaml"


def runtime_state_root(start: Path | None = None) -> Path:
    """Return the canonical runtime-state root for the active project."""

    return runtime_owner_root(start) / ".pydex"


def project_runtime_root(start: Path | None = None) -> Path:
    """Return the project-local `.pydex` root for the active checkout."""

    return find_project_root(start) / ".pydex"


def project_operator_root(start: Path | None = None) -> Path:
    """Return the project-local packaged-operator root for the active checkout."""

    return project_runtime_root(start) / "operator"


def compatibility_state_root(start: Path | None = None) -> Path:
    """Return the compatibility bridge root for the active project."""

    return runtime_owner_root(start) / ".codex-memory"


def project_python_executable(start: Path | None = None) -> Path:
    """Return the best runnable Python interpreter for ``python -m pydex``."""

    project_root = find_project_root(start)
    windows_candidate = project_root / ".venv" / "Scripts" / "python.exe"
    posix_candidate = project_root / ".venv" / "bin" / "python"
    for candidate in _preferred_platform_candidates(
        windows_candidate=windows_candidate,
        posix_candidate=posix_candidate,
    ):
        if candidate.exists() and _interpreter_supports_pydex_module(
            candidate,
            project_root=project_root,
        ):
            return candidate
    return Path(sys.executable)


def operator_python_executable(start: Path | None = None) -> Path:
    """Return the best interpreter for packaged PyDex auxiliary commands."""

    operator_root = project_operator_root(start)
    windows_candidate = operator_root / "Scripts" / "python.exe"
    posix_candidate = operator_root / "bin" / "python"
    for candidate in _preferred_platform_candidates(
        windows_candidate=windows_candidate,
        posix_candidate=posix_candidate,
    ):
        if candidate.exists():
            return candidate
    return project_python_executable(start)


def require_auxiliary_operator_python(start: Path | None = None) -> Path:
    """Return the best checkout-local interpreter for hook and MCP auxiliary commands."""

    project_root = find_project_root(start)
    operator_root = project_operator_root(project_root)
    operator_candidates = _preferred_platform_candidates(
        windows_candidate=operator_root / "Scripts" / "python.exe",
        posix_candidate=operator_root / "bin" / "python",
    )
    for candidate in operator_candidates:
        if candidate.exists():
            return candidate
    venv_candidates = _preferred_platform_candidates(
        windows_candidate=project_root / ".venv" / "Scripts" / "python.exe",
        posix_candidate=project_root / ".venv" / "bin" / "python",
    )
    fallback_exists = False
    for candidate in venv_candidates:
        if not candidate.exists():
            continue
        fallback_exists = True
        if _interpreter_supports_pydex_module(candidate, project_root=project_root):
            return candidate
    if fallback_exists:
        message = (
            "PyDex requires a checkout-local auxiliary interpreter under "
            f"{operator_root} or a repo-local `.venv` that can run `python -m pydex`. "
            "The repo-local `.venv` exists but does not currently provide the PyDex module."
        )
        raise FileNotFoundError(message)
    message = (
        "PyDex requires a checkout-local auxiliary interpreter under "
        f"{operator_root} or {project_root / '.venv'}. Create the repo-local environment first."
    )
    raise FileNotFoundError(message)


def operator_command(start: Path | None = None) -> list[str] | None:
    """Return the packaged project-local PyDex command when it exists."""

    operator_root = project_operator_root(start)
    windows_candidate = operator_root / "Scripts" / "pydex.exe"
    posix_candidate = operator_root / "bin" / "pydex"
    for candidate in _preferred_platform_candidates(
        windows_candidate=windows_candidate,
        posix_candidate=posix_candidate,
    ):
        if candidate.exists():
            return [str(candidate)]
    return None


def require_local_operator_python(start: Path | None = None) -> Path:
    """Return the checkout-local packaged operator interpreter or fail closed."""

    operator_root = project_operator_root(start)
    windows_candidate = operator_root / "Scripts" / "python.exe"
    posix_candidate = operator_root / "bin" / "python"
    for candidate in _preferred_platform_candidates(
        windows_candidate=windows_candidate,
        posix_candidate=posix_candidate,
    ):
        if candidate.exists():
            return candidate
    message = (
        "PyDex requires a checkout-local packaged operator under "
        f"{operator_root}. Run the packaged operator setup/install path first."
    )
    raise FileNotFoundError(message)


def _looks_like_project_root(candidate: Path) -> bool:
    return (
        (candidate / "pyproject.toml").is_file()
        or (candidate / ".pydex" / "state").is_dir()
    )


def _looks_like_uninitialized_project_root(candidate: Path) -> bool:
    return (candidate / ".git").exists()


def _preferred_platform_candidates(
    *,
    windows_candidate: Path,
    posix_candidate: Path,
) -> tuple[Path, Path]:
    """Return candidate executables in platform-preferred order."""

    if os.name == "nt":
        return windows_candidate, posix_candidate
    return posix_candidate, windows_candidate


def _is_managed_checkout_for_owner(*, checkout_root: Path, owner_root: Path) -> bool:
    """Return whether a shared-root pointer reflects a managed owner/worktree relationship."""

    for candidate_root in _managed_checkout_roots(owner_root):
        try:
            checkout_root.relative_to(candidate_root)
            return True
        except ValueError:
            continue
    return False


def _managed_checkout_roots(owner_root: Path) -> tuple[Path, Path]:
    """Return the accepted worktree parent roots for one canonical owner repo."""

    return (
        (owner_root.parent / _MANAGED_WORKTREE_ROOT / owner_root.name).resolve(),
        (owner_root / _LEGACY_WORKTREE_ROOT).resolve(),
    )


def _interpreter_supports_pydex_module(
    python_executable: Path,
    *,
    project_root: Path,
) -> bool:
    """Return whether one interpreter can actually execute ``python -m pydex``."""

    probe_environment = dict(os.environ)
    probe_environment.pop("PYTHONPATH", None)
    probe_environment.pop("PYTHONHOME", None)
    probe_cwd = python_executable.parent
    try:
        completed = subprocess.run(
            [
                str(python_executable),
                "-m",
                "pydex",
                "--version",
            ],
            cwd=probe_cwd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            env=probe_environment,
            timeout=PYDEX_MODULE_PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0
