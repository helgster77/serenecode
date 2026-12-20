"""Minimal tests for checker.crosshair_parsing module."""

from __future__ import annotations

from serenecode.support.crosshair_parsing import _parse_counterexample


def test_parse_counterexample_with_valid_message() -> None:
    """Extracts key=value pairs from a CrossHair counterexample message."""
    msg = "error when calling foo(x=1, y=-3)"
    result = _parse_counterexample(msg)
    assert result is not None
    assert result["x"] == "1"
    assert result["y"] == "-3"


def test_parse_counterexample_no_match() -> None:
    """Returns None when the message has no counterexample."""
    assert _parse_counterexample("some random error") is None


def test_explicit_terminal_report_and_noise() -> None:
    from serenecode.support.crosshair_parsing import _parse_cli_output
    from serenecode.checker.symbolic import transform_symbolic_results

    for text in ("Confirmed over all paths.", "Not confirmed."):
        finding, = _parse_cli_output("calc", f"starting\ncalc.py:12: info: {text}", "", "f", require_report=True)
        assert finding.outcome == "verified" and finding.line == 12
    skipped = _parse_cli_output("calc", "calc.py:2: info: Unable to meet precondition.", "", "f", require_report=True)
    assert transform_symbolic_results(skipped, "calc.py", 0).summary.skipped_count == 1
    for stdout, code in [("", 0), ("starting", 0), ("starting", 2), ("calc.py:3: info: Not confirmed.", 1)]:
        item, = _parse_cli_output("calc", stdout, "", "f", returncode=code, require_report=True)
        assert item.outcome == "error"


def test_solver_env_does_not_reimport_package_during_another_workers_refresh(monkeypatch) -> None:
    """The loader can temporarily evict adapters while another worker starts a solver."""
    import os
    import sys
    from serenecode.adapters.crosshair_adapter import _subprocess_env

    monkeypatch.setenv("PYTHONPATH", "old")
    monkeypatch.setitem(sys.modules, "serenecode.adapters", None)
    assert _subprocess_env(("src",))["PYTHONPATH"] == os.pathsep.join(("src", "old"))
    monkeypatch.delenv("PYTHONPATH")
    assert "PYTHONPATH" not in _subprocess_env(())
