"""Identify changes to contracts independently of ordinary implementation edits."""

from __future__ import annotations

import ast
import hashlib
import inspect
import re
import textwrap
from collections.abc import Callable, Iterator

import icontract


@icontract.require(lambda func: callable(func), "the inspected object must be callable")
@icontract.ensure(lambda result: bool(result.name), "a declaration has a name")
def _declaration(func: Callable[..., object]) -> ast.FunctionDef | ast.AsyncFunctionDef:
    """Use the function's original syntax, with locations and comments removed."""
    source = textwrap.dedent(inspect.getsource(inspect.unwrap(func)))
    node = ast.parse(source).body[0]
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        raise ValueError("Cannot identify a function declaration")
    return node


@icontract.require(lambda node: isinstance(node, ast.AST), "walk an inspected syntax tree")
@icontract.ensure(lambda result: isinstance(result, Iterator), "iterate over direct dependencies")
def _dependencies(func: Callable[..., object], node: ast.AST) -> Iterator[Callable[..., object]]:
    """Include direct named calls such as a checkout calling a pricing helper."""
    namespace = inspect.unwrap(func).__globals__
    names = {n.func.id for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    for name in sorted(names):
        callee = namespace.get(name)
        if inspect.isfunction(callee) and callee is not func and (
            getattr(callee, "__preconditions__", None) or getattr(callee, "__postconditions__", None)
        ):
            yield callee


@icontract.require(lambda func: callable(func), "an oracle needs a target")
@icontract.ensure(lambda result: result is None or inspect.isfunction(result), "return a reference function")
def reference_for(func: Callable[..., object]) -> Callable[..., object] | None:
    """Look up an independent, synchronous reference calculation in the target module.

    Implements: REQ-084
    """
    original = inspect.unwrap(func)
    registry = getattr(original, "__globals__", {}).get("__serenecode_oracles__", {})
    if not isinstance(registry, dict):
        raise ValueError("__serenecode_oracles__ must map qualified names to reference functions")
    key = original.__qualname__
    if key not in registry:
        return None
    reference = registry[key]
    if (not inspect.isfunction(reference) or inspect.unwrap(reference) is original
            or inspect.iscoroutinefunction(inspect.unwrap(reference)) or reference.__name__ == "<lambda>"):
        raise ValueError(f"Use a separate named synchronous reference function for {key}")
    return reference


@icontract.require(lambda func: callable(func), "the target must be callable")
@icontract.ensure(lambda result: result is None or len(result) == 64, "return a SHA-256 digest if available")
def contract_fingerprint(func: Callable[..., object]) -> str | None:
    """Hash decorator syntax on the function and its direct named contracted helpers.

    Implements: REQ-081
    """
    try:
        declaration = _declaration(func)
        normalized = []
        for target in (func, *_dependencies(func, declaration)):
            part = declaration if target is func else _declaration(target)
            syntax = [ast.dump(d) for d in part.decorator_list]
            reference = reference_for(target)
            if reference:
                syntax.extend((reference.__module__, ast.dump(_declaration(reference))))
            normalized.append((part.name, syntax))
        return hashlib.sha256(repr(normalized).encode()).hexdigest()
    except (OSError, TypeError, SyntaxError, ValueError, AttributeError, IndexError):
        return None


@icontract.require(lambda func: callable(func), "a calling function is required")
@icontract.ensure(lambda result: result is None or bool(result), "a known owner has a name")
def violated_helper(func: Callable[..., object], error: BaseException) -> str | None:
    """Identify the direct helper whose contract location appears in the violation."""
    match = re.match(r"File (.+), line (\d+) in ", str(error))
    if not match:
        return None
    try:
        for helper in _dependencies(func, _declaration(func)):
            original = inspect.unwrap(helper)
            if inspect.getsourcefile(original) != match[1]:
                continue
            lines, start = inspect.getsourcelines(original)
            if start <= int(match[2]) < start + len(lines):
                return f"{helper.__module__}.{helper.__qualname__}"
    except (OSError, TypeError, SyntaxError, ValueError, AttributeError, IndexError):
        return None
    return None
