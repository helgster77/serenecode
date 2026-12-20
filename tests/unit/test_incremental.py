"""Check incremental reuse against fresh evidence, including edits with the same mtime."""

from __future__ import annotations

import os
from pathlib import Path

from serenecode.checker.spec_traceability import extract_implementations, _cached_references
from serenecode.checker.traceability_placement import _module_docstring
from serenecode.config import default_config, strict_config
from serenecode.core.incremental import _MAX_CHARS, _cached_docstrings, _cached_structure, _docstrings, _structural
from serenecode.core.module_health import _cached_metrics, _metrics
from serenecode.mcp.tools import reset_state, tool_check_function

SOURCE = '''"""Module docs."""
import icontract
@icontract.require(lambda n: n >= 0, "nonnegative")
@icontract.ensure(lambda n, result: result == n + 1, "incremented")
def inc(n: int) -> int:
    """Implements: REQ-001"""
    return n + 1
'''


def test_shared_facts_cannot_be_poisoned() -> None:
    """Verifies: REQ-074"""
    _cached_references.cache_clear()
    _cached_docstrings.cache_clear()
    _cached_metrics.cache_clear()
    refs = extract_implementations(SOURCE)
    refs.clear()
    assert extract_implementations(SOURCE) == [("inc", "REQ-001", 5)]
    assert _module_docstring(SOURCE) == "Module docs."
    assert _cached_docstrings.cache_info().misses == 1
    assert _cached_docstrings.cache_info().hits == 1
    assert _cached_references.cache_info().hits == 1
    assert _metrics(SOURCE)[0][0].name == "inc"
    assert _metrics(SOURCE)[0][0].parameters == 1
    assert _cached_metrics.cache_info().misses == 1
    assert _metrics("def (") == ((), ())
    limit = SOURCE.ljust(_MAX_CHARS)
    assert _docstrings(limit) == _docstrings(SOURCE)
    huge = limit + " "
    before = _cached_docstrings.cache_info()
    assert _docstrings(huge)[0] == "Module docs."
    assert _cached_docstrings.cache_info() == before
    assert _metrics(huge) == _metrics(SOURCE)


def test_builtin_structural_cache_keys_policy_and_paths() -> None:
    """Verifies: REQ-074"""
    _cached_structure.cache_clear()
    for config in (default_config(), default_config(), strict_config()):
        _structural(SOURCE, config, "inc.py", "inc.py")
    assert _cached_structure.cache_info().hits == 1
    _structural(SOURCE, default_config(), "tests/inc.py", "inc.py")
    _structural(SOURCE, default_config(), "inc.py", "other.py")
    _structural("def (", default_config(), "inc.py", "inc.py")
    assert _cached_structure.cache_info().misses == 5


def test_focused_check_observes_same_size_edit_and_deleted_test(tmp_path: Path) -> None:
    """Verifies: REQ-074"""
    reset_state()
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "SPEC.md").write_text("**Source:** none — fixture.\n\n### REQ-001: Increment\n\nIncrement the input.\n")
    (tmp_path / "tests").mkdir()
    src = tmp_path / "inc.py"
    src.write_text(SOURCE)
    test = tmp_path / "tests/test_inc.py"
    test.write_text('def test_inc():\n    """Verifies: REQ-001"""\n    assert True\n')
    original = tool_check_function(str(src), "inc")
    assert original["passed"], [f["message"] for f in original["findings"]]
    stamp = src.stat().st_mtime_ns
    src.write_text(SOURCE.replace("001", "999"))
    os.utime(src, ns=(stamp, stamp))
    changed = tool_check_function(str(src), "inc")
    assert not changed["passed"] and "REQ-999" in str(changed)
    src.write_text(SOURCE)
    assert tool_check_function(str(src), "inc")["passed"]
    test.unlink()
    assert not tool_check_function(str(src), "inc")["passed"]
