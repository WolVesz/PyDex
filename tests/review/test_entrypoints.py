"""Entry-point and helper tests for the PyDex review runtime."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import pydex.review as review_package
from pydex.models.state import (
    DecisionRecord,
    PlanRevisionRecord,
    WorkPacketRecord,
    WorkPacketUpdateRecord,
    WorkStatusRecord,
)
from pydex.review import __main__ as review_main
from pydex.review import app as review_app_module
from pydex.review import service as review_service_module
from pydex.review.service import (
    ReviewValidationExecution,
    ReviewWorkflowService,
    _command_report,
    _dedupe_preserve_order,
    _is_absolute_pattern,
    _is_ignored_scope_path,
    _materialize_validation_command,
    _pass_id,
    _pyplexity_enabled,
    _revision_priority,
    _split_command,
    _validation_name,
)
from pydex.state.ledger import write_model_ledgers_atomically
from pydex.state.replay import _merge_packet_updates
from pydex.state.service import RuntimeStateService


def _py_uv_command(_project_root: Path | None = None) -> tuple[str, ...]:
    del _project_root
    return ("py", "-3.14", "-m", "uv")


def _missing_uv(_project_root: Path | None = None) -> None:
    del _project_root
    return None


def _seed_review_runtime(project_root: Path) -> None:
    (project_root / "pyproject.toml").write_text("[project]\nname='sample-app'\n", encoding="utf-8")
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "logging.yaml").write_text("version: 1\n", encoding="utf-8")
    (project_root / "src" / "pydex" / "review").mkdir(parents=True, exist_ok=True)
    (project_root / "src" / "pydex" / "review" / "service.py").write_text(
        '"""review runtime"""\n',
        encoding="utf-8",
    )
    (project_root / "tests" / "review").mkdir(parents=True, exist_ok=True)
    (project_root / "tests" / "review" / "test_runtime.py").write_text(
        '"""review tests"""\n\n\ndef test_ok() -> None:\n    assert True\n',
        encoding="utf-8",
    )
    (project_root / "docs").mkdir(parents=True, exist_ok=True)
    (project_root / "docs" / "review-engine.md").write_text("# Review Engine\n", encoding="utf-8")

    runtime = RuntimeStateService(project_root)
    runtime.ensure_layout()
    timestamp = datetime.now(tz=UTC)
    write_model_ledgers_atomically(
        [
            (
                runtime.layout.ledger_path("decision-log"),
                [
                    DecisionRecord(
                        timestamp=timestamp,
                        decision_id="dec-intent",
                        status="accepted",
                        kind="intent_contract",
                        plan_revision="plan-r1",
                        intent_id="intent-current",
                        target_outcome="Build the PyDex review runtime.",
                        desired_final_output="A review runtime with durable pass history.",
                        purpose="Operators need a first-class recursive review surface.",
                        qa_scope_input="Ship the native review runtime.",
                        accepted_defaults=["Use uv."],
                        confidence=0.93,
                    )
                ],
            ),
            (
                runtime.layout.ledger_path("progress-ledger"),
                [
                    PlanRevisionRecord(
                        timestamp=timestamp,
                        record_type="plan_revision",
                        plan_revision="plan-r1",
                        status="accepted",
                        summary="Accepted plan.",
                        authoritative_projection="pydex plan show",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-048-develop-engine",
                        status="done",
                        title="Implement the PyDex develop engine",
                        objective="Encode the develop workflow.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=[],
                        handoff_target="pydex develop",
                        allowed_write_paths=["src/pydex/review/**", "tests/review/**", "docs/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=["uv run pytest tests/review -q"],
                    ),
                    WorkStatusRecord(
                        timestamp=timestamp,
                        record_type="work_status",
                        work_id="work-048-develop-engine",
                        status="done",
                        summary="Completed work-048.",
                        plan_revision="plan-r1",
                        validation_state="passed",
                        actor="pydex",
                    ),
                    WorkPacketRecord(
                        timestamp=timestamp,
                        record_type="work_packet",
                        work_id="work-049-review-runtime",
                        status="queued",
                        title="Implement the PyDex review runtime",
                        objective="Encode the recursive review loop.",
                        plan_revision="plan-r1",
                        authoritative_packet=True,
                        dependencies=["work-048-develop-engine"],
                        handoff_target="pydex review",
                        allowed_write_paths=["docs/**"],
                        forbidden_write_paths=["src/pydex/mcp/**"],
                        validation_commands=["uv run pytest tests/review -q"],
                    ),
                ],
            ),
            (runtime.layout.ledger_path("session-ledger"), []),
        ]
    )
    runtime.write_current_views()


def test_review_package_getattr_and_main_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The review package should lazy-load its service and run the module entrypoint."""

    captured: dict[str, bool] = {}

    def fake_app() -> None:
        captured["called"] = True

    monkeypatch.setattr(review_main, "app", fake_app)

    assert review_package.ReviewWorkflowService is ReviewWorkflowService
    review_main.main()

    assert captured["called"] is True
    with pytest.raises(AttributeError):
        _ = review_package.not_a_real_symbol


def test_review_helper_functions_cover_merge_revision_and_command_logic(
    tmp_path: Path,
) -> None:
    """Helper functions should behave deterministically for review packets."""

    packet = WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id="work-049-review-runtime",
        status="queued",
        title="Implement the review runtime",
        objective="Build the review runtime.",
        plan_revision="plan-r1",
        authoritative_packet=True,
        dependencies=[],
        handoff_target="pydex review",
        allowed_write_paths=["docs/**"],
        forbidden_write_paths=["src/pydex/mcp/**"],
        validation_commands=["uv run pytest tests/review -q"],
    )
    update = WorkPacketUpdateRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet_update",
        work_id="work-049-review-runtime",
        status="ready",
        plan_revision="plan-r1",
        title="Updated review title",
        why_now="Updated rationale",
        allowed_write_paths=["src/pydex/review/**"],
        forbidden_write_paths=["tests/legacy/**"],
        validation_commands=["uv run pyright src/pydex/review"],
    )

    merged = _merge_packet_updates(packet, [update])
    report = _command_report(
        ReviewValidationExecution(
            name="tests",
            display="uv run pytest tests/review -q",
            argv=["uv", "run", "pytest", "tests/review", "-q"],
            returncode=0,
            stdout="ok",
            stderr="",
        )
    )
    absolute_path = (tmp_path / "README.md").resolve().as_posix()

    assert merged.title == "Updated review title"
    assert merged.validation_commands == ["uv run pyright src/pydex/review"]
    assert _revision_priority("plan-r1", "plan-r1") == 2
    assert _revision_priority(None, "plan-r1") == 1
    assert _revision_priority("plan-r2", "plan-r1") == 0
    assert _validation_name(["uv", "run", "pytest"], 1) == "tests"
    assert _validation_name(["uv", "run", "pyright"], 2) == "typecheck"
    assert _validation_name(["uv", "run", "ruff", "check"], 3) == "lint"
    assert _validation_name(["uv", "run", "pip-audit"], 4) == "dependency_audit"
    assert _validation_name(["uv", "run", "pyplexity", "check"], 5) == "quality_gate"
    assert _validation_name(["python", "-m", "pydex"], 6) == "validation_6"
    assert _split_command("uv run pytest tests/review -q")[0] == "uv"
    assert _split_command('"C:/Program Files/Python/python.exe" -m pytest')[0] == (
        "C:/Program Files/Python/python.exe"
    )
    assert _materialize_validation_command(
        ["uv", "run", "pytest"],
        uv_command_prefix=("py", "-3.14", "-m", "uv"),
    ) == ["py", "-3.14", "-m", "uv", "run", "pytest"]
    assert _materialize_validation_command(
        ["python", "-m", "pydex"],
        uv_command_prefix=("py", "-3.14", "-m", "uv"),
    ) == ["python", "-m", "pydex"]
    assert _is_absolute_pattern(absolute_path)
    assert not _is_absolute_pattern("docs/**")
    assert _is_ignored_scope_path(".pydex/review/latest-pass.json")
    assert not _is_ignored_scope_path("src/pydex/review/service.py")
    assert _dedupe_preserve_order(["a", "a", "b", ""]) == ["a", "b"]
    assert _pass_id("work-049-review-runtime").startswith("review-work-049-review-runtime-")
    assert report.name == "tests"


def test_run_validation_commands_fail_closed_without_uv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation should fail cleanly when uv cannot be resolved locally."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr("pydex.review.service._resolve_uv_command_prefix", _missing_uv)

    service = ReviewWorkflowService(tmp_path)
    packet = service.inspect_current_review("work-049-review-runtime")
    results, blocked = service._run_validation_commands(
        WorkPacketRecord(
            timestamp=datetime.now(tz=UTC),
            record_type="work_packet",
            work_id=packet.target_work_id or "work-049-review-runtime",
            status="queued",
            title="Implement the review runtime",
            objective="Build the review runtime.",
            validation_commands=["uv run pytest tests/review -q"],
        )
    )

    assert results == []
    assert blocked == ["uv is not installed locally. Install it before review."]


def test_run_validation_commands_convert_startup_failure_to_blocked_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review validation should translate startup failures into blocked reasons."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(
        "pydex.review.service._resolve_uv_command_prefix",
        _py_uv_command,
    )

    def fake_run(*_args: object, **_kwargs: object) -> SimpleNamespace:
        raise OSError("missing executable")

    monkeypatch.setattr("pydex.review.service.subprocess.run", fake_run)

    service = ReviewWorkflowService(tmp_path)
    packet = WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id="work-049-review-runtime",
        status="queued",
        title="Implement the review runtime",
        objective="Build the review runtime.",
        validation_commands=["missing-tool --check"],
    )

    results, blocked = service._run_validation_commands(packet)

    assert len(results) == 1
    assert results[0].returncode == -127
    assert results[0].evidence_status == "blocked"
    assert "Could not start review validation command `missing-tool --check`" in blocked[0]


def test_run_validation_commands_timeout_becomes_blocked_reason(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review validation subprocesses should be bounded and reported cleanly."""

    _seed_review_runtime(tmp_path)
    monkeypatch.setattr(
        "pydex.review.service._resolve_uv_command_prefix",
        _py_uv_command,
    )

    def fake_run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        assert kwargs["timeout"] == review_service_module._VALIDATION_COMMAND_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(cmd=argv, timeout=30, output="partial")

    monkeypatch.setattr("pydex.review.service.subprocess.run", fake_run)

    service = ReviewWorkflowService(tmp_path)
    packet = WorkPacketRecord(
        timestamp=datetime.now(tz=UTC),
        record_type="work_packet",
        work_id="work-049-review-runtime",
        status="queued",
        title="Implement the review runtime",
        objective="Build the review runtime.",
        validation_commands=["uv run pytest"],
    )

    results, blocked = service._run_validation_commands(packet)

    assert len(results) == 1
    assert results[0].returncode == -9
    assert results[0].stdout == "partial"
    assert blocked == [
        "tests timed out after 1800 seconds: uv run pytest",
    ]


def test_pyplexity_enabled_uses_toml_table_not_text_search(tmp_path: Path) -> None:
    """Review should only require PyPlexity when the TOML table is actually present."""

    (tmp_path / "pyproject.toml").write_text(
        "# [tool.pyplexity]\n[project]\nname = 'sample'\n",
        encoding="utf-8",
    )
    assert _pyplexity_enabled(tmp_path) is False

    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'sample'\n\n[tool.pyplexity]\npreset = 'balanced'\n",
        encoding="utf-8",
    )
    assert _pyplexity_enabled(tmp_path) is True


def test_resolve_artifact_paths_accepts_absolute_file_patterns(tmp_path: Path) -> None:
    """Artifact resolution should support explicit absolute file paths."""

    _seed_review_runtime(tmp_path)
    absolute_doc = (tmp_path / "docs" / "review-engine.md").resolve().as_posix()

    resolved = ReviewWorkflowService(tmp_path)._resolve_artifact_paths(
        [absolute_doc],
        forbidden_patterns=[],
    )

    assert resolved == ["docs/review-engine.md"]


def test_emit_report_validates_renderable_contract() -> None:
    """The CLI emitter should reject non-renderable report payloads."""

    with pytest.raises(ValueError):
        review_app_module._emit_report(object(), json_output=False)
