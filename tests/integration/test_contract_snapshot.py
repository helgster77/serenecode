"""Contract-aware repairs and counterexample replay for deep verification."""

from pathlib import Path

import pytest

from serenecode.adapters.contract_snapshot import contract_fingerprint
from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.module_loader import load_python_module
from serenecode.mcp.tools import get_state, reset_state, tool_check_function, tool_verify_fixed


CODE = '''"""Parcel rounding."""
import icontract

@icontract.require(lambda g: 1 <= g <= 10000, "positive parcel")
@icontract.ensure(lambda g, result: (result - 1) * 1000 < g <= result * 1000, "rounded up")
def units(g: int) -> int:
    """Count started kilograms."""
    return (g + 998) // 1000
'''
WEAK = CODE.replace("(result - 1) * 1000 < g <= result * 1000", "result >= 0")
CORRECT = CODE.replace("998", "999")


def test_fingerprint_ignores_formatting_but_detects_expectation_changes(tmp_path: Path) -> None:
    """Verifies: REQ-081"""
    def digest(source: str) -> str | None:
        (tmp_path / "weight.py").write_text(source)
        return contract_fingerprint(load_python_module("weight", (str(tmp_path),)).units)

    original = digest(CODE)
    assert original and original == digest(CORRECT.replace("g <= 10000", "g<=10000"))
    assert digest(WEAK) != original
    assert contract_fingerprint(len) is None


def test_caller_replay_preserves_helper_expectation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies: REQ-081"""
    monkeypatch.syspath_prepend(str(tmp_path))
    helper = tmp_path / "shipping_rates.py"
    helper.write_text(CODE)
    (tmp_path / "shop.py").write_text('''import icontract
from shipping_rates import units

@icontract.require(lambda g: 1 <= g <= 10000)
@icontract.ensure(lambda result: result >= 0)
def quote(g: int) -> int:
    return units(g) * 300
''')
    checker = HypothesisPropertyTester(allow_code_execution=True)
    row, = checker.test_module("shop", 50, (str(tmp_path),))
    assert row.regression_test and "contract_fingerprint(target)" in row.regression_test
    assert "shipping_rates.units" in row.message and "called by quote" in row.message
    helper.write_text(WEAK)
    current, = checker.test_module("shop", 50, (str(tmp_path),))
    assert current.passed and current.contract_fingerprint != row.contract_fingerprint


def test_editor_rejects_weakened_contract_then_accepts_repair(tmp_path: Path) -> None:
    """Verifies: REQ-081"""
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\n')
    src = tmp_path / "src/parcel_weight.py"
    src.write_text(CODE)
    (tmp_path / "tests/test_parcel_weight.py").write_text(
        "from parcel_weight import units\n\ndef test_unit():\n    assert units(1000) == 1\n"
    )
    reset_state()
    get_state().project_root = str(tmp_path)
    get_state().allow_code_execution = True
    args = ("src/parcel_weight.py", "units")
    try:
        result = tool_check_function(*args, level=4)
        issue = next(f for f in result["findings"] if f["status"] == "failed")
        assert issue["contract_fingerprint"]
        src.write_text(WEAK)
        changed = tool_verify_fixed(*args, "Postcondition", level=4, rule_id=issue["rule_id"])
        assert not changed["fixed"] and changed["status"] == "contract_changed"
        src.write_text(CORRECT)
        fixed = tool_verify_fixed(*args, "Postcondition", level=4, rule_id=issue["rule_id"])
        assert fixed["fixed"]
    finally:
        reset_state()


def test_explicit_fingerprint_needs_matching_stage_and_target() -> None:
    from serenecode.mcp.tools import _repair_status

    path = "/project/rates.py"
    fp = "a" * 64
    rule = "5.crosshair.counterexample"
    record = dict(file=path, function="units", level=5, status="passed", contract_fingerprint=fp)
    assert _repair_status(path, "units", rule, fp, {}) == "indeterminate"
    assert _repair_status(path, "units", rule, fp, {"evidence": [record]}) == "fixed"
    for edit in (dict(level=4), dict(function="other"), dict(file="/elsewhere/rates.py"),
                 dict(contract_fingerprint=None), dict(status="exempt")):
        assert _repair_status(path, "units", rule, fp, {"evidence": [record | edit]}) == "indeterminate"
    assert _repair_status(path, "units", rule, None, {"evidence": [record]}) == "indeterminate"
    assert _repair_status(path, "units", None, None, {"evidence": [record]}) == "fixed"
