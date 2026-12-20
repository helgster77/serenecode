"""Property tests must invoke the target and retain a runnable failing call."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner
import icontract
import pytest

from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.property_execution import CallTrace, _arguments, _regression
from serenecode.cli import main
from serenecode.mcp.tools import get_state, reset_state, tool_check_function


def test_literal_snapshot_preserves_call_before_mutation() -> None:
    """Verifies: REQ-075"""
    trace = CallTrace()
    data = [7]

    def mutate(value: list[int], /, *, limit: int) -> None:
        value.clear()
        raise ValueError(limit)

    with pytest.raises(ValueError):
        trace.invoke(mutate, {"value": data, "limit": 1})
    assert data == []
    assert trace.completed == 0 and trace.regression is None  # Local functions cannot be imported.
    assert _arguments(([7],), {"limit": 1}) == "[7], limit=1"
    assert _arguments((True, None, 3.5), {"payload": {b"k": {"s"}}}) is not None
    assert _arguments((float("inf"),), {}) is None
    assert _arguments((1 << 5000,), {}) is None
    assert _arguments(("a" * 5000,), {}) is None
    cyclic: list[object] = []
    cyclic.append(cyclic)
    assert _arguments((cyclic,), {}) is None
    assert _arguments((list(range(5000)),), {}) is None


def test_untrusted_repr_never_becomes_code() -> None:
    class Unrenderable:
        def __repr__(self) -> str:
            raise RuntimeError("repr must never run")

    assert _arguments((Unrenderable(),), {}) is None
    assert _arguments((["quote'\n"],), {}) == r"""["quote'\n"]"""
    assert _regression(test_untrusted_repr_never_becomes_code, "", False) is not None


def test_zero_argument_async_call_and_count() -> None:
    """Verifies: REQ-072"""
    @icontract.ensure(lambda result: result == 1)
    async def constant() -> int:
        await asyncio.sleep(0)
        return 1

    runner = HypothesisPropertyTester(allow_code_execution=True)
    finding = runner._test_single_function("constant", constant, "demo", 25)
    assert finding.finding_type == "verified" and finding.examples_completed == 1


def test_precondition_default_and_positional_only(tmp_path: Path) -> None:
    """Verifies: REQ-072"""
    (tmp_path / "support_demo.py").write_text("offset = 1\n")
    (tmp_path / "calc.py").write_text(
        "import icontract\n"
        "@icontract.require(lambda x, floor=0: x >= floor)\n"
        "@icontract.ensure(lambda result: result > 0)\n"
        "def count(x: int, /) -> int:\n"
        "    from support_demo import offset\n"
        "    return x + offset\n"
    )
    tester = HypothesisPropertyTester(allow_code_execution=True)
    finding, = tester.test_module("calc", 15, (str(tmp_path),))
    assert finding.finding_type == "verified"
    assert finding.examples_completed == 15


@pytest.mark.parametrize("is_async", [True, False])
def test_failing_call_replays_then_passes_after_fix(tmp_path: Path, is_async: bool) -> None:
    """Verifies: REQ-072, REQ-073, REQ-075"""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\ntestpaths = ["tests"]\n')
    src = tmp_path / "src/charges.py"
    source = (
        '"""Charges."""\nimport icontract\n\n'
        '@icontract.require(lambda x: x in (0, 1) or x == 2, "valid charge")\n'
        '@icontract.ensure(lambda result: result >= 0, "nonnegative")\n'
        + ("async " if is_async else "") +
        'def charge(x: int, /) -> int:\n    """Calculate charge."""\n    return 1 - x\n'
    )
    src.write_text(source)
    call = "asyncio.run(charge(0))" if is_async else "charge(0)"
    (tmp_path / "tests/test_charges.py").write_text(
        f"import asyncio\nfrom charges import charge\n\ndef test_zero() -> None:\n    assert {call} == 1\n"
    )
    out = tmp_path / "regressions"
    args = ["check", str(src), "--level", "4", "--allow-code-execution", "--format", "json",
            "--write-regressions", str(out)]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 4, result.output
    evidence = next(r for r in json.loads(result.stdout)["results"] if r["status"] == "failed")
    test, = out.glob("test_*.py")
    replay = test.read_text()
    assert evidence["details"][0]["regression_test"] == replay
    assert "target(2)" in replay and ("asyncio.run(" in replay) == is_async
    assert evidence["line"] == 4
    reset_state()
    get_state().allow_code_execution = True
    try:
        response = tool_check_function(str(src), "charge", 4)
        assert any(f["regression_test"] == replay for f in response["findings"]), response
    finally:
        reset_state()
    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-m", "pytest", "-q", str(test)], cwd=tmp_path,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                              capture_output=True, text=True, timeout=30)

    failed = run()
    assert failed.returncode == 1 and "ViolationError" in failed.stdout
    src.write_text(source.replace("1 - x", "abs(1 - x)"))
    passed = run()
    assert passed.returncode == 0, passed.stdout


def test_replay_writer_never_overwrites_existing_files(tmp_path: Path) -> None:
    """Verifies: REQ-075"""
    import click
    from serenecode.checker.properties import transform_property_results
    from serenecode.cli import _save_regressions
    from serenecode.ports.property_tester import PropertyFinding

    finding = PropertyFinding("inc", "demo", False, "crash", "failed", regression_test="original")
    check = transform_property_results([finding], "demo.py", 0)
    _save_regressions(check, tmp_path)
    path, = tmp_path.glob("test_*.py")
    path.write_text("my own edit")
    _save_regressions(check, tmp_path)
    assert path.read_text() == "my own edit"
    with pytest.raises(click.ClickException):
        _save_regressions(check, path / "child")


def test_solver_literal_call_only() -> None:
    """Verifies: REQ-075"""
    from serenecode.adapters.property_execution import _solver_arguments, with_symbolic_replay
    from serenecode.ports.symbolic_checker import SymbolicFinding

    assert _solver_arguments("false when calling f(-2, name='a,b') (which returns 3)", "f") == "-2, name='a,b'"
    for bad in ("x", "f(**x)", "f(call())", "g(0)", "f(1); extra()", "f("):
        assert _solver_arguments("error when calling " + bad, "f") is None
    for target in ("pkg.mod", "invalid!"):
        finding = SymbolicFinding("f", target, "counterexample", "false when calling f(1)")
        result = with_symbolic_replay(finding)
        assert bool(result.regression_test) == (target == "pkg.mod")
    assert with_symbolic_replay(SymbolicFinding("f", "pkg", "verified", "ok")).regression_test is None


def test_real_solver_counterexample_replays(tmp_path: Path) -> None:
    """Verifies: REQ-075"""
    from serenecode.adapters.crosshair_adapter import CrossHairSymbolicChecker
    from serenecode.checker.symbolic import transform_symbolic_results

    path = tmp_path / "small.py"
    code = (
        "import icontract\n"
        "@icontract.require(lambda x: x >= 0)\n"
        "@icontract.ensure(lambda result: result >= 0)\n"
        "def cost(x: int) -> int:\n    return x - 1\n"
    )
    path.write_text(code)
    engine = CrossHairSymbolicChecker(allow_code_execution=True)
    findings = engine.verify_module("small", 2, 1, (str(tmp_path),))
    result = transform_symbolic_results(findings, str(path), 0)
    detail = result.failures[0].details[0]
    assert detail.regression_test and "target(" in detail.regression_test
    test = tmp_path / "test_small.py"
    test.write_text(detail.regression_test)
    cmd = [sys.executable, "-B", "-m", "pytest", "-q", str(test)]
    bad = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert bad.returncode == 1 and "ViolationError" in bad.stdout
    path.write_text(code.replace("x - 1", "x"))
    assert subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=30).returncode == 0
