"""Shared toolchain discovery and bootstrap helpers for PyDex workflows."""

from __future__ import annotations

import os
import shutil
import site
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydex.paths import find_project_root

UV_PROBE_TIMEOUT_SECONDS = 10
UV_INSTALL_TIMEOUT_SECONDS = 300
UV_INSTALL_REQUIREMENT = "uv==0.11.7"
UV_INSTALL_DISPLAY = f"python -I -m pip --isolated install {UV_INSTALL_REQUIREMENT}"
UV_VENV_REQUIRED_MESSAGE = (
    "uv is not installed locally. Activate a virtual environment, install PyDex there, "
    "then rerun `pydex setup`; PyDex will not install uv globally."
)

type ToolchainStatus = Literal["ready", "installed", "blocked"]


@dataclass(frozen=True)
class ToolchainCommandResult:
    """A bounded subprocess action used while resolving or bootstrapping tools."""

    name: str
    argv: tuple[str, ...]
    display: str
    returncode: int
    stdout: str
    stderr: str

    def as_dict(self) -> dict[str, object]:
        """Return a public JSON-serializable command record."""

        return {
            "name": self.name,
            "display": self.public_display(),
            "returncode": self.returncode,
        }

    def public_display(self) -> str:
        """Return a sanitized display string for public setup reports."""

        if self.name == "verify_uv":
            return "uv --version"
        if self.name == "install_uv":
            return UV_INSTALL_DISPLAY
        return self.name


@dataclass(frozen=True)
class UVResolutionResult:
    """Resolved uv command plus the verification probes that were attempted."""

    uv_command: tuple[str, ...] | None
    actions: tuple[ToolchainCommandResult, ...]


@dataclass(frozen=True)
class UVBootstrapReport:
    """Result of ensuring uv is available to the active PyDex environment."""

    status: ToolchainStatus
    uv_command: tuple[str, ...] | None
    actions: tuple[ToolchainCommandResult, ...]
    blocked_reasons: tuple[str, ...]


def inspect_uv_command_prefix(*, untrusted_root: Path | None = None) -> UVResolutionResult:
    """Resolve a working uv command and record bounded verification probes."""

    return _inspect_uv_candidates(_uv_command_candidates(untrusted_root=untrusted_root))


def inspect_active_environment_uv() -> UVResolutionResult:
    """Resolve uv from the active interpreter environment only."""

    return _inspect_uv_candidates(_active_environment_uv_candidates())


def _inspect_uv_candidates(candidates: list[tuple[str, ...]]) -> UVResolutionResult:
    """Resolve the first working uv candidate from an ordered candidate list."""

    actions: list[ToolchainCommandResult] = []
    for candidate in _dedupe_candidates(candidates):
        action = _probe_uv_candidate(candidate)
        actions.append(action)
        if action.returncode == 0:
            return UVResolutionResult(uv_command=candidate, actions=tuple(actions))
    return UVResolutionResult(uv_command=None, actions=tuple(actions))


def resolve_uv_command_prefix(*, untrusted_root: Path | None = None) -> tuple[str, ...] | None:
    """Return the first usable uv command prefix, or None when none validates."""

    return inspect_uv_command_prefix(untrusted_root=untrusted_root).uv_command


def bootstrap_uv_in_active_environment(
    *,
    cwd: Path | None = None,
    untrusted_root: Path | None = None,
) -> UVBootstrapReport:
    """Ensure uv is runnable, installing only into the active virtual environment."""

    if not is_active_virtual_environment():
        return UVBootstrapReport(
            status="blocked",
            uv_command=None,
            actions=(),
            blocked_reasons=(UV_VENV_REQUIRED_MESSAGE,),
        )

    first_resolution = inspect_active_environment_uv()
    actions = list(first_resolution.actions)
    if first_resolution.uv_command is not None:
        return UVBootstrapReport(
            status="ready",
            uv_command=first_resolution.uv_command,
            actions=tuple(actions),
            blocked_reasons=(),
        )

    install_result = _install_uv(cwd=cwd)
    actions.append(install_result)
    second_resolution = inspect_active_environment_uv()
    actions.extend(second_resolution.actions)
    if install_result.returncode == 0 and second_resolution.uv_command is not None:
        return UVBootstrapReport(
            status="installed",
            uv_command=second_resolution.uv_command,
            actions=tuple(actions),
            blocked_reasons=(),
        )

    blocked_reasons = ["Unable to install uv automatically."]
    if install_result.returncode == 0:
        blocked_reasons.append("Installed uv, but PyDex could not resolve a working uv command.")
    return UVBootstrapReport(
        status="blocked",
        uv_command=None,
        actions=tuple(actions),
        blocked_reasons=tuple(blocked_reasons),
    )


def is_active_virtual_environment() -> bool:
    """Return whether the current interpreter is running inside a virtual environment."""

    if getattr(sys, "real_prefix", None) is not None:
        return True
    return sys.prefix != sys.base_prefix


def _uv_command_candidates(*, untrusted_root: Path | None) -> list[tuple[str, ...]]:
    candidates: list[tuple[str, ...]] = []
    candidates.extend(_active_environment_uv_candidates())
    root = untrusted_root.resolve() if untrusted_root is not None else _default_untrusted_root()

    path_uv = _trusted_path_executable(shutil.which("uv"), untrusted_root=root)
    if path_uv:
        candidates.append((path_uv,))

    scripts_dir = Path(site.getuserbase()) / ("Scripts" if os.name == "nt" else "bin")
    executable_names = ("uv.exe", "uv") if os.name == "nt" else ("uv",)
    for executable_name in executable_names:
        candidate = scripts_dir / executable_name
        if candidate.exists():
            trusted_candidate = _trusted_path_executable(str(candidate), untrusted_root=root)
            if trusted_candidate:
                candidates.append((trusted_candidate,))

    return candidates


def _active_environment_uv_candidates() -> list[tuple[str, ...]]:
    executable_dir = Path(sys.executable).parent
    executable_names = ("uv.exe", "uv") if os.name == "nt" else ("uv",)
    candidates: list[tuple[str, ...]] = []
    for executable_name in executable_names:
        candidate = executable_dir / executable_name
        if candidate.exists():
            candidates.append((str(candidate.resolve()),))
    return candidates


def _default_untrusted_root() -> Path:
    try:
        return find_project_root(Path.cwd()).resolve()
    except FileNotFoundError:
        return Path.cwd().resolve()


def _trusted_path_executable(candidate: str | None, *, untrusted_root: Path) -> str | None:
    if candidate is None:
        return None
    original_location = _absolute_path_without_link_resolution(Path(candidate))
    candidate_path = Path(candidate).resolve()
    if _path_is_relative_to(original_location, untrusted_root) and not (
        _is_active_environment_executable(original_location)
    ):
        return None
    if _path_is_relative_to(candidate_path, untrusted_root) and not (
        _is_active_environment_executable(candidate_path)
    ):
        return None
    return str(candidate_path)


def _absolute_path_without_link_resolution(path: Path) -> Path:
    return Path(os.path.abspath(path))


def _path_is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _is_active_environment_executable(candidate: Path) -> bool:
    return candidate.parent.resolve() == Path(sys.executable).resolve().parent


def _dedupe_candidates(candidates: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    seen: set[tuple[str, ...]] = set()
    ordered: list[tuple[str, ...]] = []
    for candidate in candidates:
        key = tuple(part.casefold() for part in candidate) if os.name == "nt" else candidate
        if key in seen:
            continue
        seen.add(key)
        ordered.append(candidate)
    return ordered


def _probe_uv_candidate(candidate: tuple[str, ...]) -> ToolchainCommandResult:
    argv = (*candidate, "--version")
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            timeout=UV_PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        return ToolchainCommandResult(
            name="verify_uv",
            argv=argv,
            display=_display_command(argv),
            returncode=-9,
            stdout=_tail_text(_timeout_output(exc.stdout)),
            stderr=_tail_text(f"Timed out after {UV_PROBE_TIMEOUT_SECONDS} seconds."),
        )
    except OSError as exc:
        return ToolchainCommandResult(
            name="verify_uv",
            argv=argv,
            display=_display_command(argv),
            returncode=-1,
            stdout="",
            stderr=str(exc),
        )
    return ToolchainCommandResult(
        name="verify_uv",
        argv=argv,
        display=_display_command(argv),
        returncode=completed.returncode,
        stdout=_tail_text(completed.stdout),
        stderr=_tail_text(completed.stderr),
    )


def _install_uv(*, cwd: Path | None) -> ToolchainCommandResult:
    del cwd
    argv = uv_install_command()
    install_cwd = Path(sys.executable).resolve().parent
    try:
        completed = subprocess.run(
            argv,
            cwd=install_cwd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
            env=isolated_toolchain_environment(),
            timeout=UV_INSTALL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        return ToolchainCommandResult(
            name="install_uv",
            argv=argv,
            display=UV_INSTALL_DISPLAY,
            returncode=-9,
            stdout=_tail_text(_timeout_output(exc.stdout)),
            stderr=_tail_text(f"Timed out after {UV_INSTALL_TIMEOUT_SECONDS} seconds."),
        )
    except OSError as exc:
        return ToolchainCommandResult(
            name="install_uv",
            argv=argv,
            display=UV_INSTALL_DISPLAY,
            returncode=-1,
            stdout="",
            stderr=str(exc),
        )
    return ToolchainCommandResult(
        name="install_uv",
        argv=argv,
        display=UV_INSTALL_DISPLAY,
        returncode=completed.returncode,
        stdout=_tail_text(completed.stdout),
        stderr=_tail_text(completed.stderr),
    )


def uv_install_command() -> tuple[str, ...]:
    """Return the active-interpreter pip command used to install uv."""

    return (sys.executable, "-I", "-m", "pip", "--isolated", "install", UV_INSTALL_REQUIREMENT)


def isolated_toolchain_environment() -> dict[str, str]:
    """Return a subprocess environment scrubbed for toolchain bootstrap commands."""

    environment = os.environ.copy()
    for key in tuple(environment):
        if key.startswith("PYTHON") or key.startswith("PIP_"):
            environment.pop(key, None)
    environment["PYTHONSAFEPATH"] = "1"
    return environment


def _display_command(argv: tuple[str, ...]) -> str:
    return " ".join(argv)


def _tail_text(value: str) -> str:
    return value[-4000:]


def _timeout_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value
