"""Tests for serenecode.templates.content selectors.

Direct unit tests for `get_template` and `get_template_with_options`,
which select between the default/strict/minimal SERENECODE.md templates.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from serenecode.config import config_for_template, parse_serenecode_md
from serenecode.init import generate_claude_md_section
from serenecode.templates.content import get_template, get_template_with_options


class TestGetTemplate:
    @pytest.mark.parametrize("name", ["default", "strict", "minimal"])
    def test_returns_non_empty_string(self, name: str) -> None:
        result = get_template(name)
        assert isinstance(result, str)
        assert len(result) > 0

    def test_default_template_contains_default_marker(self) -> None:
        result = get_template("default")
        assert "Project Conventions" in result or "## Contract Standards" in result

    def test_strict_template_is_strict(self) -> None:
        result = get_template("strict")
        assert "Strict" in result

    def test_minimal_template_is_minimal(self) -> None:
        result = get_template("minimal")
        assert "Minimal" in result

    def test_each_template_distinct(self) -> None:
        a = get_template("default")
        b = get_template("strict")
        c = get_template("minimal")
        assert a != b
        assert a != c
        assert b != c


class TestGetTemplateWithOptions:
    @pytest.mark.parametrize("name", ["default", "strict", "minimal"])
    def test_without_spec_traceability(self, name: str) -> None:
        result = get_template_with_options(name, include_spec_traceability=False)
        assert isinstance(result, str)
        assert len(result) > 0
        assert "## Spec Traceability" not in result or "REQ-" not in result

    @pytest.mark.parametrize("name", ["default", "strict", "minimal"])
    def test_with_spec_traceability(self, name: str) -> None:
        result = get_template_with_options(name, include_spec_traceability=True)
        assert isinstance(result, str)
        assert "Spec Traceability" in result
        assert "REQ-" in result

    def test_with_options_preserves_template_body(self) -> None:
        plain = get_template("default")
        with_opts = get_template_with_options("default", include_spec_traceability=True)
        # The plain body must still be present somewhere in the composed result
        # (the spec section is appended to the end)
        assert plain.split("\n", 1)[0] in with_opts

    def test_default_options_omits_spec(self) -> None:
        # Default value of include_spec_traceability is False
        result = get_template_with_options("default")
        plain = get_template("default")
        assert result == plain

    def test_all_templates_include_module_health_section(self) -> None:
        """Verifies: REQ-036"""
        for name in ("default", "strict", "minimal"):
            result = get_template(name)
            assert "## Module Health" in result

    @pytest.mark.parametrize("name", ["default", "strict", "minimal"])
    def test_guidance_preserves_the_preset_and_static_traceability_command(self, name: str) -> None:
        content = get_template_with_options(name, include_spec_traceability=True)
        assert parse_serenecode_md(content) == config_for_template(name)
        assert "Review the full report" in content
        assert "serenecode check src/ --structural --spec SPEC.md" in content
        assert "serenecode check src/ --spec SPEC.md" not in content


def test_bundled_project_guides_match_the_strict_preset() -> None:
    root = Path(__file__).resolve().parents[2] / "examples" / "dosage-serenecode"
    assert (root / "SERENECODE.md").read_text(encoding="utf-8") == get_template_with_options(
        "strict", include_spec_traceability=True,
    )
    assert (root / "CLAUDE.md").read_text(encoding="utf-8") == generate_claude_md_section(
        "strict", spec_mode="existing",
    )
