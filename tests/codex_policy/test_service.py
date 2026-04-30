"""Tests for project-owned Codex policy inspection."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydex.codex_policy import CodexPolicyService


def _minimal_repo(path: Path) -> None:
    """Create the minimum files needed for project-root discovery."""

    (path / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    (path / "config").mkdir()


def test_inspect_reports_default_policy_when_codex_config_is_absent(tmp_path: Path) -> None:
    """An absent global Codex config should not block project policy."""

    _minimal_repo(tmp_path)
    report = CodexPolicyService(
        tmp_path,
        codex_config_path=tmp_path / "missing-config.toml",
    ).inspect()

    assert report.status == "ready"
    assert report.codex_config_exists is False
    assert report.forbid_fast_mode is True
    assert report.profiles["planning"].model == "gpt-5.5"
    assert report.profiles["planning"].model_reasoning_effort == "xhigh"
    assert report.profiles["qa"].model_reasoning_effort == "xhigh"
    assert report.profiles["develop"].model_reasoning_effort == "medium"
    assert report.workflow_profiles["plan"] == "planning"
    assert report.workflow_profiles["review"] == "qa"
    assert report.workflow_profiles["develop"] == "develop"


def test_inspect_blocks_root_and_profile_fast_mode(tmp_path: Path) -> None:
    """Fast mode should be blocked at root, features, and profile levels."""

    _minimal_repo(tmp_path)
    codex_config = tmp_path / "codex.toml"
    codex_config.write_text(
        "\n".join(
            [
                'service_tier = "fast"',
                "",
                "[features]",
                "fast_mode = true",
                "",
                "[profiles.planning]",
                'service_tier = "fast"',
                "",
                "[profiles.qa.features]",
                "fast_mode = true",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    report = CodexPolicyService(tmp_path, codex_config_path=codex_config).inspect()

    assert report.status == "blocked"
    assert report.blocked_reasons == [
        "Codex Fast mode is disallowed: root service_tier selects fast.",
        "Codex Fast mode is disallowed: features.fast_mode is true.",
        "Codex Fast mode is disallowed: profiles.planning.service_tier selects fast.",
        "Codex Fast mode is disallowed: profiles.qa.features.fast_mode is true.",
    ]


def test_inspect_allows_absent_false_and_non_fast_values(tmp_path: Path) -> None:
    """Only explicit Fast-mode settings should block."""

    _minimal_repo(tmp_path)
    codex_config = tmp_path / "codex.toml"
    codex_config.write_text(
        "\n".join(
            [
                'service_tier = "standard"',
                "",
                "[features]",
                "fast_mode = false",
                "",
                "[profiles.planning]",
                'service_tier = "standard"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    report = CodexPolicyService(tmp_path, codex_config_path=codex_config).inspect()

    assert report.status == "ready"
    assert report.blocked_reasons == []


def test_inspect_blocks_invalid_toml(tmp_path: Path) -> None:
    """Malformed Codex config should block because policy cannot be inspected."""

    _minimal_repo(tmp_path)
    codex_config = tmp_path / "codex.toml"
    codex_config.write_text("service_tier = [\n", encoding="utf-8")

    report = CodexPolicyService(tmp_path, codex_config_path=codex_config).inspect()

    assert report.status == "blocked"
    assert "not valid TOML" in report.blocked_reasons[0]


def test_render_outputs_safe_profile_snippet(tmp_path: Path) -> None:
    """Rendered guidance should include model reasoning and disable Fast mode."""

    _minimal_repo(tmp_path)
    report = CodexPolicyService(
        tmp_path,
        codex_config_path=tmp_path / "missing-config.toml",
    ).render("planning")

    assert report.profile_name == "planning"
    assert 'model = "gpt-5.5"' in report.config_snippet
    assert 'model_reasoning_effort = "xhigh"' in report.config_snippet
    assert 'plan_mode_reasoning_effort = "xhigh"' in report.config_snippet
    assert "[features]\nfast_mode = false\n" in report.config_snippet
    assert "service_tier" not in report.config_snippet


def test_render_escapes_repo_config_values_as_toml_strings(tmp_path: Path) -> None:
    """Rendered guidance should not allow repo config strings to inject TOML keys."""

    _minimal_repo(tmp_path)
    injected_model = 'gpt-5.5"\n[features]\nfast_mode = true'
    yaml_newline = chr(92) + "n"
    (tmp_path / "config" / "pydex.yaml").write_text(
        "\n".join(
            [
                "codex_policy:",
                "  profiles:",
                "    planning:",
                (
                    '      model: "gpt-5.5\\"'
                    + yaml_newline
                    + "[features]"
                    + yaml_newline
                    + 'fast_mode = true"'
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    report = CodexPolicyService(
        tmp_path,
        codex_config_path=tmp_path / "missing-config.toml",
    ).render("planning")

    parsed = tomllib.loads(report.config_snippet)
    assert parsed["model"] == injected_model
    assert parsed["features"]["fast_mode"] is False


def test_workflow_profiles_resolve_to_configured_model_settings(tmp_path: Path) -> None:
    """Runtime callers should be able to resolve a workflow-specific profile."""

    _minimal_repo(tmp_path)
    service = CodexPolicyService(
        tmp_path,
        codex_config_path=tmp_path / "missing-config.toml",
    )

    assert service.profile_name_for_workflow("review") == "qa"
    assert service.profile_for_workflow("review").model_reasoning_effort == "xhigh"
    assert service.profile_name_for_workflow("initialize") == "develop"
    assert service.profile_for_workflow("initialize").model_reasoning_effort == "medium"
