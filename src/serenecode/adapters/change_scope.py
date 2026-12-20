"""Plan an explicitly selective request from project-relative changed paths."""

from __future__ import annotations

import ast
from collections import defaultdict
import os
from functools import lru_cache
from pathlib import Path

import icontract

from serenecode.checker.compositional_parsing import _collect_all_imports
from serenecode.checker.spec_traceability import extract_implementations, extract_verifications
from serenecode.contracts.predicates import is_test_module_path
from serenecode.core.incremental import _MAX_CHARS
from serenecode.core.pipeline import SourceFile
from serenecode.ports.file_system import FileReader
from serenecode.source_discovery import build_source_files


@icontract.require(lambda source, module: isinstance(source, str) and bool(module), "named source is required")
@icontract.ensure(lambda result: result is None or isinstance(result, tuple), "imports are immutable when known")
def _imports(source: str, module: str) -> tuple[str, ...] | None:
    """Reject unresolved import machinery instead of assuming no dependencies."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            return None
        if isinstance(node, ast.alias) and node.name in ("import_module", "__import__"):
            return None
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in ("import_module", "__import__", "exec", "eval"):
                return None
    return _collect_all_imports(tree, module)


_cached_imports = lru_cache(maxsize=512)(_imports)


@icontract.require(lambda files, changed: changed.issubset(files), "every seed must be in the inventory")
@icontract.ensure(lambda files, changed, result: changed <= result[0] <= files.keys(), "include all seeds and only inventoried files")
def _affected_files(files: dict[str, SourceFile], changed: set[str]) -> tuple[set[str], str]:
    """Follow the reverse import graph, including package imports and cycles."""
    unresolved_test: str | None = None
    modules: dict[str, str] = {}
    callers: dict[str, set[str]] = defaultdict(set)
    for path, sf in files.items():
        name = sf.importable_module
        if not name or name in modules or "/" in name or "\\" in name:
            return set(files), "Ambiguous module identity"
        modules[name] = path
        scan = _cached_imports if len(sf.source) <= _MAX_CHARS else _imports
        imports = scan(sf.source, sf.module_path.replace("\\", "/"))
        if imports is None:
            if path.startswith("tests/"):
                unresolved_test = unresolved_test or path
                continue
            return set(files), f"Unresolved imports or syntax in {path}"
        for target in imports:
            while target:
                callers[target].add(path)
                target = target.rpartition(".")[0]

    selected = changed.copy()
    reason = "Changed files and transitive importers"
    if unresolved_test:
        # Retain every test, and propagate back into any source importing tests.
        selected.update(p for p in files if is_test_module_path(p))
        reason += f". All tests included because imports or syntax are unresolved in {unresolved_test}"
    pending = list(selected)
    while pending:
        path = pending.pop()
        module = files[path].importable_module
        new = callers[module or ""] - selected
        selected.update(new)
        pending.extend(new)
    return selected, reason


@icontract.require(lambda root, level: bool(root) and 1 <= level <= 6, "selection requires a root and verification level")
@icontract.ensure(lambda sources, result: len(result[0]) <= len(sources) and bool(result[0]) == bool(sources),
                  "selection cannot empty or enlarge a nonempty scope")
def select_changes(
    sources: tuple[SourceFile, ...], changed: tuple[str, ...], root: str, level: int, reader: FileReader,
) -> tuple[tuple[SourceFile, ...], dict[str, object]]:
    """Select only within the requested tree. Keep project-wide evidence separate.

    Implements: REQ-077
    """
    project = Path(root).resolve()

    def relative(path: str) -> str:
        return Path(os.path.relpath(Path(path).absolute(), root)).as_posix()

    requested = {relative(sf.file_path): sf for sf in sources}
    inventory = requested.copy()
    tests = project / "tests"
    if tests.is_dir():
        paths = [p for p in reader.list_python_files(str(tests)) if relative(p) not in inventory]
        for sf in build_source_files(paths, reader, root):
            inventory[relative(sf.file_path)] = sf

    changed_files = {str((project / path).resolve()) for path in changed}
    names = {p for p in requested if str((project / p).resolve()) in changed_files}
    if level == 6:
        selected, reason = set(inventory), "Level 6 needs the full requested tree"
    elif (len(names) != len(changed_files) or not names or
          any(is_test_module_path(p) or p.endswith("/__init__.py") or p == "__init__.py" for p in names)):
        selected, reason = set(inventory), "Change outside ordinary source files"
    else:
        selected, reason = _affected_files(inventory, names)

    scoped = tuple(sf for path, sf in requested.items() if path in selected)
    tags = {
        identifier for path in selected for extract in (extract_implementations, extract_verifications)
        for _, identifier, _ in extract(inventory[path].source)
    }
    return scoped, {
        "mode": "selected" if len(scoped) < len(sources) else "full",
        "reason": reason, "changed": list(changed), "total_files": len(sources),
        "selected_files": sorted(selected.intersection(requested)),
        "affected_tests": sorted(p for p in selected if is_test_module_path(p)),
        "references": sorted(tags),
    }
