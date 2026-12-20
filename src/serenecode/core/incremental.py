"""Bounded in-process reuse for the pure, file-local parts of Level 1.

Keys include the exact source text, never a timestamp. No AST, mutable
collection, project-level verdict or execution evidence is cached here.
"""

from __future__ import annotations

import ast
from functools import lru_cache

import icontract

from serenecode.config import SerenecodeConfig
from serenecode.models import CheckResult

_MAX_CHARS = 196_608
_Docstrings = tuple[str | None, tuple[tuple[str, int, str], ...]]


@icontract.require(lambda source: isinstance(source, str), "source text is required")
@icontract.ensure(lambda result: isinstance(result[1], tuple), "symbol facts must be immutable")
def _docstrings(source: str) -> _Docstrings:
    """Read module and symbol docstrings from the same revision.

    Implements: REQ-074
    """
    if len(source) > _MAX_CHARS:
        return _scan_docstrings(source)
    return _cached_docstrings(source)


@icontract.require(lambda source: isinstance(source, str), "source text is required")
@icontract.ensure(lambda result: len(result) == 2, "return module and symbol docstrings")
def _scan_docstrings(source: str) -> _Docstrings:
    """Extract immutable facts. The structural checker reports syntax errors."""
    # silent-except: a parse failure has no usable traceability facts
    try:
        tree = ast.parse(source)
    except (SyntaxError, TypeError, ValueError):
        return None, ()
    symbols = tuple(
        (node.name, node.lineno, doc)
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and (doc := ast.get_docstring(node)) is not None
    )
    return ast.get_docstring(tree), symbols


_cached_docstrings = lru_cache(maxsize=512)(_scan_docstrings)


@icontract.require(lambda source: isinstance(source, str), "source text is required")
@icontract.ensure(lambda result: result.level_requested == 1, "structural checks are Level 1 only")
def _structural(source: str, config: SerenecodeConfig, module_path: str, file_path: str) -> CheckResult:
    """Reuse built-in findings only. Pipeline timing is always measured afresh."""
    check = _scan_structure if len(source) > _MAX_CHARS else _cached_structure
    return check(source, config, module_path, file_path)


@icontract.require(lambda config: isinstance(config, SerenecodeConfig), "configuration is required")
@icontract.ensure(lambda result: result.level_requested == 1, "return structural results only")
def _scan_structure(source: str, config: SerenecodeConfig, module_path: str, file_path: str) -> CheckResult:
    """Keep the full policy and both file identities in the key."""
    from serenecode.checker.structural import check_structural

    return check_structural(source, config, module_path, file_path)


_cached_structure = lru_cache(maxsize=256)(_scan_structure)
