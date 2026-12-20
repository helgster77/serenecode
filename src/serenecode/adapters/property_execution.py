"""Execute generated calls and preserve a literal snapshot of the final failing input."""

from __future__ import annotations

import ast
import asyncio
import copy
import inspect
import keyword
import math
import sys
from dataclasses import dataclass, replace
from typing import Awaitable, Callable

import icontract

from serenecode.adapters.contract_snapshot import contract_fingerprint
from serenecode.ports.symbolic_checker import SymbolicFinding

_UNSET = object()


class ReferenceMismatch(AssertionError):
    """The target and an independent reference returned different values."""


class ReferenceErrorDuringCheck(Exception):
    """A reference calculation could not supply an expected value."""


@icontract.require(lambda budget, depth: len(budget) == 1 and depth >= 0, "a traversal needs one shared budget")
@icontract.ensure(lambda budget, result: not result or budget[0] >= 0, "accepted values fit the replay budget")
def _literal(value: object, seen: set[int], budget: list[int], depth: int = 0) -> bool:
    """Bound work and reject custom repr, cycles, sharing and non-literal objects."""
    budget[0] -= 1
    if depth > 12 or budget[0] < 0:
        return False
    if value is None or type(value) is bool:
        return True
    if type(value) is int:
        return value.bit_length() <= 2048
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is str or type(value) is bytes:
        budget[0] -= len(value)
        return budget[0] >= 0
    if not (type(value) is tuple or type(value) is list or type(value) is dict or type(value) is set) or id(value) in seen:
        return False
    seen.add(id(value))
    if isinstance(value, dict):
        return all(_literal(k, seen, budget, depth + 1) and _literal(v, seen, budget, depth + 1)
                   for k, v in value.items())
    return all(_literal(item, seen, budget, depth + 1) for item in value)


@icontract.require(lambda args, kwargs: isinstance(args, tuple) and isinstance(kwargs, dict), "call inputs are positional and named")
@icontract.ensure(lambda result: result is None or "\n" not in result, "literal arguments occupy one source line")
def _arguments(args: tuple[object, ...], kwargs: dict[str, object]) -> str | None:
    """Render only exact built-in values, before project code can mutate them."""
    if not _literal((args, kwargs), set(), [4096]) or not all(
        type(key) is str and key.isidentifier() and not keyword.iskeyword(key) for key in kwargs
    ):
        return None
    parts = [ascii(arg) for arg in args]
    parts.extend(f"{name}={ascii(value)}" for name, value in kwargs.items())
    return ", ".join(parts)


@icontract.require(lambda func: callable(func), "replay needs a callable target")
@icontract.ensure(lambda result: result is None or "def test_" in result, "generated regressions are pytest tests")
def _regression(
    func: Callable[..., object], arguments: str, awaited: bool, expected: object = _UNSET,
) -> str | None:
    """Replay the live contracts and any captured reference value in pytest.

    Implements: REQ-075
    """
    import hypothesis

    if func.__qualname__ != func.__name__:
        return None
    return _render_test(
        (func.__module__, func.__name__), arguments, awaited, len(getattr(func, "__postconditions__", [])),
        f"Hypothesis {hypothesis.__version__}", inspect.unwrap(func).__code__.co_firstlineno,
        contract_fingerprint(func), expected,
    )


@icontract.require(lambda count, line: count >= 0 and line >= 1, "a call has a source location and contract count")
@icontract.ensure(lambda result, target: result is None or f"import {target[1]} as target" in result, "the test imports its target")
def _render_test(
    target: tuple[str, str], arguments: str, awaited: bool, count: int, backend: str, line: int,
    fingerprint: str | None = None, expected: object = _UNSET,
) -> str | None:
    """Use only validated import names and arguments rendered from literal values."""
    module, name = target
    if not all(s.isidentifier() and not keyword.iskeyword(s) for s in [*module.split("."), name]):
        return None
    call = f"target({arguments})"
    if awaited:
        call = f"asyncio.run({call})"
    if expected is not _UNSET:
        if not _literal(expected, set(), [4096]):
            return None
        call = (f"actual = {call}\n    expected = {ascii(expected)}\n"
                "    assert type(actual) is type(expected) and actual == expected")
    guard = (f"    assert len(getattr(target, '__postconditions__', ())) >= {count}\n"
             if count else "    assert __debug__, 'Enable runtime contracts for replay'\n")
    if fingerprint:
        guard += (f"    assert contract_fingerprint(target) == {fingerprint!r}, "
                  "'Contract changed. Review the original counterexample before updating the replay.'\n")
    return (
        f"# {module}.{name} at line {line}\n"
        f"# Python {sys.version.split()[0]}, {backend}, icontract {icontract.__version__}\n"
        + ("import asyncio\n" if awaited else "")
        + ("from serenecode.adapters.contract_snapshot import contract_fingerprint\n" if fingerprint else "")
        + f"from {module} import {name} as target\n\n\n"
        f"def test_{name}_regression() -> None:\n"
        + guard + f"    {call}\n"
    )


@icontract.require(lambda name: bool(name), "the solver must name a target")
@icontract.ensure(lambda result: result is None or "\n" not in result, "recovered arguments fit on one source line")
def _solver_arguments(message: str, name: str) -> str | None:
    """Decode a single literal CrossHair call. Never reuse the solver's text as code."""
    _, _, text = message.partition("when calling ")
    if not text or len(text) > 8192:
        return None
    text = text.split(" (which ", 1)[0]
    try:
        call = ast.parse(text, mode="eval").body
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name):
            return None
        args = tuple(ast.literal_eval(arg) for arg in call.args)
        kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords if kw.arg}
        if len(kwargs) != len(call.keywords):
            return None
        return _arguments(args, kwargs)
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return None


@icontract.require(lambda finding: isinstance(finding, SymbolicFinding), "a solver result is required")
@icontract.ensure(lambda finding, result: result.outcome == finding.outcome, "adding replay never changes the verdict")
def with_symbolic_replay(finding: SymbolicFinding) -> SymbolicFinding:
    """Add a regression for a supported top-level, synchronous solver target."""
    if finding.outcome != "counterexample":
        return finding
    args = _solver_arguments(finding.message, finding.function_name)
    if args is not None:
        source = _render_test((finding.module_path, finding.function_name), args, False, 1, "CrossHair", finding.line,
                              finding.contract_fingerprint)
        if source:
            return replace(finding, regression_test=source)
    return replace(finding, message=finding.message + " No replayable literal call was captured.")


# no-invariant: transient bookkeeping for a single Hypothesis run
@dataclass
class CallTrace:
    """Count completed calls and remember only the exact exception being reported."""

    completed: int = 0
    failure: BaseException | None = None
    regression: str | None = None
    reference: Callable[..., object] | None = None
    first_result: object = _UNSET
    varied: bool = False

    def invoke(self, func: Callable[..., object], values: dict[str, object]) -> None:
        """Call with the declared parameter kinds and wait for asynchronous contracts.

        Implements: REQ-072
        """
        kwargs = values.copy()
        args = tuple(kwargs.pop(name) for name, p in inspect.signature(func).parameters.items()
                     if p.kind == inspect.Parameter.POSITIONAL_ONLY)
        arguments = _arguments(args, kwargs)
        awaited = False
        expected = _UNSET
        if self.reference is not None:
            try:
                reference_args, reference_kwargs = copy.deepcopy((args, kwargs))
                expected = self.reference(*reference_args, **reference_kwargs)
                if inspect.iscoroutine(expected):
                    expected.close()
                    raise ValueError("Expected a synchronous reference calculation")
                if not _literal(expected, set(), [4096]):
                    raise ValueError("Expected a bounded Python literal from the reference")
            except (Exception, SystemExit) as exc:
                raise ReferenceErrorDuringCheck(str(exc)) from exc
        try:
            result = func(*args, **kwargs)
            if inspect.isawaitable(result):
                awaited = True
                result = asyncio.run(_await_result(result))
            if expected is not _UNSET and (type(result) is not type(expected) or result != expected):
                actual = ascii(result) if _literal(result, set(), [4096]) else f"<{type(result).__name__}>"
                raise ReferenceMismatch(arguments, ascii(expected), actual)
        except BaseException as exc:
            self.failure = exc
            self.regression = _regression(func, arguments, awaited, expected) if arguments is not None else None
            raise
        self.completed += 1
        if type(result) in (int, bool, float, str, bytes) and not self.varied:
            if self.first_result is _UNSET:
                self.first_result = result
            elif self.first_result != result:
                self.varied = True


@icontract.require(lambda pending: inspect.isawaitable(pending), "the call returned an awaitable")
@icontract.ensure(lambda result: not inspect.isawaitable(result), "a completed property supplies a value")
async def _await_result(pending: Awaitable[object]) -> object:
    """Support coroutine objects and custom awaitables on Python 3.10+."""
    return await pending
