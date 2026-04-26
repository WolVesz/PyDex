"""Shared uv resolver and bootstrap tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

import pydex.toolchain as toolchain


def test_resolve_uv_prefers_active_virtualenv_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The active interpreter environment should win before PATH and user-base uv."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    active_uv = scripts_dir / _uv_executable_name()
    active_uv.write_text("", encoding="utf-8")
    path_uv = tmp_path / "path" / _uv_executable_name()
    path_uv.parent.mkdir()
    path_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, scripts_dir)

    def fake_which(name: str) -> str | None:
        return str(path_uv) if name == "uv" else None

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    seen: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        assert kwargs["timeout"] == toolchain.UV_PROBE_TIMEOUT_SECONDS
        return subprocess.CompletedProcess(argv, 0, stdout="uv 1.0\n", stderr="")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    assert toolchain.resolve_uv_command_prefix(untrusted_root=tmp_path / "target") == (
        str(active_uv.resolve()),
    )
    assert seen == [(str(active_uv.resolve()), "--version")]


def test_resolve_uv_skips_broken_candidates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Broken trampolines should be probed and skipped before using a fallback."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    active_uv = scripts_dir / _uv_executable_name()
    active_uv.write_text("", encoding="utf-8")
    path_uv = tmp_path / "path" / _uv_executable_name()
    path_uv.parent.mkdir()
    path_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, scripts_dir)

    def fake_which(name: str) -> str | None:
        return str(path_uv) if name == "uv" else None

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(argv: tuple[str, ...], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        returncode = 1 if argv[0] == str(active_uv.resolve()) else 0
        return subprocess.CompletedProcess(argv, returncode, stdout="", stderr="broken")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix(untrusted_root=tmp_path / "target")

    assert report.uv_command == (str(path_uv),)
    assert [action.returncode for action in report.actions] == [1, 0]


def test_resolve_uv_skips_repo_local_path_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A target-repo uv executable found through PATH should not be trusted."""

    repo_uv = tmp_path / _uv_executable_name()
    repo_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, tmp_path / ".venv" / _scripts_dir_name())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_which(name: str) -> str | None:
        return str(repo_uv) if name == "uv" else None

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("repo-local PATH uv must not be executed")

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix()

    assert report.uv_command is None
    assert report.actions == ()


def test_resolve_uv_skips_repo_root_path_candidate_from_subdirectory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repo-root uv should be skipped even when PyDex starts below the repo root."""

    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    nested = tmp_path / "src"
    nested.mkdir()
    repo_uv = tmp_path / _uv_executable_name()
    repo_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, tmp_path / ".venv" / _scripts_dir_name())
    monkeypatch.chdir(nested)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_which(name: str) -> str | None:
        return str(repo_uv) if name == "uv" else None

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("repo-root PATH uv must not be executed from a subdirectory")

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix()

    assert report.uv_command is None
    assert report.actions == ()


def test_resolve_uv_skips_repo_local_symlink_path_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repo-local PATH symlink should be rejected by its original location."""

    outside_uv = tmp_path / "outside" / _uv_executable_name()
    outside_uv.parent.mkdir()
    outside_uv.write_text("", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    repo_uv = repo / _uv_executable_name()
    try:
        repo_uv.symlink_to(outside_uv)
    except OSError as exc:  # pragma: no cover - depends on Windows developer mode.
        pytest.skip(f"symlink creation unavailable: {exc}")
    _patch_interpreter(monkeypatch, tmp_path / ".venv" / _scripts_dir_name())
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_which(name: str) -> str | None:
        return str(repo_uv) if name == "uv" else None

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("repo-local PATH symlink uv must not be executed")

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix(untrusted_root=repo)

    assert report.uv_command is None
    assert report.actions == ()


def test_resolve_uv_uses_userbase_only_after_successful_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """User-base fallback should be returned only after `uv --version` succeeds."""

    userbase = tmp_path / "userbase"
    scripts_dir = userbase / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    user_uv = scripts_dir / _uv_executable_name()
    user_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, tmp_path / ".venv" / _scripts_dir_name())
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(userbase))

    def fake_run(argv: tuple[str, ...], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout="uv 1.0\n", stderr="")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    assert toolchain.resolve_uv_command_prefix(untrusted_root=tmp_path / "target") == (
        str(user_uv.resolve()),
    )


def test_resolve_uv_probe_timeout_uses_next_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolver probes should be bounded and continue after a timed-out candidate."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    active_uv = scripts_dir / _uv_executable_name()
    active_uv.write_text("", encoding="utf-8")
    path_uv = tmp_path / "path" / _uv_executable_name()
    path_uv.parent.mkdir()
    path_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, scripts_dir)

    def fake_which(name: str) -> str | None:
        return str(path_uv) if name == "uv" else None

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(argv: tuple[str, ...], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[0] == str(active_uv.resolve()):
            raise subprocess.TimeoutExpired(
                cmd=argv,
                timeout=float(kwargs["timeout"]),
                output="partial",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="uv 1.0\n", stderr="")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix(untrusted_root=tmp_path / "target")

    assert report.uv_command == (str(path_uv),)
    assert [action.returncode for action in report.actions] == [-9, 0]


def test_bootstrap_uv_installs_into_active_virtualenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup bootstrap should install uv into the current venv and then verify it."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    active_uv = scripts_dir / _uv_executable_name()
    _patch_interpreter(monkeypatch, scripts_dir)
    monkeypatch.setattr(toolchain.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(argv: tuple[str, ...], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[:5] == (
            str(Path(toolchain.sys.executable)),
            "-I",
            "-m",
            "pip",
            "--isolated",
        ):
            assert argv == (
                str(Path(toolchain.sys.executable)),
                "-I",
                "-m",
                "pip",
                "--isolated",
                "install",
                toolchain.UV_INSTALL_REQUIREMENT,
            )
            assert "--user" not in argv
            assert kwargs["cwd"] == scripts_dir.resolve()
            assert kwargs["env"]["PYTHONSAFEPATH"] == "1"
            assert "PYTHONPATH" not in kwargs["env"]
            assert "PIP_TARGET" not in kwargs["env"]
            assert "PIP_USER" not in kwargs["env"]
            assert "PIP_CONFIG_FILE" not in kwargs["env"]
            assert kwargs["timeout"] == toolchain.UV_INSTALL_TIMEOUT_SECONDS
            active_uv.write_text("", encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, stdout="installed", stderr="")
        assert kwargs["timeout"] == toolchain.UV_PROBE_TIMEOUT_SECONDS
        return subprocess.CompletedProcess(argv, 0, stdout="uv 1.0\n", stderr="")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=tmp_path)

    assert report.status == "installed"
    assert report.uv_command == (str(active_uv.resolve()),)
    assert [action.name for action in report.actions] == ["install_uv", "verify_uv"]


def test_bootstrap_uv_installs_active_virtualenv_even_when_path_uv_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should make the active venv self-contained instead of using global uv."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    active_uv = scripts_dir / _uv_executable_name()
    path_uv = tmp_path / "path" / _uv_executable_name()
    path_uv.parent.mkdir()
    path_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, scripts_dir)
    monkeypatch.setattr(toolchain.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_which(name: str) -> str | None:
        return str(path_uv) if name == "uv" else None

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)

    seen: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if argv[:5] == (
            str(Path(toolchain.sys.executable)),
            "-I",
            "-m",
            "pip",
            "--isolated",
        ):
            active_uv.write_text("", encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, stdout="installed", stderr="")
        if argv[0] == str(active_uv.resolve()):
            return subprocess.CompletedProcess(argv, 0, stdout="uv active\n", stderr="")
        raise AssertionError("setup bootstrap must not probe ambient PATH uv before install")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(
        cwd=tmp_path,
        untrusted_root=tmp_path / "target",
    )

    assert report.status == "installed"
    assert report.uv_command == (str(active_uv.resolve()),)
    assert str(path_uv) not in {argv[0] for argv in seen}


def test_bootstrap_uv_install_ignores_target_repo_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A repo-local pip module should not be importable during setup uv bootstrap."""

    target_repo = tmp_path / "target"
    target_repo.mkdir()
    (target_repo / "pip.py").write_text("raise SystemExit('shadowed pip')\n", encoding="utf-8")
    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    _patch_interpreter(monkeypatch, scripts_dir)
    monkeypatch.setattr(toolchain.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(argv: tuple[str, ...], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert argv[:3] == (str(Path(toolchain.sys.executable)), "-I", "-m")
        assert kwargs["cwd"] == scripts_dir.resolve()
        assert kwargs["cwd"] != target_repo
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="network unavailable")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=target_repo)

    assert report.status == "blocked"
    assert report.actions[0].display == toolchain.UV_INSTALL_DISPLAY


def test_bootstrap_uv_install_scrubs_pip_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Host pip configuration should not redirect setup installs outside the active venv."""

    scripts_dir = tmp_path / ".venv" / _scripts_dir_name()
    scripts_dir.mkdir(parents=True)
    _patch_interpreter(monkeypatch, scripts_dir)
    monkeypatch.setattr(toolchain.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(tmp_path / "base"))
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))
    monkeypatch.setenv("PIP_TARGET", str(tmp_path / "outside"))
    monkeypatch.setenv("PIP_USER", "1")
    monkeypatch.setenv("PIP_CONFIG_FILE", str(tmp_path / "pip.ini"))

    def fake_run(argv: tuple[str, ...], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert argv == toolchain.uv_install_command()
        assert "--isolated" in argv
        assert "PIP_TARGET" not in kwargs["env"]
        assert "PIP_USER" not in kwargs["env"]
        assert "PIP_CONFIG_FILE" not in kwargs["env"]
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="network unavailable")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=tmp_path)

    assert report.status == "blocked"


def test_resolve_uv_does_not_use_py_launcher_module_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolver should not run `py -m uv`, which can import repo-local modules."""

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "uv.py").write_text("raise SystemExit('shadowed')\n", encoding="utf-8")
    py_launcher = tmp_path / "Windows" / "py.exe"
    py_launcher.parent.mkdir()
    py_launcher.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, tmp_path / ".venv" / _scripts_dir_name())
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_which(name: str) -> str | None:
        return str(py_launcher) if name == "py" else None

    def fake_run(argv: tuple[str, ...], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if "-m" in argv and "uv" in argv:
            raise AssertionError("resolver must not execute `py -m uv`")
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.inspect_uv_command_prefix(untrusted_root=repo)

    assert report.uv_command is None
    assert report.actions == ()


def test_bootstrap_uv_blocks_outside_virtualenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup bootstrap should not install uv globally when no venv is active."""

    _patch_interpreter(monkeypatch, tmp_path / "Python314")
    monkeypatch.setattr(toolchain.sys, "prefix", str(tmp_path / "Python314"))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(tmp_path / "Python314"))
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("setup must not install uv outside an active venv")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=tmp_path)

    assert report.status == "blocked"
    assert report.uv_command is None
    assert report.actions == ()
    assert report.blocked_reasons == (toolchain.UV_VENV_REQUIRED_MESSAGE,)


def test_bootstrap_uv_blocks_outside_virtualenv_even_when_path_uv_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should not accept ambient global uv when PyDex is outside a venv."""

    python_root = tmp_path / "Python314"
    path_uv = tmp_path / "global" / _uv_executable_name()
    path_uv.parent.mkdir()
    path_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, python_root)
    monkeypatch.setattr(toolchain.sys, "prefix", str(python_root))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(python_root))
    def fake_which(name: str) -> str | None:
        del name
        return str(path_uv)

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("setup must not probe or install uv outside an active venv")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=tmp_path)

    assert report.status == "blocked"
    assert report.uv_command is None
    assert report.actions == ()
    assert report.blocked_reasons == (toolchain.UV_VENV_REQUIRED_MESSAGE,)


def test_bootstrap_uv_blocks_outside_virtualenv_even_when_interpreter_adjacent_uv_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup should not accept a global uv beside a non-venv Python executable."""

    python_root = tmp_path / "Python314"
    python_root.mkdir()
    adjacent_uv = python_root / _uv_executable_name()
    adjacent_uv.write_text("", encoding="utf-8")
    _patch_interpreter(monkeypatch, python_root)
    monkeypatch.setattr(toolchain.sys, "prefix", str(python_root))
    monkeypatch.setattr(toolchain.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(toolchain.shutil, "which", _missing_executable)
    monkeypatch.setattr(toolchain.site, "getuserbase", lambda: str(tmp_path / "userbase"))

    def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise AssertionError("setup must not probe or install adjacent uv outside a venv")

    monkeypatch.setattr(toolchain.subprocess, "run", fake_run)

    report = toolchain.bootstrap_uv_in_active_environment(cwd=tmp_path)

    assert report.status == "blocked"
    assert report.uv_command is None
    assert report.actions == ()
    assert report.blocked_reasons == (toolchain.UV_VENV_REQUIRED_MESSAGE,)


def _patch_interpreter(monkeypatch: pytest.MonkeyPatch, scripts_dir: Path) -> None:
    python_name = "python.exe" if toolchain.os.name == "nt" else "python"
    monkeypatch.setattr(toolchain.sys, "executable", str(scripts_dir / python_name))


def _missing_executable(name: str) -> str | None:
    del name
    return None


def _scripts_dir_name() -> str:
    return "Scripts" if toolchain.os.name == "nt" else "bin"


def _uv_executable_name() -> str:
    return "uv.exe" if toolchain.os.name == "nt" else "uv"
