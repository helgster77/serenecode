"""Deep checks must account for individual contracted methods and custom generators."""

from pathlib import Path
from types import ModuleType

from serenecode.adapters.crosshair_adapter import CrossHairSymbolicChecker
from serenecode.adapters.hypothesis_adapter import HypothesisPropertyTester
from serenecode.adapters.method_targets import contracted_methods
from serenecode.checker.properties import transform_property_results
from serenecode.checker.symbolic import transform_symbolic_results
from serenecode.mcp.schemas import to_check_response
from serenecode.models import CheckStatus
from serenecode.reporter import format_html, format_human


def check(root: Path, source: str):
    target = root / "reservations.py"
    target.write_text(source)
    return HypothesisPropertyTester(allow_code_execution=True).test_module(
        "reservations", 30, (str(root),)
    )


SEATS = '''from dataclasses import dataclass
import icontract

@icontract.invariant(lambda self: self.left >= 0)
@dataclass(frozen=True)
class Block:
    left: int

    @icontract.require(lambda self, n: 1 <= n <= self.left)
    @icontract.ensure(lambda self, n, result: n + result == self.left)
    def book(self, n: int) -> int:
        return (self.left - n) or 1

class Also:
    @staticmethod
    @icontract.ensure(lambda result: result == 1)
    def book() -> int:
        return 1
'''


def test_receiver_and_static_method_have_separate_evidence(tmp_path: Path) -> None:
    """Verifies: REQ-078"""
    rows = {r.function_name: r for r in check(tmp_path, SEATS)}
    assert rows["Block.book"].finding_type == "postcondition_violated"
    assert rows["Also.book"].examples_completed == 1
    good = check(tmp_path, SEATS.replace("(self.left - n) or 1", "self.left - n"))
    assert all(r.passed and r.examples_completed for r in good)
    report = transform_property_results(good, "reservations.py", 0)
    assert "Block.book" in format_human(report)
    assert len(to_check_response(report).evidence) == 2
    symbolic = CrossHairSymbolicChecker(allow_code_execution=True).verify_module(
        "reservations", search_paths=(str(tmp_path),)
    )
    result = transform_symbolic_results(symbolic, "reservations.py", 0)
    assert {r.function for r in result.results} == {"Block.book", "Also.book"}
    assert all(r.status is CheckStatus.EXEMPT for r in result.results)
    assert "module-level functions" in format_human(result)
    assert "module-level functions" in format_html(result)
    assert "module-level functions" in to_check_response(result).evidence[0]["message"]


def test_async_method_is_awaited_in_worker(tmp_path: Path) -> None:
    report = check(tmp_path, SEATS.replace("def book(self", "async def book(self"))
    assert any(r.function_name == "Block.book" and not r.passed for r in report)


def test_unsupported_receivers_are_visible_without_descriptor_access(tmp_path: Path) -> None:
    rows = check(tmp_path, '''import icontract

class Live:
    @icontract.ensure(lambda result: result > 0)
    def reserve(self) -> int:
        raise AssertionError("do not instantiate a live class")

    @property
    @icontract.ensure(lambda result: result > 0)
    def poll(self) -> int:
        raise AssertionError("do not access the descriptor")

    @classmethod
    @icontract.ensure(lambda result: result > 0)
    def ready(cls) -> int:
        return 0
''')
    assert len(rows) == 3
    assert all(r.finding_type == "excluded" and r.examples_completed == 0 for r in rows)
    assert not contracted_methods(ModuleType("empty"))


def test_ticket_strategy_and_invalid_overrides(tmp_path: Path) -> None:
    """Verifies: REQ-079"""
    code = '''import re
import icontract
from hypothesis import strategies as st

__serenecode_strategies__ = {"read": {"ticket": st.from_regex(r"[A-Z]{2}-[0-9]{6}", fullmatch=True)}}

@icontract.require(lambda ticket: re.fullmatch(r"[A-Z]{2}-[0-9]{6}", ticket) is not None)
@icontract.ensure(lambda ticket, result: result == int(ticket[3:]))
def read(ticket: str) -> int:
    return int(ticket[3:])
'''
    result, = check(tmp_path, code)
    assert result.finding_type == "verified" and result.examples_completed > 0
    broken, = check(tmp_path, code.replace("return int(ticket[3:])", "return int(ticket[4:])"))
    assert broken.finding_type == "postcondition_violated"
    malformed, = check(tmp_path, code.replace('"ticket":', '"unknown":'))
    assert malformed.finding_type == "generation_error"
    assert transform_property_results([malformed], "test.py", 0).results[0].status is CheckStatus.SKIPPED


def test_throwing_strategy_does_not_implicate_target(tmp_path: Path) -> None:
    result, = check(tmp_path, '''import icontract
from hypothesis import strategies as st
__serenecode_strategies__ = {"charge": {"x": st.just(0).map(lambda x: 1 // x)}}
@icontract.ensure(lambda result: result >= 0)
def charge(x: int) -> int:
    return x
''')
    assert result.finding_type == "generation_error" and "ZeroDivisionError" in result.message
    assert result.examples_completed == 0 and result.regression_test is None


def test_name_collision_uses_actual_constructor(tmp_path: Path) -> None:
    folder = tmp_path / "queue_app/core"
    folder.mkdir(parents=True)
    (folder.parent / "__init__.py").touch()
    (folder / "__init__.py").touch()
    (folder / "models.py").write_text('''from dataclasses import dataclass
import icontract

@dataclass(frozen=True)
class Patient:
    ticket: int

@icontract.ensure(lambda result, visitor: result == visitor.ticket)
def number(visitor: Patient) -> int:
    return visitor.ticket
''')
    row, = HypothesisPropertyTester(allow_code_execution=True).test_module(
        "queue_app.core.models", 8, (str(tmp_path),)
    )
    assert row.finding_type == "verified" and row.examples_completed == 8


def test_disjoint_windows_exercise_the_second_shift(tmp_path: Path) -> None:
    row, = check(tmp_path, '''import icontract

@icontract.require(lambda minute: 360 <= minute <= 539 or 1100 <= minute <= 1219)
@icontract.ensure(lambda result, minute: result == minute // 60)
def hour(minute: int) -> int:
    return min(minute, 999) // 60
''')
    assert not row.passed and row.regression_test
    assert row.counterexample and int(row.counterexample["minute"]) >= 1100


def test_summary_method_gets_consistent_aggregate_counts() -> None:
    from serenecode.models import CheckSummary

    row = HypothesisPropertyTester(allow_code_execution=True)._test_single_function(
        "CheckSummary.to_dict", CheckSummary.to_dict, "serenecode.models", 8,
    )
    assert row.examples_completed == 8 and row.finding_type == "verified"


def test_receiver_boundaries_respect_explicit_parameter_strategy(tmp_path: Path) -> None:
    """Verifies: REQ-079"""
    row, = check(tmp_path, '''from dataclasses import dataclass
import icontract
from hypothesis import strategies as st

__serenecode_strategies__ = {"Block.book": {"n": st.just(7)}}

@dataclass(frozen=True)
class Block:
    seats: int

    @icontract.ensure(lambda result: result == 7)
    def book(self, n: int) -> int:
        return n
''')
    assert row.finding_type == "verified" and row.examples_completed == 30
