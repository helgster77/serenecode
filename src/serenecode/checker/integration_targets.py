"""Lexical import bindings for declared call integrations."""

from __future__ import annotations

import ast
from collections.abc import Iterator

import icontract

from serenecode.checker.compositional_parsing import _get_call_target_name, _resolve_from_import_module

_Definition = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


@icontract.require(lambda node: isinstance(node, ast.AST), "a reference needs a syntax tree")
@icontract.ensure(lambda result: isinstance(result, dict), "names map to their imported targets")
def _bindings(source: str, module: str, node: ast.AST) -> dict[ast.Call, dict[str, str]]:
    """Resolve direct imports and invalidate shadowed names without executing code.

    Implements: REQ-080
    """
    names: dict[str, str] = {}
    _bind_statements(ast.parse(source).body, module, names)
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {call: names for call in _body_calls(node)}
    for arg in ast.walk(node.args):
        if isinstance(arg, ast.arg):
            names[arg.arg] = ""

    # Resolve each right-hand side before rebinding its assignment target.
    # A later reassignment must never supply evidence for an earlier call.
    bindings: dict[ast.Call, dict[str, str]] = {}
    for stmt in node.body:
        if not isinstance(stmt, _Definition):
            calls = tuple(_body_calls(stmt))
            if calls:
                bindings.update(dict.fromkeys(calls, names.copy()))
        _bind_statements([stmt], module, names)
    return bindings


@icontract.require(lambda names: isinstance(names, dict), "bindings use a name dictionary")
@icontract.ensure(lambda result: result is None, "updates are in place")
def _bind_statements(body: list[ast.stmt], module: str, names: dict[str, str]) -> None:
    """Track plain imports, aliases and direct local rebinding."""
    for stmt in body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                first = alias.name.partition(".")[0]
                names[alias.asname or first] = alias.name if alias.asname else first
        elif isinstance(stmt, ast.ImportFrom):
            base = _resolve_from_import_module(stmt, module)
            for alias in stmt.names:
                if alias.name != "*":
                    names[alias.asname or alias.name] = f"{base}.{alias.name}" if base else ""
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            receiver: ast.expr | None = None
            if isinstance(stmt, ast.AnnAssign):
                receiver = stmt.target
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                receiver = stmt.targets[0]
            constructor = _resolve(stmt.value.func, names) if isinstance(stmt.value, ast.Call) else ""
            for child in ast.walk(stmt):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                    names[child.id] = ""
            if isinstance(receiver, ast.Name) and "." in constructor:
                names[receiver.id] = constructor
        elif isinstance(stmt, _Definition):
            names[stmt.name] = ""


@icontract.require(lambda expr: isinstance(expr, ast.expr), "a target expression is required")
@icontract.ensure(lambda result: isinstance(result, str), "unknown names resolve to an empty string")
def _resolve(expr: ast.expr, names: dict[str, str]) -> str:
    """Resolve a direct import, an assigned receiver or an inline constructor."""
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Call):
        owner = _resolve(expr.value.func, names)
        return f"{owner}.{expr.attr}" if owner else ""
    first, _, tail = _get_call_target_name(expr).partition(".")
    imported = names.get(first, first)
    return f"{imported}.{tail}" if tail and imported else imported


@icontract.require(lambda target: bool(target), "a declared call target is required")
@icontract.ensure(lambda result: isinstance(result, bool), "matching is a predicate")
def _matches(expr: ast.expr, target: str, names: dict[str, str]) -> bool:
    """Use the final component only when the specification omits a qualifier."""
    raw = _get_call_target_name(expr)
    resolved = _resolve(expr, names)
    if "." in target:
        return resolved == target
    return target in (raw.rsplit(".", 1)[-1], resolved.rsplit(".", 1)[-1])


@icontract.require(lambda node: isinstance(node, ast.AST), "an implementation body is required")
@icontract.ensure(lambda result: isinstance(result, Iterator), "iterate over calls in the body")
def _body_calls(node: ast.AST) -> Iterator[ast.Call]:
    """Ignore decorators, defaults and uncalled nested function bodies."""
    pending = list(getattr(node, "body", [])) if isinstance(node, _Definition) else [node]
    while pending:
        child = pending.pop()
        if isinstance(child, (_Definition, ast.Lambda)) and not isinstance(node, ast.ClassDef):
            continue
        if isinstance(child, ast.Call):
            yield child
        pending.extend(ast.iter_child_nodes(child))
