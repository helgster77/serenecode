"""Use simple field invariants to generate constructor arguments for property checks."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import typing
from typing import TYPE_CHECKING

import icontract

from serenecode.support.hypothesis_refinement import (
    _condition_body, _get_lambda_source, _numeric_literal, _try_numeric_bounds,
)

if TYPE_CHECKING:
    from hypothesis.strategies import SearchStrategy


@icontract.require(lambda model: inspect.isclass(model), "the constructor must belong to a class")
@icontract.ensure(lambda result: result is None, "the strategy map is updated in place")
def refine_constructor(
    model: type, strategies: dict[str, SearchStrategy], overrides: set[str],
) -> None:
    """Intersect numeric bounds and non-empty text requirements on dataclass fields.

    Implements: REQ-085
    """
    from hypothesis import strategies as st

    invariants = getattr(model, "__invariants__", ())
    if not invariants or not dataclasses.is_dataclass(model):
        return
    try:
        hints = typing.get_type_hints(getattr(model, "__init__"))
    except (NameError, TypeError):
        return
    fields = {f.name for f in dataclasses.fields(model) if f.init and f.name in strategies} - overrides
    clauses: dict[str, list[str]] = {name: [] for name in fields}
    for invariant in invariants:
        condition = invariant.condition
        expr = _condition_body(_get_lambda_source(condition))
        if expr is None or condition.__code__.co_freevars:
            continue
        parts = expr.values if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And) else [expr]
        for part in parts:
            if isinstance(part, ast.Compare):
                _collect_constraints(part, condition.__globals__, clauses)

    for name, bounds in clauses.items():
        if not bounds:
            continue
        if hints.get(name) is str and f"{name} != ''" in bounds:
            strategies[name] = st.text(min_size=1, max_size=100)
        else:
            _try_numeric_bounds(" and ".join(bounds), name, strategies, hints)


@icontract.require(lambda expr: isinstance(expr, ast.Compare), "use only direct comparisons")
@icontract.ensure(lambda result: result is None, "accumulate field constraints")
def _collect_constraints(
    expr: ast.Compare, namespace: dict[str, object], clauses: dict[str, list[str]],
) -> None:
    """Read adjacent pairs in a chain without evaluating application expressions."""
    operands = [expr.left, *expr.comparators]
    for index, op in enumerate(expr.ops):
        left, right = operands[index:index + 2]
        if isinstance(left, ast.Call) and isinstance(left.func, ast.Name) and left.func.id == "len" and len(left.args) == 1:
            if isinstance(op, ast.Gt) and _numeric_literal(right) == 0:
                left = left.args[0]
                right = ast.Constant("")
                op = ast.NotEq()
        for field, other in ((left, right), (right, left)):
            if not (isinstance(field, ast.Attribute) and isinstance(field.value, ast.Name)
                    and field.value.id == "self" and field.attr in clauses):
                continue
            if isinstance(other, ast.Name):
                bound = namespace.get(other.id)
                if isinstance(bound, (float, int)) and type(bound) in (int, float):
                    other = ast.Constant(bound)
            if isinstance(op, ast.NotEq) and isinstance(other, ast.Constant) and other.value == "":
                clauses[field.attr].append(f"{field.attr} != ''")
            elif _numeric_literal(other) is not None and isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                pair = [ast.Name(field.attr), other]
                if field is right:
                    pair.reverse()
                clauses[field.attr].append(ast.unparse(ast.Compare(pair[0], [op], [pair[1]])))
