"""Precondition refinement for Hypothesis strategy builders.

Inspects icontract precondition lambdas to derive tighter strategies
from common patterns (membership tests, numeric bounds, predicate functions).

This is a core module — it contains pure precondition analysis logic
subject to full structural verification.
"""

from __future__ import annotations

import ast
import inspect
import math
import re
import textwrap
from typing import Callable

import icontract

# silent-except: hypothesis is an optional dependency; graceful fallback when not installed
try:
    from hypothesis import strategies as st
    from hypothesis.strategies import SearchStrategy
except ImportError:
    pass

_KNOWN_PREDICATES: dict[str, Callable[[], SearchStrategy]] = {}


@icontract.ensure(
    lambda result: isinstance(result, dict) and len(result) > 0,
    "result must be a non-empty dict",
)
def _init_known_predicates() -> dict[str, Callable[[], SearchStrategy]]:
    """Lazily build the known-predicate lookup."""
    return {
        "is_valid_verification_level": lambda: st.integers(min_value=1, max_value=6),
        "is_non_negative_int": lambda: st.integers(min_value=0, max_value=1000),
        "is_positive_int": lambda: st.integers(min_value=1, max_value=1000),
        "is_non_empty_string": lambda: st.text(min_size=1, max_size=100).filter(
            lambda value: len(value.strip()) > 0
        ),
        "is_valid_template_name": lambda: st.sampled_from(["default", "strict", "minimal"]),
    }


@icontract.require(lambda func: callable(func), "func must be callable")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.require(lambda annotations: isinstance(annotations, dict), "annotations must be a dict")
@icontract.ensure(lambda result: isinstance(result, dict), "result must be a dict")
def _refine_strategies_with_preconditions(
    func: Callable[..., object],
    strategies: dict[str, SearchStrategy],
    annotations: dict[str, object],
) -> dict[str, SearchStrategy]:
    """Refine strategies using icontract preconditions."""
    preconditions = getattr(func, "__preconditions__", None)
    # icontract joins groups with OR. A single group cannot constrain the others.
    if not preconditions or len(preconditions) != 1:
        return strategies
    refined = dict(strategies)
    # Loop invariant: refined updated for groups[0..i]
    for group in preconditions:
        for contract in group:
            _try_refine_from_condition(contract.condition, refined, annotations)
    return refined


@icontract.require(lambda condition: callable(condition), "condition must be callable")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.ensure(lambda result: result is None, "refinement happens in place")
def _try_refine_from_condition(
    condition: Callable[..., bool],
    strategies: dict[str, SearchStrategy],
    annotations: dict[str, object],
) -> None:
    """Try to refine strategies based on a single precondition."""
    # silent-except: signature introspection can fail for built-ins
    try:
        cond_sig = inspect.signature(condition)
        # The complete call filter can evaluate conditions that depend on a receiver.
        cond_params = list(cond_sig.parameters)
    except (ValueError, TypeError):
        return
    if len(cond_params) != 1:
        return
    param_name = cond_params[0]
    if param_name not in strategies:
        return

    source = _get_lambda_source(condition)

    if annotations.get(param_name) is str:
        pattern = _fullmatch_pattern(condition, source, param_name)
        if pattern is not None:
            strategies[param_name] = st.from_regex(pattern, fullmatch=True)
            return
    if _try_known_predicate(condition, source, param_name, strategies):
        return
    if _try_membership_pattern(source, param_name, strategies, annotations.get(param_name)):
        return
    if _try_numeric_bounds(source, param_name, strategies, annotations):
        return
    _try_filter_fallback(condition, param_name, strategies, annotations)


@icontract.require(lambda source: isinstance(source, str), "a source fragment is required")
@icontract.ensure(lambda result: result is None or isinstance(result, ast.expr), "only expressions are refined")
def _condition_body(source: str) -> ast.expr | None:
    """Read the whole expression. Never infer constraints from a matching substring."""
    # silent-except: dynamic or incomplete source gets the original strategy
    try:
        expr = ast.parse(source.strip(), mode="eval").body
    except (SyntaxError, ValueError):
        return None
    return expr.body if isinstance(expr, ast.Lambda) else expr


@icontract.require(lambda condition: callable(condition), "condition must be callable")
@icontract.require(lambda source: isinstance(source, str), "source must be a string")
@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _try_known_predicate(
    condition: Callable[..., bool], source: str, param_name: str,
    strategies: dict[str, SearchStrategy],
) -> bool:
    """Match known SereneCode contract predicates."""
    from serenecode.contracts import predicates

    expr = _condition_body(source)
    if not (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
            and len(expr.args) == 1 and not expr.keywords and _is_param(expr.args[0], param_name)):
        return False
    name = expr.func.id
    known = _init_known_predicates()
    if name not in known or name in condition.__code__.co_freevars:
        return False
    # The fresh module loader intentionally creates new function objects.
    # Compare the underlying code, never just the spelling of the call.
    actual = condition.__globals__.get(name)
    expected = getattr(predicates, name)
    if not inspect.isfunction(actual) or actual.__module__ != expected.__module__:
        return False
    if inspect.unwrap(actual).__code__ != inspect.unwrap(expected).__code__:
        return False
    strategies[param_name] = known[name]()
    return True


@icontract.require(
    lambda effective_source: isinstance(effective_source, str),
    "effective_source must be a string",
)
@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _try_membership_pattern(
    effective_source: str, param_name: str, strategies: dict[str, SearchStrategy],
    annotation: object = None,
) -> bool:
    """Sample a finite union only if every disjunct is understood.

    Implements: REQ-073
    """
    expr = _condition_body(effective_source)
    if expr is None:
        return False
    alternatives = expr.values if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) else [expr]
    items: list[object] = []
    # Loop invariant: items covers every value in the preceding alternatives
    for node in alternatives:
        if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and _is_param(node.left, param_name)):
            return False
        right = node.comparators[0]
        if isinstance(node.ops[0], ast.In) and isinstance(right, (ast.Tuple, ast.List, ast.Set)):
            elements = right.elts
        elif isinstance(node.ops[0], ast.Eq):
            elements = [right]
        else:
            return False
        # Loop invariant: each accepted value is a literal of the declared type
        for element in elements:
            # silent-except: nonliteral collections require runtime filtering
            try:
                value = ast.literal_eval(element)
            except (ValueError, TypeError):
                return False
            if type(value) not in (int, float, str, bytes, bool, type(None)):
                return False
            if annotation is not None and type(value) is not annotation:
                return False
            items.append(value)
    if not items:
        return False
    strategies[param_name] = st.sampled_from(items)
    return True


@icontract.require(lambda source: isinstance(source, str), "source must be a string")
@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.require(lambda annotations: isinstance(annotations, dict), "annotations must be a dict")
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _try_numeric_bounds(
    source: str, param_name: str, strategies: dict[str, SearchStrategy],
    annotations: dict[str, object],
) -> bool:
    """Match comparisons against numeric literals -> bounded integers/floats.

    Implements: REQ-048

    Bounds are read from the condition's AST, so `x > 0`, `0 < x`, and the
    chained `0.0 < x < 1.0` are all understood, decimal literals keep their
    fractional part, and a strict inequality becomes an excluded endpoint
    rather than a shift by one — shifting by one is right for integers and
    turns a float bound into a domain that excludes the whole contract.
    """
    annotation = annotations.get(param_name)
    if annotation not in (int, float):
        return False
    expr = _condition_body(source)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        # Derive every arm independently. Never drop an unrecognized alternative.
        choices: list[SearchStrategy] = []
        for arm in expr.values:
            local: dict[str, SearchStrategy] = {}
            branch = ast.unparse(arm)
            if not (_try_membership_pattern(branch, param_name, local, annotation)
                    or _try_numeric_bounds(branch, param_name, local, annotations)):
                return False
            choices.append(local[param_name])
        strategies[param_name] = st.one_of(*choices)
        return True
    bounds = _numeric_bounds_from_source(source, param_name)
    if bounds is None:
        return False
    lower, upper = bounds
    if not _bounds_are_satisfiable(lower, upper):
        return False

    if annotation is float:
        strategies[param_name] = st.floats(
            min_value=lower[0] if lower is not None else None,
            max_value=upper[0] if upper is not None else None,
            exclude_min=lower is not None and lower[1],
            exclude_max=upper is not None and upper[1],
            allow_nan=False, allow_infinity=False,
        )
    else:
        low = _integer_bound(lower, -1000.0, is_lower=True)
        high = _integer_bound(upper, 1000.0, is_lower=False)
        if low > high and lower is not None and upper is not None:
            return False
        strategies[param_name] = st.integers(
            min_value=low if lower else min(low, high - 1000),
            max_value=high if upper else max(high, low + 1000),
        )
    return True


@icontract.require(lambda source: isinstance(source, str), "source must be a string")
@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.ensure(
    lambda result: result is None or (isinstance(result, tuple) and len(result) == 2),
    "result must be a (lower, upper) pair or None",
)
def _numeric_bounds_from_source(
    source: str, param_name: str,
) -> tuple[tuple[float, bool] | None, tuple[float, bool] | None] | None:
    """Extract the tightest numeric bounds a condition places on a parameter.

    Implements: REQ-048

    Args:
        source: Source text of the condition lambda.
        param_name: The parameter the bounds must constrain.

    Returns:
        A `(lower, upper)` pair, each either None or `(value, exclusive)`, or
        None when the condition places no parsable numeric bound on the
        parameter.
    """
    expr = _condition_body(source)
    if expr is None:
        return None
    nodes = expr.values if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And) else [expr]

    lower: tuple[float, bool] | None = None
    upper: tuple[float, bool] | None = None

    # Loop invariant: lower/upper hold the tightest bounds seen in nodes[0..i]
    for node in nodes:
        if not isinstance(node, ast.Compare):
            continue
        operands = [node.left] + list(node.comparators)
        for index, operator in enumerate(node.ops):
            left, right = operands[index], operands[index + 1]
            side = _bound_from_operands(left, operator, right, param_name)
            if side is None:
                continue
            is_lower, bound = side
            if is_lower:
                lower = _tighter_bound(lower, bound, is_lower=True)
            else:
                upper = _tighter_bound(upper, bound, is_lower=False)

    if lower is None and upper is None:
        return None
    return (lower, upper)


@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.ensure(
    lambda result: result is None or (isinstance(result, tuple) and len(result) == 2),
    "result must be an (is_lower, bound) pair or None",
)
def _bound_from_operands(
    left: ast.expr, operator: ast.cmpop, right: ast.expr, param_name: str,
) -> tuple[bool, tuple[float, bool]] | None:
    """Read one comparison as a bound on `param_name`, in either orientation."""
    exclusive = isinstance(operator, (ast.Lt, ast.Gt))
    if not isinstance(operator, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
        return None

    if _is_param(left, param_name):
        value = _numeric_literal(right)
        if value is None:
            return None
        # `param < N` bounds above; `param > N` bounds below.
        is_lower = isinstance(operator, (ast.Gt, ast.GtE))
        return (is_lower, (value, exclusive))

    if _is_param(right, param_name):
        value = _numeric_literal(left)
        if value is None:
            return None
        # `N < param` bounds below; `N > param` bounds above.
        is_lower = isinstance(operator, (ast.Lt, ast.LtE))
        return (is_lower, (value, exclusive))

    return None


@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _is_param(node: ast.expr, param_name: str) -> bool:
    """Return True when the node is a plain reference to the parameter."""
    return isinstance(node, ast.Name) and node.id == param_name


@icontract.require(lambda node: isinstance(node, ast.AST), "node must be an AST node")
@icontract.ensure(
    lambda result: result is None or isinstance(result, float),
    "result must be a float or None",
)
def _numeric_literal(node: ast.expr) -> float | None:
    """Return the value of an int/float literal, including a negated one."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _numeric_literal(node.operand)
        return None if inner is None else -inner
    if not isinstance(node, ast.Constant):
        return None
    # bool is a subclass of int, but `True` is not a numeric bound.
    if isinstance(node.value, bool):
        return None
    if isinstance(node.value, (int, float)):
        if isinstance(node.value, int) and abs(node.value) > 2**53:
            return None
        return float(node.value) if math.isfinite(node.value) else None
    return None


@icontract.require(lambda is_lower: isinstance(is_lower, bool), "is_lower must be a bool")
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 2,
    "result must be a (value, exclusive) pair",
)
def _tighter_bound(
    current: tuple[float, bool] | None,
    candidate: tuple[float, bool],
    is_lower: bool,
) -> tuple[float, bool]:
    """Keep whichever of two bounds constrains the domain more."""
    if current is None:
        return candidate
    if candidate[0] == current[0]:
        return (candidate[0], candidate[1] or current[1])
    if is_lower:
        return candidate if candidate[0] > current[0] else current
    return candidate if candidate[0] < current[0] else current


@icontract.require(
    lambda lower: lower is None or (isinstance(lower, tuple) and len(lower) == 2),
    "lower must be a (value, exclusive) pair or None",
)
@icontract.require(
    lambda upper: upper is None or (isinstance(upper, tuple) and len(upper) == 2),
    "upper must be a (value, exclusive) pair or None",
)
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _bounds_are_satisfiable(
    lower: tuple[float, bool] | None,
    upper: tuple[float, bool] | None,
) -> bool:
    """Return True when some value lies between the bounds.

    Implements: REQ-048

    An empty range would otherwise be handed to Hypothesis as a strategy no
    draw can satisfy, so the caller falls back to filtering instead.
    """
    if lower is None or upper is None:
        return True
    if lower[0] < upper[0]:
        return True
    return lower[0] == upper[0] and not lower[1] and not upper[1]


@icontract.require(lambda fallback: isinstance(fallback, float), "fallback must be a float")
@icontract.require(lambda is_lower: isinstance(is_lower, bool), "is_lower must be a bool")
@icontract.ensure(lambda result: isinstance(result, int), "result must be an int")
def _integer_bound(
    bound: tuple[float, bool] | None, fallback: float, is_lower: bool,
) -> int:
    """Convert a bound to the nearest integer inside the allowed range."""
    if bound is None:
        return int(fallback)
    value, exclusive = bound
    if is_lower:
        inclusive = math.ceil(value)
        return inclusive + 1 if exclusive and inclusive == value else inclusive
    inclusive = math.floor(value)
    return inclusive - 1 if exclusive and inclusive == value else inclusive


@icontract.require(lambda condition: callable(condition), "condition must be callable")
@icontract.require(lambda param_name: isinstance(param_name, str), "param_name must be a string")
@icontract.require(lambda strategies: isinstance(strategies, dict), "strategies must be a dict")
@icontract.require(lambda annotations: isinstance(annotations, dict), "annotations must be a dict")
@icontract.ensure(lambda result: result is None, "refinement happens in place")
def _try_filter_fallback(
    condition: Callable[..., bool], param_name: str,
    strategies: dict[str, SearchStrategy], annotations: dict[str, object],
) -> None:
    """Apply condition as a filter on the existing strategy as last resort."""
    annotation = annotations.get(param_name)
    is_literal_like = annotation in (str, int, float)
    if not is_literal_like and not inspect.isclass(annotation):
        return
    # silent-except: filter may fail if strategy and condition are incompatible
    try:
        strategies[param_name] = strategies[param_name].filter(condition)
    except Exception:
        pass


@icontract.require(lambda condition: callable(condition), "condition must be callable")
@icontract.ensure(lambda result: isinstance(result, str), "result must be a string")
def _get_lambda_source(condition: Callable[..., bool]) -> str:
    """Extract the source of a lambda condition only."""
    if getattr(condition, "__name__", None) != "<lambda>":
        return ""
    # silent-except: without an unambiguous expression we retain the original domain
    try:
        lines, start = inspect.getsourcelines(condition)
        tree = ast.parse(textwrap.dedent("".join(lines)))
    except (OSError, TypeError, SyntaxError, ValueError):
        return ""
    candidates = [
        node for node in ast.walk(tree) if isinstance(node, ast.Lambda)
        and start + node.lineno - 1 == condition.__code__.co_firstlineno
    ]
    return ast.unparse(candidates[0]) if len(candidates) == 1 else ""


@icontract.require(lambda items_str: isinstance(items_str, str), "items_str must be a string")
@icontract.ensure(lambda result: result is None or isinstance(result, list), "result must be a list or None")
def _parse_literal_collection(items_str: str) -> list[object] | None:
    """Parse a string of literal values from source code."""
    items: list[object] = []
    # Loop invariant: items contains parsed values for parts[0..i]
    for part in items_str.split(","):
        part = part.strip()
        if not part:
            continue
        if (part.startswith('"') and part.endswith('"')) or (part.startswith("'") and part.endswith("'")):
            items.append(part[1:-1])
        elif part.lstrip("-").isdigit():
            items.append(int(part))
        else:
            # silent-except: unparseable literal falls back to None
            try:
                items.append(float(part))
            except ValueError:
                return None
    return items if items else None


@icontract.require(lambda condition: callable(condition), "inspect the active condition")
@icontract.ensure(lambda result: result is None or isinstance(result, str), "return a literal pattern")
def _fullmatch_pattern(condition: Callable[..., bool], source: str, parameter: str) -> str | None:
    """Recognize positive, bounded re.fullmatch constraints on one string.

    Implements: REQ-086
    """
    expr = _condition_body(source)
    if (isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.IsNot)
            and isinstance(expr.comparators[0], ast.Constant) and expr.comparators[0].value is None):
        expr = expr.left
    if not (isinstance(expr, ast.Call) and len(expr.args) == 2 and not expr.keywords
            and _is_param(expr.args[1], parameter)):
        return None
    func = expr.func
    scope = getattr(condition, "__globals__", {})
    if getattr(getattr(condition, "__code__", None), "co_freevars", ()):
        return None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.attr != "fullmatch" or scope.get(func.value.id) is not re:
            return None
    elif not isinstance(func, ast.Name) or scope.get(func.id) is not re.fullmatch:
        return None
    arg = expr.args[0]
    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        return None
    pattern = arg.value
    # Avoid expanding arbitrary regular expressions into large generated inputs.
    atom = r"(?:[A-Za-z0-9_:/ -]|\\[dws]|\[[a-zA-Z0-9_-]+\])(?:\{[0-9]{1,2}\})?"
    if len(pattern) > 128 or not re.fullmatch(r"(?:" + atom + r")+", pattern):
        return None
    return pattern
