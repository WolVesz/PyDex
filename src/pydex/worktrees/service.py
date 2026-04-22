"""Git worktree helpers for conservative PyDex team orchestration."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydex.models.state import WorkPacketRecord, WorktreeRecord
from pydex.state.service import RuntimeStateService


@dataclass(frozen=True)
class GitWorktreeSnapshot:
    """One registered git worktree."""

    path: Path
    branch: str | None
    head: str | None
    bare: bool
    detached: bool


@dataclass(frozen=True)
class ProvisionedWorktree:
    """Resolved worktree assignment for one packet."""

    worktree_id: str
    work_id: str
    branch: str
    base_branch: str
    path: Path
    status: str
    wave_id: str | None
    notes: tuple[str, ...] = ()
    dirty: bool | None = None
    git_registered: bool | None = None


class WorktreeService:
    """Provision, inspect, and close PyDex-managed git worktrees."""

    def __init__(self, start: Path | None = None):
        self.runtime = RuntimeStateService(start)

    def derive_worktree_root(self) -> Path:
        """Return the only allowed parent root for PyDex-managed worktrees."""

        owner_root = self.runtime.layout.runtime_owner_root
        return owner_root.parent / ".pydex-worktrees" / owner_root.name

    def current_branch(self) -> str:
        """Return the current branch for the canonical owner repo."""

        self._require_owner_root()
        try:
            completed = self._run_git(
                ["rev-parse", "--abbrev-ref", "HEAD"],
                cwd=self.runtime.layout.runtime_owner_root,
            )
        except ValueError as exc:
            if _is_unborn_head_error(str(exc)):
                message = (
                    "Current repo has no initial commit yet. Create the initial commit before "
                    "running `pydex team` so new worktrees have a concrete base branch."
                )
                raise ValueError(message) from exc
            raise
        branch = completed.stdout.strip()
        if not branch or branch == "HEAD":
            message = (
                "Current HEAD is detached. Run `pydex team` from a concrete branch so new "
                "worktrees have an explicit base branch."
            )
            raise ValueError(message)
        return branch

    def list_registered_worktrees(self) -> list[GitWorktreeSnapshot]:
        """Return the currently registered git worktrees for the owner repository."""

        completed = self._run_git(
            ["worktree", "list", "--porcelain"],
            cwd=self.runtime.layout.runtime_owner_root,
        )
        snapshots: list[GitWorktreeSnapshot] = []
        current: dict[str, str] = {}
        for raw_line in completed.stdout.splitlines():
            line = raw_line.strip()
            if not line:
                if current:
                    snapshots.append(_worktree_snapshot(current))
                    current = {}
                continue
            key, _, value = line.partition(" ")
            current[key] = value
        if current:
            snapshots.append(_worktree_snapshot(current))
        return snapshots

    def provision(
        self,
        *,
        packet: WorkPacketRecord,
        wave_id: str,
    ) -> tuple[WorktreeRecord, ProvisionedWorktree]:
        """Provision a git worktree for one selected packet."""

        self._require_owner_root()
        base_branch = self.current_branch()
        worktree_root = self.derive_worktree_root()
        worktree_root.mkdir(parents=True, exist_ok=True)

        branch = _branch_name(packet.work_id)
        relative_name = _path_component(packet.work_id)
        target_path = (worktree_root / relative_name).resolve()
        self._assert_under_worktree_root(target_path)
        registered = self.list_registered_worktrees()
        for snapshot in registered:
            if snapshot.path.resolve() == target_path:
                message = f"Worktree path is already registered for another lane: {target_path}"
                raise ValueError(message)
            if snapshot.branch == branch:
                message = (
                    f"Branch `{branch}` is already attached to another worktree at "
                    f"{snapshot.path}."
                )
                raise ValueError(message)
        if target_path.exists():
            message = f"Worktree path already exists and is not managed by PyDex: {target_path}"
            raise ValueError(message)

        command = ["worktree", "add"]
        if not self._branch_exists(branch):
            command.extend(["-b", branch, str(target_path), base_branch])
        else:
            command.extend([str(target_path), branch])
        self._run_git(command, cwd=self.runtime.layout.runtime_owner_root)

        pointer_path = target_path / ".pydex" / "shared-root.txt"
        try:
            pointer_path.parent.mkdir(parents=True, exist_ok=True)
            pointer_path.write_text(
                str(self.runtime.layout.runtime_owner_root),
                encoding="utf-8",
            )
        except OSError as exc:
            try:
                self._run_git(
                    ["worktree", "remove", "--force", str(target_path)],
                    cwd=self.runtime.layout.runtime_owner_root,
                )
            except ValueError as cleanup_exc:
                message = (
                    "Failed to write the shared runtime pointer after provisioning the "
                    f"worktree at {target_path}: {exc}. Cleanup also failed: {cleanup_exc}"
                )
                raise ValueError(message) from exc
            message = (
                "Failed to write the shared runtime pointer after provisioning the "
                f"worktree at {target_path}: {exc}"
            )
            raise ValueError(message) from exc

        worktree_id = _worktree_id(packet.work_id)
        record = WorktreeRecord(
            timestamp=_utc_now(),
            worktree_id=worktree_id,
            work_id=packet.work_id,
            event="provision",
            status="active",
            branch=branch,
            base_branch=base_branch,
            path=str(target_path),
            wave_id=wave_id,
            merge_priority=packet.merge_priority,
            integration_strategy=packet.integration_strategy,
            summary=f"Provisioned worktree for {packet.work_id}.",
            notes=[
                "Canonical runtime state remains shared through `.pydex/shared-root.txt`.",
            ],
        )
        assignment = ProvisionedWorktree(
            worktree_id=worktree_id,
            work_id=packet.work_id,
            branch=branch,
            base_branch=base_branch,
            path=target_path,
            status="active",
            wave_id=wave_id,
            notes=(
                "Provisioned under the PyDex-managed worktree root.",
                "Canonical runtime state is shared with the owner repo.",
            ),
            dirty=False,
            git_registered=True,
        )
        return record, assignment

    def close(
        self,
        *,
        active_entry: WorktreeRecord,
        force: bool = False,
    ) -> tuple[WorktreeRecord, ProvisionedWorktree]:
        """Close a previously provisioned worktree."""

        self._require_owner_root()
        target_path = Path(active_entry.path).resolve()
        self._assert_under_worktree_root(target_path)
        registered = {
            snapshot.path.resolve(): snapshot for snapshot in self.list_registered_worktrees()
        }
        snapshot = registered.get(target_path)
        if snapshot is None:
            message = f"Worktree is not currently registered with git: {target_path}"
            raise ValueError(message)

        dirty = self._is_dirty_worktree(target_path)
        if dirty and not force:
            message = (
                f"Worktree `{active_entry.work_id}` has uncommitted changes. "
                "Rerun with --force or clean the worktree first."
            )
            raise ValueError(message)

        command = ["worktree", "remove"]
        if force:
            command.append("--force")
        command.append(str(target_path))
        self._run_git(command, cwd=self.runtime.layout.runtime_owner_root)

        record = WorktreeRecord(
            timestamp=_utc_now(),
            worktree_id=active_entry.worktree_id,
            work_id=active_entry.work_id,
            event="close",
            status="closed",
            branch=active_entry.branch,
            base_branch=active_entry.base_branch,
            path=active_entry.path,
            wave_id=active_entry.wave_id,
            merge_priority=active_entry.merge_priority,
            integration_strategy=active_entry.integration_strategy,
            summary=f"Closed worktree for {active_entry.work_id}.",
            notes=(["Closed with --force."] if force else []),
        )
        assignment = ProvisionedWorktree(
            worktree_id=active_entry.worktree_id,
            work_id=active_entry.work_id,
            branch=active_entry.branch,
            base_branch=active_entry.base_branch,
            path=target_path,
            status="closed",
            wave_id=active_entry.wave_id,
            notes=("Worktree path was removed from git registration.",),
            dirty=dirty,
            git_registered=False,
        )
        return record, assignment

    def observe_assignment(
        self,
        *,
        entry: WorktreeRecord,
    ) -> ProvisionedWorktree:
        """Return the current git-backed status for a durable worktree entry."""

        return self.observe_assignments(entries=[entry])[0]

    def observe_assignments(
        self,
        *,
        entries: Sequence[WorktreeRecord],
    ) -> list[ProvisionedWorktree]:
        """Return the current git-backed status for many durable worktree entries."""

        registered = {
            snapshot.path.resolve(): snapshot for snapshot in self.list_registered_worktrees()
        }
        return [
            self._assignment_from_snapshot(
                entry=entry,
                registered=registered,
            )
            for entry in entries
        ]

    def _branch_exists(self, branch: str) -> bool:
        completed = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            cwd=self.runtime.layout.runtime_owner_root,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        return completed.returncode == 0

    def _is_dirty_worktree(self, path: Path) -> bool:
        completed = self._run_git(
            ["status", "--porcelain=v1", "--untracked-files=all"],
            cwd=path,
        )
        return bool(completed.stdout.strip())

    def _require_owner_root(self) -> None:
        if self.runtime.layout.project_root != self.runtime.layout.runtime_owner_root:
            message = (
                "Run `pydex team` from the canonical owner repo, not from a provisioned "
                "worktree."
            )
            raise ValueError(message)

    def _assert_under_worktree_root(self, path: Path) -> None:
        root = self.derive_worktree_root().resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            message = f"Worktree path escapes the PyDex-managed worktree root: {path}"
            raise ValueError(message) from exc

    def _run_git(
        self,
        argv: list[str],
        *,
        cwd: Path,
    ) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            ["git", *argv],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        if completed.returncode == 0:
            return completed
        stderr = completed.stderr.strip()
        stdout = completed.stdout.strip()
        details = stderr or stdout or "unknown git failure"
        message = f"`git {' '.join(argv)}` failed in {cwd}: {details}"
        raise ValueError(message)

    def _assignment_from_snapshot(
        self,
        *,
        entry: WorktreeRecord,
        registered: dict[Path, GitWorktreeSnapshot],
    ) -> ProvisionedWorktree:
        """Project one durable worktree entry into observed git-backed state."""

        target_path = Path(entry.path).resolve()
        snapshot = registered.get(target_path)
        path_exists = target_path.exists()
        if entry.status == "active" and not path_exists:
            message = f"Recorded active worktree path no longer exists: {target_path}"
            raise ValueError(message)
        if entry.status == "active" and snapshot is None:
            message = f"Recorded active worktree is no longer registered with git: {target_path}"
            raise ValueError(message)
        dirty: bool | None = None
        if snapshot is not None and path_exists:
            dirty = self._is_dirty_worktree(target_path)
        return ProvisionedWorktree(
            worktree_id=entry.worktree_id,
            work_id=entry.work_id,
            branch=entry.branch,
            base_branch=entry.base_branch,
            path=target_path,
            status=entry.status,
            wave_id=entry.wave_id,
            notes=tuple(entry.notes),
            dirty=dirty,
            git_registered=snapshot is not None,
        )


def _worktree_snapshot(raw: dict[str, str]) -> GitWorktreeSnapshot:
    """Convert one porcelain block into a typed git-worktree snapshot."""

    branch_ref = raw.get("branch")
    branch: str | None = None
    if branch_ref:
        branch = branch_ref.removeprefix("refs/heads/")
    return GitWorktreeSnapshot(
        path=Path(raw["worktree"]).resolve(),
        branch=branch,
        head=raw.get("HEAD"),
        bare="bare" in raw,
        detached=branch is None,
    )


def _path_component(work_id: str) -> str:
    """Return a filesystem-safe worktree folder name."""

    normalized = "".join(character if character.isalnum() else "-" for character in work_id)
    return normalized.strip("-") or "work"


def _branch_name(work_id: str) -> str:
    """Return the deterministic branch name for a worktree lane."""

    return f"pydex/{_path_component(work_id)}"


def _worktree_id(work_id: str) -> str:
    """Return a durable-enough worktree identifier."""

    return (
        f"wt-{_path_component(work_id)}-"
        f"{_utc_now().strftime('%Y%m%dt%H%M%S').lower()}-"
        f"{uuid4().hex[:8]}"
    )


def _is_unborn_head_error(message: str) -> bool:
    """Return whether a wrapped git error indicates an unborn or ambiguous HEAD."""

    normalized = message.lower()
    return (
        "ambiguous argument 'head'" in normalized
        or "unknown revision or path not in the working tree" in normalized
        or "needed a single revision" in normalized
        or "bad revision 'head'" in normalized
    )


def _utc_now() -> datetime:
    """Return the current UTC timestamp."""

    return datetime.now(tz=UTC)
