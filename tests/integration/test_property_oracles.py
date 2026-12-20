"""First-run checks when result-only contracts leave behavior underspecified."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.property_execution import CallTrace
from serenecode.checker.properties import transform_property_results
from serenecode.mcp.schemas import to_check_response
from serenecode.mcp.tools import get_state, reset_state, tool_check_function, tool_verify_fixed
from serenecode.models import CheckStatus
from serenecode.reporter import format_human

PARCEL = '''"""Charges for started kilograms."""
import icontract

@icontract.require(lambda grams: 1 <= grams <= 30000, "accepted weight")
@icontract.ensure(lambda result: result >= 0, "nonnegative charge")
def units(grams: int) -> int:
    """Return the number of started kilograms."""
    return (grams + 998) // 1000
'''
ORACLE = '''

def _expected(grams: int) -> int:
    """Count complete kilograms and charge separately for any remainder."""
    whole, remainder = divmod(grams, 1000)
    return whole + int(remainder != 0)

__serenecode_oracles__ = {"units": _expected}
'''


def check(path: Path, source: str):
    (path / "parcel.py").write_text(source)
    result, = HypothesisPropertyTester(allow_code_execution=True).test_module("parcel", 30, (str(path),))
    return result


def test_first_run_warns_without_claiming_an_incorrect_answer(tmp_path: Path) -> None:
    """Verifies: REQ-083"""
    row = check(tmp_path, PARCEL)
    assert row.weak_postcondition and row.passed
    result = transform_property_results([row], "parcel.py", 0.0)
    assert result.passed and result.summary.passed_count == result.summary.advisory_count == 1
    assert "constant return" in format_human(result)
    issue, = to_check_response(result).findings
    assert issue.status == "exempt" and issue.rule_id == "4.hypothesis.weak_postcondition"
    assert "__serenecode_oracles__" in issue.suggestion
    assert not check(tmp_path, PARCEL.replace("(grams + 998) // 1000", "1")).weak_postcondition
    assert not check(tmp_path, PARCEL.replace("result: result >= 0", "grams, result: result <= grams")).weak_postcondition


@pytest.mark.parametrize("keyword", ["def", "async def"])
def test_reference_catches_first_run_and_replay_pins_expected_result(tmp_path: Path, keyword: str) -> None:
    """Verifies: REQ-084"""
    source = PARCEL.replace("def units", keyword + " units")
    broken = check(tmp_path, source + ORACLE)
    assert broken.finding_type == "reference_mismatch" and not broken.passed
    assert broken.counterexample == {"arguments": "grams=1", "expected": "1", "actual": "0"}
    assert broken.contract_fingerprint and "expected = 1" in broken.regression_test
    assert "reference" in transform_property_results([broken], "parcel.py", 0.0).results[0].details[0].suggestion
    (tmp_path / "test_replay.py").write_text(broken.regression_test)

    def replay() -> int:
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "test_replay.py"], cwd=tmp_path,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True, timeout=30,
        ).returncode

    assert replay() == 1
    changed = check(tmp_path, source + ORACLE.replace("whole + int(remainder != 0)", "(grams + 998) // 1000"))
    assert changed.passed and changed.contract_fingerprint != broken.contract_fingerprint
    assert replay() == 1
    fixed = check(tmp_path, source.replace("998", "999") + ORACLE)
    assert fixed.passed and not fixed.weak_postcondition and fixed.examples_completed == 30
    assert fixed.contract_fingerprint == broken.contract_fingerprint and replay() == 0


@pytest.mark.parametrize(("registration", "outcome"), [
    ('{"untis": _expected}', "generation_error"),
    ('{"units": units}', "generation_error"),
    ('{"units": None}', "generation_error"),
    ('{"units": lambda grams: 1}', "generation_error"),
    ('[]', "generation_error"),
])
def test_invalid_references_cannot_pass(tmp_path: Path, registration: str, outcome: str) -> None:
    row = check(tmp_path, PARCEL + ORACLE.replace('{"units": _expected}', registration))
    assert row.finding_type == outcome and row.examples_completed == 0
    assert transform_property_results([row], "parcel.py", 0.0).results[0].status is CheckStatus.SKIPPED


def test_broken_reference_does_not_implicate_application(tmp_path: Path) -> None:
    for invalid in ("grams // 0", "object()"):
        row = check(tmp_path, PARCEL + ORACLE.replace("whole + int(remainder != 0)", invalid))
        assert row.finding_type == "reference_error" and row.examples_completed == 0
        assert row.regression_test is None and row.counterexample is None
    wrong_type = check(tmp_path, PARCEL + ORACLE.replace("whole + int(remainder != 0)", "False"))
    assert wrong_type.finding_type == "reference_mismatch"


def test_reference_cannot_mutate_target_input() -> None:
    def expected(items: list[int], /) -> int:
        return items.pop()

    def actual(items: list[int], /) -> int:
        return items[-1]

    values = [2, 3]
    trace = CallTrace(reference=expected)
    trace.invoke(actual, {"items": values})
    assert values == [2, 3] and trace.completed == 1


def test_removing_reference_does_not_confirm_a_repair(tmp_path: Path) -> None:
    """Verifies: REQ-084"""
    src = tmp_path / "src/parcel.py"
    src.parent.mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath=["src"]\n')
    (tmp_path / "tests/test_parcel.py").write_text(
        "from parcel import units, _expected\ndef test_whole():\n    assert units(1000) == _expected(1000) == 1\n"
    )
    src.write_text(PARCEL + ORACLE)
    reset_state()
    get_state().allow_code_execution = True
    get_state().project_root = str(tmp_path)
    args = ("src/parcel.py", "units")
    try:
        original = tool_check_function(*args, level=4)
        issue = next(f for f in original["findings"] if f["status"] == "failed")
        assert issue["rule_id"] == "4.hypothesis.reference_mismatch", json.dumps(original)
        src.write_text(PARCEL + ORACLE.split("__serenecode_oracles__")[0])
        removed = tool_verify_fixed(*args, "Reference", level=4, rule_id=issue["rule_id"])
        assert removed["status"] == "contract_changed" and not removed["fixed"]
        src.write_text(PARCEL.replace("998", "999") + ORACLE)
        assert tool_verify_fixed(*args, "Reference", level=4, rule_id=issue["rule_id"])["fixed"]
    finally:
        reset_state()


def test_reference_on_a_constrained_method_has_no_misleading_literal_replay(tmp_path: Path) -> None:
    """Verifies: REQ-084, REQ-085"""
    row = check(tmp_path, '''from dataclasses import dataclass
import icontract

@icontract.invariant(lambda self: 12000 < self.price <= 12500)
@dataclass(frozen=True)
class Product:
    price: int

    @icontract.require(lambda quantity: 1 <= quantity <= 3)
    @icontract.ensure(lambda result: result >= 0)
    def total(self, quantity: int) -> int:
        return self.price * quantity + 1

def _expected(self: Product, quantity: int) -> int:
    return sum([self.price] * quantity)

__serenecode_oracles__ = {"Product.total": _expected}
''')
    assert row.finding_type == "reference_mismatch" and row.regression_test is None
    assert "No replayable literal" in row.message and "Product.total()" not in row.message


def test_reference_must_not_be_an_alias_of_the_target_or_return_a_coroutine(tmp_path: Path) -> None:
    alias = PARCEL + ORACLE.replace('{"units":', '{"alias":') + '\nalias = units\n'
    assert check(tmp_path, alias).finding_type == "generation_error"
    asynchronous = ORACLE.replace('def _expected', 'async def _expected')
    assert check(tmp_path, PARCEL + asynchronous).finding_type == "generation_error"
    wrapper = asynchronous.replace('__serenecode_oracles__ = {"units": _expected}', '''
def _wrapped(grams):
    return _expected(grams)

__serenecode_oracles__ = {"units": _wrapped}
''')
    assert check(tmp_path, PARCEL + wrapper).finding_type == "reference_error"
