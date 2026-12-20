"""Integration tests for the Vulture-backed dead-code adapter."""

from __future__ import annotations

import textwrap
from pathlib import Path

from serenecode.adapters.vulture_adapter import VultureDeadCodeAnalyzer


class TestVultureDeadCodeAnalyzer:
    """Tests for VultureDeadCodeAnalyzer."""

    def test_reports_unused_function(self, tmp_path: Path) -> None:
        path = tmp_path / "module.py"
        path.write_text(textwrap.dedent("""\
            def stale() -> int:
                return 1
        """), encoding="utf-8")

        analyzer = VultureDeadCodeAnalyzer()
        findings = analyzer.analyze_paths((str(path),))

        assert len(findings) >= 1
        assert findings[0].symbol_name == "stale"
        assert findings[0].symbol_type == "function"

    def test_allow_unused_comment_suppresses_finding(self, tmp_path: Path) -> None:
        path = tmp_path / "module.py"
        path.write_text(textwrap.dedent("""\
            # allow-unused: CLI entrypoint
            def stale() -> int:
                return 1
        """), encoding="utf-8")

        analyzer = VultureDeadCodeAnalyzer()
        findings = analyzer.analyze_paths((str(path),))

        assert findings == []


def test_cached_candidates_match_vulture_across_imports_and_edits(tmp_path: Path) -> None:
    """Verifies: REQ-074"""
    import os
    from vulture import Vulture

    defined = tmp_path / "api.py"
    caller = tmp_path / "client.py"
    defined.write_text("def emit(): pass\ndef rent(): pass\ndef stop():\n    return 1\n    return 2\n")
    analyzer = VultureDeadCodeAnalyzer()

    def scan() -> set[str]:
        fresh = Vulture()
        fresh.scavenge([tmp_path])
        expected = {(str(item.filename), item.first_lineno, item.name, item.typ)
                    for item in fresh.get_unused_code()}
        findings = analyzer.analyze_paths((str(tmp_path),))
        assert {(f.file_path, f.line, f.symbol_name, f.symbol_type) for f in findings} == expected
        return {f.symbol_name for f in findings}

    caller.write_text("import logging\napi.rent()\n")
    stamp = caller.stat().st_mtime_ns
    assert scan() == {"stop", "return"}
    caller.write_text("import logging\napi.stop()\n")
    os.utime(caller, ns=(stamp, stamp))
    assert scan() == {"rent", "return"}
    caller.unlink()
    assert scan() == {"stop", "return", "rent", "emit"}
    assert [f.symbol_type for f in analyzer.analyze_paths((str(tmp_path),), 100)] == ["unreachable_code"]
