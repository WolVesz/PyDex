"""Packaging regression tests for release hardening."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import cast

from packaging.requirements import Requirement

import pydex.paths as paths_module
from pydex.paths import project_python_executable, require_auxiliary_operator_python

PACKAGING_COMMAND_TIMEOUT_SECONDS = 10 * 60
PYPLEXITY_DIRECT_REFERENCE = "git+https://github.com/WolVesz/PyPlexity.git"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _forbidden_local_patterns() -> tuple[re.Pattern[str], ...]:
    unc_pattern = (
        r"(?<![:\\\w])" + re.escape("\\\\") + r"(?!\.\.)[^\\/\s\"']+" + r"[\\/][^\"'\r\n]+"
    )
    return (
        re.compile(r"[A-Za-z]:[\\/](?:Users|Documents|AppData)[\\/][^\"'\r\n]+"),
        re.compile(unc_pattern),
        re.compile(r"(?<![\w.])/(?:home|Users|mnt|opt)/[^\"'\r\n]+"),
        re.compile(r"(?<![\w.])/(?:tmp|var)/" + "pydex-" + r"[^\"'\r\n]+"),
        re.compile(r"Documents[\\/]" + "Playground"),
        re.compile(r"AppData[\\/]Local[\\/]Temp[\\/]" + "pydex-"),
    )


def _python_command() -> tuple[str, ...]:
    return (sys.executable,)


def _read_wheel_members(bundle_path: Path, suffixes: tuple[str, ...]) -> dict[str, bytes]:
    """Return selected wheel members keyed by their suffix path."""

    with zipfile.ZipFile(bundle_path) as bundle:
        names = bundle.namelist()
        return {
            suffix: bundle.read(_single_archive_member(names, suffix))
            for suffix in suffixes
        }


def _read_sdist_members(bundle_path: Path, suffixes: tuple[str, ...]) -> dict[str, bytes]:
    """Return selected source-distribution members keyed by their suffix path."""

    with tarfile.open(bundle_path, "r:gz") as bundle:
        names = bundle.getnames()
        payloads: dict[str, bytes] = {}
        for suffix in suffixes:
            member_name = _single_archive_member(names, suffix)
            member = bundle.extractfile(member_name)
            assert member is not None
            payloads[suffix] = member.read()
    return payloads


def _assert_text_has_no_local_artifacts(text: str, *, label: str) -> None:
    """Assert public archive text has no absolute local path evidence."""

    for pattern in _forbidden_local_patterns():
        assert pattern.search(text) is None, f"{label} contains {pattern.pattern!r}"


def _assert_sdist_text_members_are_public_safe(bundle_path: Path) -> None:
    """Scan every UTF-8 source-distribution member for local path evidence."""

    with tarfile.open(bundle_path, "r:gz") as bundle:
        for member in bundle.getmembers():
            if not member.isfile() or member.size > 2_000_000:
                continue
            extracted = bundle.extractfile(member)
            if extracted is None:
                continue
            raw = extracted.read()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            _assert_text_has_no_local_artifacts(text, label=member.name)


def _single_archive_member(names: list[str], suffix: str) -> str:
    """Return the unique archive member that ends with ``suffix``."""

    matches = [name for name in names if name.endswith(suffix)]
    assert len(matches) == 1, f"Expected exactly one archive member ending with {suffix!r}."
    return matches[0]


def _assert_pyplexity_direct_reference(metadata: str) -> None:
    """Assert package metadata keeps PyPlexity wired to the required GitHub source."""

    requirements = [
        Requirement(line.removeprefix("Requires-Dist:").strip())
        for line in metadata.splitlines()
        if line.startswith("Requires-Dist:")
    ]
    pyplexity_requirements = [
        requirement
        for requirement in requirements
        if requirement.name.casefold() == "pyplexity"
    ]
    assert len(pyplexity_requirements) == 1
    assert pyplexity_requirements[0].url == PYPLEXITY_DIRECT_REFERENCE


def _venv_python(venv_root: Path) -> Path:
    """Return the Python executable inside one temporary virtual environment."""

    windows_candidate = venv_root / "Scripts" / "python.exe"
    if windows_candidate.exists():
        return windows_candidate
    return venv_root / "bin" / "python"


def _venv_script(venv_root: Path, name: str) -> Path:
    """Return one console script inside a temporary virtual environment."""

    windows_candidate = venv_root / "Scripts" / f"{name}.exe"
    if windows_candidate.exists():
        return windows_candidate
    return venv_root / "bin" / name


def _build_wheel(out_dir: Path) -> Path:
    """Build a fresh wheel and return its path."""

    result = subprocess.run(
        [*_python_command(), "-m", "uv", "build", "--wheel", "--out-dir", str(out_dir)],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    fresh = sorted(out_dir.glob("pydex-*.whl"))
    assert fresh
    return fresh[-1]


def _create_venv(venv_root: Path) -> Path:
    """Create one temporary virtual environment and return its Python executable."""

    result = subprocess.run(
        [*_python_command(), "-m", "venv", str(venv_root)],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return _venv_python(venv_root)


def _install_wheel(
    python: Path,
    wheel_path: Path,
    *,
    no_deps: bool,
) -> None:
    """Install one wheel into one temporary environment."""

    argv = [str(python), "-m", "pip", "install"]
    if no_deps:
        argv.append("--no-deps")
    argv.append(str(wheel_path))
    result = subprocess.run(
        argv,
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_sdist_excludes_runtime_state_and_local_codex_artifacts(tmp_path: Path) -> None:
    """The source distribution should not ship repo-local runtime or Codex state."""

    stale_dist_artifact = _repo_root() / "dist" / "stale-local-artifact.txt"
    stale_dist_artifact.parent.mkdir(exist_ok=True)
    stale_dist_artifact.write_text("local build output must not ship\n", encoding="utf-8")
    out_dir = tmp_path / "dist"
    try:
        result = subprocess.run(
            [
                *_python_command(),
                "-m",
                "uv",
                "build",
                "--sdist",
                "--out-dir",
                str(out_dir),
            ],
            cwd=_repo_root(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
    finally:
        stale_dist_artifact.unlink(missing_ok=True)

    assert result.returncode == 0, result.stdout + result.stderr
    archives = sorted(out_dir.glob("pydex-*.tar.gz"))
    assert archives

    with tarfile.open(archives[-1], "r:gz") as bundle:
        members = bundle.getnames()

    assert not any("/.codex-memory/" in name for name in members)
    assert not any("/.codex/" in name for name in members)
    assert not any("/.pydex/" in name for name in members)
    assert not any("/dist/" in name for name in members)
    assert not any("/docs/plans/" in name for name in members)
    assert not any("/docs/proofs/" in name for name in members)
    assert not any(name.endswith("stale-local-artifact.txt") for name in members)
    _assert_sdist_text_members_are_public_safe(archives[-1])


def test_wheel_excludes_runtime_state_local_codex_artifacts_and_pycache(
    tmp_path: Path,
) -> None:
    """The wheel should not ship repo-local state, Codex assets, or bytecode cache files."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            *_python_command(),
            "-m",
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(out_dir),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    archives = sorted(out_dir.glob("pydex-*.whl"))
    assert archives

    with zipfile.ZipFile(archives[-1]) as bundle:
        members = bundle.namelist()
        metadata_member = next(name for name in members if name.endswith(".dist-info/METADATA"))
        metadata = bundle.read(metadata_member).decode("utf-8")

    assert not any(".codex-memory/" in name for name in members)
    assert not any(".codex/" in name for name in members)
    assert not any(".pydex/" in name for name in members)
    assert not any("__pycache__/" in name for name in members)
    assert "Requires-Dist: click" in metadata
    assert "Requires-Dist: pydantic" in metadata
    _assert_pyplexity_direct_reference(metadata)


def test_fresh_wheel_contains_current_runtime_surface(tmp_path: Path) -> None:
    """The freshly built wheel should contain the shipped runtime surface."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            *_python_command(),
            "-m",
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(out_dir),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    fresh = sorted(out_dir.glob("pydex-*.whl"))
    assert fresh
    suffixes = (
        "pydex/cli/app.py",
        "pydex/cli/runtime.py",
        "pydex/config/settings.py",
        "pydex/initialize/service.py",
        "pydex/logging_config.py",
        "pydex/paths.py",
        "pydex/review/plan/service.py",
        "pydex/review/service.py",
        "pydex/toolchain.py",
        "pydex/workflows/develop/service.py",
        ".dist-info/METADATA",
        ".dist-info/entry_points.txt",
    )
    members = _read_wheel_members(fresh[-1], suffixes)
    assert set(members) == set(suffixes)
    metadata = members[".dist-info/METADATA"].decode("utf-8")
    _assert_pyplexity_direct_reference(metadata)


def test_fresh_wheel_exposes_current_config_surface(tmp_path: Path) -> None:
    """The fresh wheel should expose the current packaged config contract at runtime."""

    out_dir = tmp_path / "dist"
    build = subprocess.run(
        [
            *_python_command(),
            "-m",
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(out_dir),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    fresh = sorted(out_dir.glob("pydex-*.whl"))
    assert fresh
    venv_root = tmp_path / "wheel-runtime"
    create_venv = subprocess.run(
        [*_python_command(), "-m", "venv", str(venv_root)],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert create_venv.returncode == 0, create_venv.stdout + create_venv.stderr
    python = _venv_python(venv_root)

    install = subprocess.run(
        [str(python), "-m", "pip", "install", str(fresh[-1])],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert install.returncode == 0, install.stdout + install.stderr

    config_show = subprocess.run(
        [str(python), "-m", "pydex", "config", "show", "--json"],
        cwd=_repo_root(),
        env={
            **os.environ,
            "PYDEX_CODEX_CONFIG_PATH": str(tmp_path / "missing-codex-config.toml"),
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert config_show.returncode == 0, config_show.stdout + config_show.stderr
    payload = json.loads(config_show.stdout)
    assert payload["compatibility_bridge_mode"] == "off"
    assert payload["launch_default_command"] == ["status"]
    assert payload["logging_profile"] == "dev"
    assert payload["codex_policy_status"] == "ready"
    assert payload["codex_policy"]["profiles"]["planning"]["model_reasoning_effort"] == "xhigh"
    assert "default_scope" not in payload
    assert "user_scope_enabled" not in payload


def test_installed_wheel_probe_rejects_missing_runtime_dependencies(tmp_path: Path) -> None:
    """The interpreter readiness probe should fail when wheel runtime deps are absent."""

    wheel = _build_wheel(tmp_path / "dist")
    python = _create_venv(tmp_path / "broken-runtime")
    _install_wheel(python, wheel, no_deps=True)

    assert (
        paths_module._interpreter_supports_pydex_module(
            python,
            project_root=_repo_root(),
        )
        is False
    )


def test_repo_local_venv_probe_prefers_installed_wheel_when_project_shadows_pydex(
    tmp_path: Path,
) -> None:
    """Interpreter selection should not be fooled by a project-local `pydex` package."""

    wheel = _build_wheel(tmp_path / "dist")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='shadow-app'\n", encoding="utf-8")
    (tmp_path / "pydex").mkdir(parents=True)
    (tmp_path / "pydex" / "__init__.py").write_text(
        'raise RuntimeError("shadowed local pydex package")\n',
        encoding="utf-8",
    )
    python = _create_venv(tmp_path / ".venv")
    _install_wheel(python, wheel, no_deps=False)

    assert (
        paths_module._interpreter_supports_pydex_module(
            python,
            project_root=tmp_path,
        )
        is True
    )
    assert project_python_executable(tmp_path) == python
    assert require_auxiliary_operator_python(tmp_path) == python


def test_self_contained_target_venv_preserves_pydex_after_setup_and_sync(
    tmp_path: Path,
) -> None:
    """The README install path should keep PyDex runnable after target project sync."""

    out_dir = tmp_path / "dist"
    build = subprocess.run(
        [
            *_python_command(),
            "-m",
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(out_dir),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    fresh = sorted(out_dir.glob("pydex-*.whl"))
    assert fresh
    with tempfile.TemporaryDirectory(prefix="pydex-target-") as target_tmp:
        target_root = Path(target_tmp) / "target-app"
        target_root.mkdir()
        venv_root = target_root / ".venv"
        create_venv = subprocess.run(
            [*_python_command(), "-m", "venv", str(venv_root)],
            cwd=target_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
        assert create_venv.returncode == 0, create_venv.stdout + create_venv.stderr
        python = _venv_python(venv_root)

        install = subprocess.run(
            [str(python), "-m", "pip", "install", str(fresh[-1])],
            cwd=target_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
        assert install.returncode == 0, install.stdout + install.stderr
        assert sorted(path.name for path in target_root.iterdir()) == [".venv"]

        pydex_command = _venv_script(venv_root, "pydex")
        setup = subprocess.run(
            [str(pydex_command), "setup", "--json"],
            cwd=target_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
        assert setup.returncode == 0, setup.stdout + setup.stderr
        setup_payload = cast(dict[str, object], json.loads(setup.stdout))
        assert setup_payload["status"] == "ready"
        assert setup_payload["project_root"] == str(target_root)
        assert setup_payload["toolchain_status"] == "installed"
        raw_uv_command = setup_payload["uv_command"]
        assert isinstance(raw_uv_command, list)
        uv_parts = cast(list[object], raw_uv_command)
        assert all(isinstance(part, str) for part in uv_parts)
        uv_argv = cast(list[str], uv_parts)
        assert Path(uv_argv[0]).resolve() == _venv_script(venv_root, "uv").resolve()
        assert not (target_root / "pyproject.toml").exists()
        assert not (target_root / "src").exists()

        (target_root / "src" / "target_app").mkdir(parents=True)
        (target_root / "src" / "target_app" / "__init__.py").write_text("", encoding="utf-8")
        (target_root / "pyproject.toml").write_text(
            "[build-system]\n"
            'requires = ["hatchling>=1.27.0"]\n'
            'build-backend = "hatchling.build"\n\n'
            "[project]\n"
            'name = "target-app"\n'
            'version = "0.1.0"\n'
            'requires-python = ">=3.14"\n'
            "dependencies = []\n\n"
            "[tool.hatch.build.targets.wheel]\n"
            'packages = ["src/target_app"]\n',
            encoding="utf-8",
        )

        sync = subprocess.run(
            [*uv_argv, "sync", "--inexact"],
            cwd=target_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
        assert sync.returncode == 0, sync.stdout + sync.stderr

        status = subprocess.run(
            [str(pydex_command), "status", "--json"],
            cwd=target_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
        )
        assert status.returncode == 0, status.stdout + status.stderr
        assert json.loads(status.stdout)["project_root"] == str(target_root)


def test_fresh_sdist_contains_current_runtime_surface(tmp_path: Path) -> None:
    """The freshly built sdist should contain the shipped runtime surface and policies."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            *_python_command(),
            "-m",
            "uv",
            "build",
            "--sdist",
            "--out-dir",
            str(out_dir),
        ],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=PACKAGING_COMMAND_TIMEOUT_SECONDS,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    fresh = sorted(out_dir.glob("pydex-*.tar.gz"))
    assert fresh
    suffixes = (
        "src/pydex/cli/app.py",
        "src/pydex/cli/runtime.py",
        "src/pydex/config/settings.py",
        "src/pydex/initialize/service.py",
        "src/pydex/logging_config.py",
        "src/pydex/paths.py",
        "src/pydex/review/plan/service.py",
        "src/pydex/review/service.py",
        "src/pydex/toolchain.py",
        "src/pydex/workflows/develop/service.py",
        "pyproject.toml",
        "README.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
    )
    members = _read_sdist_members(fresh[-1], suffixes)
    assert set(members) == set(suffixes)
