"""Packaging regression tests for release hardening."""

from __future__ import annotations

import json
import subprocess
import tarfile
import zipfile
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _py_launcher() -> str:
    return "py"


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


def _single_archive_member(names: list[str], suffix: str) -> str:
    """Return the unique archive member that ends with ``suffix``."""

    matches = [name for name in names if name.endswith(suffix)]
    assert len(matches) == 1, f"Expected exactly one archive member ending with {suffix!r}."
    return matches[0]


def _venv_python(venv_root: Path) -> Path:
    """Return the Python executable inside one temporary virtual environment."""

    windows_candidate = venv_root / "Scripts" / "python.exe"
    if windows_candidate.exists():
        return windows_candidate
    return venv_root / "bin" / "python"


def test_sdist_excludes_runtime_state_and_local_codex_artifacts(tmp_path: Path) -> None:
    """The source distribution should not ship repo-local runtime or Codex state."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            _py_launcher(),
            "-3.14",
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
    )

    assert result.returncode == 0, result.stdout + result.stderr
    archives = sorted(out_dir.glob("pydex-*.tar.gz"))
    assert archives

    with tarfile.open(archives[-1], "r:gz") as bundle:
        members = bundle.getnames()

    assert not any("/.codex-memory/" in name for name in members)
    assert not any("/.codex/" in name for name in members)
    assert not any("/.pydex/" in name for name in members)
    assert not any("/dist/" in name for name in members)
    readme_member = next(name for name in members if name.endswith("/README.md"))
    with tarfile.open(archives[-1], "r:gz") as bundle:
        readme_file = bundle.extractfile(readme_member)
        assert readme_file is not None
        readme_text = readme_file.read().decode("utf-8")
    assert "/C:/Users/Sean/Documents/Playground/" not in readme_text


def test_wheel_excludes_runtime_state_local_codex_artifacts_and_pycache(
    tmp_path: Path,
) -> None:
    """The wheel should not ship repo-local state, Codex assets, or bytecode cache files."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            _py_launcher(),
            "-3.14",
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


def test_committed_wheel_matches_fresh_build_for_runtime_surface(tmp_path: Path) -> None:
    """The repo-carried wheel should match a fresh build for the shipped runtime surface."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            _py_launcher(),
            "-3.14",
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
    )

    assert result.returncode == 0, result.stdout + result.stderr
    committed = sorted((_repo_root() / "dist").glob("pydex-*.whl"))
    fresh = sorted(out_dir.glob("pydex-*.whl"))
    assert committed
    assert fresh
    suffixes = (
        "pydex/cli/runtime.py",
        "pydex/config/settings.py",
        "pydex/logging_config.py",
        "pydex/paths.py",
        "pydex/review/service.py",
        ".dist-info/METADATA",
        ".dist-info/entry_points.txt",
    )
    assert _read_wheel_members(committed[-1], suffixes) == _read_wheel_members(fresh[-1], suffixes)


def test_committed_wheel_exposes_current_config_surface(tmp_path: Path) -> None:
    """The committed wheel should expose the current packaged config contract at runtime."""

    committed = sorted((_repo_root() / "dist").glob("pydex-*.whl"))
    assert committed
    venv_root = tmp_path / "wheel-runtime"
    create_venv = subprocess.run(
        [_py_launcher(), "-3.14", "-m", "venv", str(venv_root)],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert create_venv.returncode == 0, create_venv.stdout + create_venv.stderr
    python = _venv_python(venv_root)

    install = subprocess.run(
        [str(python), "-m", "pip", "install", str(committed[-1])],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert install.returncode == 0, install.stdout + install.stderr

    config_show = subprocess.run(
        [str(python), "-m", "pydex", "config", "show", "--json"],
        cwd=_repo_root(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert config_show.returncode == 0, config_show.stdout + config_show.stderr
    payload = json.loads(config_show.stdout)
    assert payload["compatibility_bridge_mode"] == "off"
    assert payload["launch_default_command"] == ["status"]
    assert payload["logging_profile"] == "dev"
    assert "default_scope" not in payload
    assert "user_scope_enabled" not in payload


def test_committed_sdist_matches_fresh_build_for_runtime_surface(tmp_path: Path) -> None:
    """The repo-carried sdist should match a fresh build for the shipped runtime surface."""

    out_dir = tmp_path / "dist"
    result = subprocess.run(
        [
            _py_launcher(),
            "-3.14",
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
    )

    assert result.returncode == 0, result.stdout + result.stderr
    committed = sorted((_repo_root() / "dist").glob("pydex-*.tar.gz"))
    fresh = sorted(out_dir.glob("pydex-*.tar.gz"))
    assert committed
    assert fresh
    suffixes = (
        "src/pydex/cli/runtime.py",
        "src/pydex/config/settings.py",
        "src/pydex/logging_config.py",
        "src/pydex/paths.py",
        "src/pydex/review/service.py",
        "pyproject.toml",
        "README.md",
    )
    assert _read_sdist_members(committed[-1], suffixes) == _read_sdist_members(fresh[-1], suffixes)
