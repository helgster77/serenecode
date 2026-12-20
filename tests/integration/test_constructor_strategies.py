"""Check inference on constrained user-defined values without a custom strategy."""

from pathlib import Path

import pytest

from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.module_loader import load_python_module
from serenecode.support.hypothesis_refinement import _fullmatch_pattern

BATCH = '''import icontract
from dataclasses import dataclass

LIMIT = 8200
constructed = 0
called = 0

@icontract.invariant(lambda self: 8000 < self.code <= LIMIT)
@icontract.invariant(lambda self: self.rate > 1200000)
@icontract.invariant(lambda self: 1200001 > self.rate)
@icontract.invariant(lambda self: isinstance(self.zone, str) and self.zone != "")
@icontract.invariant(lambda self: len(self.name) > 0)
@dataclass(frozen=True)
class Batch:
    code: int
    rate: float
    zone: str
    name: str

    def __post_init__(self):
        global constructed
        constructed += 1

@icontract.ensure(lambda result, batch: result == batch.code)
def inspect_batch(batch: Batch) -> int:
    global called
    called += 1
    return batch.code
'''

TICKETS = r'''import re
import icontract

@icontract.require(lambda ticket: re.fullmatch(r"[A-Z]{2}-[0-9]{6}", ticket) is not None)
@icontract.ensure(lambda ticket, result: result == int(ticket[3:]))
def read(ticket: str) -> int:
    return int(ticket[3:])
'''


def module(root: Path, text: str):
    (root / "warehouse.py").write_text(text)
    return load_python_module("warehouse", (str(root),))


def check(root: Path, source: str):
    (root / "warehouse.py").write_text(source)
    row, = HypothesisPropertyTester(allow_code_execution=True).test_module("warehouse", 35, (str(root),))
    return row


def test_constructor_bounds_work_together_and_construction_runs_once(tmp_path: Path) -> None:
    """Verifies: REQ-085"""
    target = module(tmp_path, BATCH)
    row = HypothesisPropertyTester(allow_code_execution=True)._test_single_function(
        "inspect_batch", target.inspect_batch, "warehouse", 35,
    )
    assert row.finding_type == "verified", row.message
    assert target.constructed == target.called == row.examples_completed == 35
    broken = check(tmp_path, BATCH.replace("return batch.code", "return batch.code - 1"))
    assert broken.finding_type == "postcondition_violated"


def test_invalid_constructor_input_is_distinct_from_a_target_crash(tmp_path: Path) -> None:
    row = check(tmp_path, BATCH.replace("constructed += 1", "raise RuntimeError('broken constructor')"))
    assert row.finding_type == "generation_error" and row.examples_completed == 0
    assert "broken constructor" in row.message


def test_construction_still_enforces_relations_between_fields(tmp_path: Path) -> None:
    """Verifies: REQ-085"""
    row = check(tmp_path, '''from dataclasses import dataclass
import icontract

@icontract.invariant(lambda self: 7000 < self.low <= 7100 and 7000 < self.high <= 7100)
@icontract.invariant(lambda self: self.low <= self.high)
@dataclass(frozen=True)
class Interval:
    low: int
    high: int

@icontract.ensure(lambda result: result >= 0)
def width(window: Interval) -> int:
    return window.high - window.low
''')
    assert row.finding_type == "verified" and row.examples_completed == 35


def test_regex_inputs_reach_target_and_find_dropped_digit(tmp_path: Path) -> None:
    """Verifies: REQ-086"""
    good = check(tmp_path, TICKETS)
    assert good.finding_type == "verified" and good.examples_completed == 35
    bad = check(tmp_path, TICKETS.replace("return int(ticket[3:])", "return int(ticket[4:])"))
    assert bad.finding_type == "postcondition_violated"
    assert bad.regression_test and "ticket=" in bad.regression_test
    alias = TICKETS.replace("import re", "from re import fullmatch as matches").replace(
        "re.fullmatch", "matches").replace(" is not None", "")
    assert check(tmp_path, alias).examples_completed == 35


@pytest.mark.parametrize("condition", [
    'not re.fullmatch("a", ticket)', 're.fullmatch("a", ticket) is None',
    're.fullmatch("a", ticket) or ticket == "b"', 're.search("a", ticket)',
    're.fullmatch("x{999999}", ticket)', 're.fullmatch(".*", ticket)',
    're.fullmatch(PATTERN, ticket)', 're.fullmatch("ab", ticket, flags=re.I)',
    'fake("a", ticket)', 're.fullmatch("a", other)',
])
def test_do_not_infer_from_unrelated_negated_or_unbounded_regex(tmp_path: Path, condition: str) -> None:
    """Verifies: REQ-086"""
    target = module(tmp_path, TICKETS)
    fn = target.read.__preconditions__[0][0].condition
    assert _fullmatch_pattern(fn, condition, "ticket") is None


def test_custom_strategy_has_priority_over_derived_inputs(tmp_path: Path) -> None:
    """Verifies: REQ-085, REQ-086"""
    source = TICKETS.replace('return int(ticket[3:])', 'assert ticket == "AB-234567"\n    return int(ticket[3:])')
    row = check(tmp_path, source + '''
from hypothesis import strategies as st
__serenecode_strategies__ = {"read": {"ticket": st.just("AB-234567")}}
''')
    assert row.finding_type == "verified" and row.examples_completed == 1
    batch = BATCH.replace("called += 1", "assert batch.code == 8100\n    called += 1")
    row = check(tmp_path, batch + '''
from hypothesis import strategies as st
__serenecode_strategies__ = {"Batch.__init__": {"code": st.just(8100)}}
''')
    assert row.finding_type == "verified" and row.examples_completed == 35
