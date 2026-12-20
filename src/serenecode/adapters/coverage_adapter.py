"""Coverage analysis adapter for Level 3.

This adapter implements the CoverageAnalyzer protocol by running
existing tests under coverage.py tracing, analyzing per-function
coverage, and generating test suggestions for uncovered paths
with mock necessity assessments.

This is an adapter module — it handles I/O (module importing, test
execution, subprocess calls) and is exempt from full contract requirements.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import icontract

from serenecode.adapters.module_loader import _as_existing_python_file, _find_module_spec
from serenecode.checker.structural_helpers import _is_protocol_class, _module_level_statements
from serenecode.contracts.predicates import is_non_empty_string
from serenecode.core.exceptions import ToolNotInstalledError, UnsafeCodeExecutionError
from serenecode.ports.coverage_analyzer import (
    CoverageFinding,
    CoverageSuggestion,
)

try:
    import coverage  # noqa: F401 — presence check only
    _COVERAGE_AVAILABLE = True
except ImportError:
    _COVERAGE_AVAILABLE = False

_TRUST_REQUIRED_MESSAGE = (
    "Level 3 coverage analysis imports and executes project modules. "
    "Re-run with allow_code_execution=True only for trusted code."
)


@icontract.invariant(
    lambda self: len(self.name) > 0 and self.line_start >= 1,
    "name must be non-empty and line_start must be >= 1",
)
@dataclass(frozen=True)
class _FunctionNode:
    """AST-extracted function information."""

    name: str
    qualified_name: str
    line_start: int
    line_end: int
    is_method: bool  # allow-unused: dataclass field used by consumers
    class_name: str | None
    conditional: bool = False
    body_start: int = 0  # first body line; 0 means "the line after line_start"


@icontract.invariant(
    lambda self: self.total_lines >= 0,
    "total_lines must be non-negative",
)
@dataclass(frozen=True)
class _FunctionCoverage:
    """Coverage metrics for a single function."""

    function: _FunctionNode
    total_lines: int
    executed_lines: frozenset[int]
    missing_lines: frozenset[int]
    total_branches: int
    executed_branches: tuple[tuple[int, int], ...]
    missing_branches: tuple[tuple[int, int], ...]
    inactive: bool = False


# Test suggestion helpers live in coverage_suggestions.py.
# Import _generate_suggestions so that analyze_module can use it unchanged.
# This import is placed after _FunctionCoverage to avoid a circular import:
# coverage_suggestions imports _FunctionCoverage from this module.
from serenecode.adapters.coverage_suggestions import (  # noqa: E402
    _generate_suggestions,
    _group_contiguous_lines,
    _find_dependencies_in_lines,
    _build_import_map,
    _get_call_name,
    _is_external_dependency,
    _is_io_call,
    _classify_reason,
    _describe_uncovered_block,
    _generate_test_code,
)


# no-invariant: adapter with mutable coverage cache for single-run optimization
class CoverageAnalyzerAdapter:
    """Coverage analysis implementation using coverage.py.

    Runs existing tests with coverage tracing, analyzes per-function
    coverage, and generates test suggestions for uncovered paths.

    Coverage data is cached per project root so that multiple modules
    in the same project share a single pytest run.
    """

    def __init__(
        self,
        allow_code_execution: bool = False,
        coverage_threshold: float = 80.0,
        test_timeout: int = 600,
        project_root: str | None = None,
    ) -> None:
        """Initialize the coverage analyzer.

        Args:
            allow_code_execution: Must be True to run tests.
            coverage_threshold: Default coverage threshold percentage.
            test_timeout: Maximum seconds for the pytest subprocess to run.
                Defaults to 600 seconds (10 minutes), enough headroom for
                a project test suite of a few minutes. Override via the
                CLI's --coverage-timeout flag for very large suites.
        """
        if not allow_code_execution:
            raise UnsafeCodeExecutionError(_TRUST_REQUIRED_MESSAGE)
        if not _COVERAGE_AVAILABLE:
            raise ToolNotInstalledError(
                "coverage is not installed. Install with: pip install coverage"
            )
        self._allow_code_execution = allow_code_execution
        self._coverage_threshold = coverage_threshold
        self._project_root = project_root
        self._test_timeout = test_timeout
        self._coverage_cache: dict[str, dict[str, Any]] = {}

    @icontract.require(
        lambda self: self._allow_code_execution,
        "code execution must be explicitly allowed",
    )
    @icontract.require(
        lambda module_path: is_non_empty_string(module_path),
        "module_path must be a non-empty string",
    )
    @icontract.require(
        lambda search_paths: isinstance(search_paths, tuple),
        "search_paths must be a tuple",
    )
    @icontract.ensure(lambda result: isinstance(result, list), "result must be a list")
    def analyze_module(
        self,
        module_path: str,
        search_paths: tuple[str, ...] = (),
        coverage_threshold: float | None = None,
    ) -> list[CoverageFinding]:
        """Run coverage analysis on all functions in a module.

        Args:
            module_path: Importable Python module path to analyze.
            search_paths: sys.path roots needed to import the module.
            coverage_threshold: Minimum coverage percentage to pass.

        Returns:
            List of coverage findings per function.
        """
        effective_threshold = self._coverage_threshold if coverage_threshold is None else coverage_threshold

        source_file, source = _resolve_module_source(module_path, search_paths)
        if source_file is None or source is None:
            return []

        functions = _discover_functions(source)
        if not functions:
            return []

        coverage_data = self._get_coverage_data(source_file, search_paths)

        error_finding = _check_coverage_error(coverage_data, module_path)
        if error_finding is not None and not coverage_data.get("files"):
            return [error_finding]
        empty_finding = _check_empty_coverage(coverage_data, module_path)
        if empty_finding is not None:
            return [error_finding or empty_finding]

        function_coverages = _map_coverage_to_functions(
            coverage_data, functions, source_file,
        )

        findings = _build_coverage_findings(
            function_coverages, source, module_path, effective_threshold,
        )
        return ([error_finding] if error_finding is not None else []) + findings

    def _get_coverage_data(
        self,
        source_file: str,
        search_paths: tuple[str, ...],
    ) -> dict[str, Any]:
        """Get coverage data, using cache when available."""
        project_root = self._project_root or _find_project_root(source_file, search_paths)
        cache_key = project_root or source_file
        if cache_key in self._coverage_cache:
            return self._coverage_cache[cache_key]
        coverage_data = _run_tests_with_coverage(
            source_file, search_paths, test_timeout=self._test_timeout, project_root=project_root,
        )
        self._coverage_cache[cache_key] = coverage_data
        return coverage_data


@icontract.require(
    lambda module_path: is_non_empty_string(module_path),
    "module_path must be a non-empty string",
)
@icontract.require(
    lambda search_paths: isinstance(search_paths, tuple),
    "search_paths must be a tuple",
)
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 2
    and (result[0] is None) == (result[1] is None),
    "result must be a pair with both elements set or both None",
)
def _resolve_module_source(
    module_path: str,
    search_paths: tuple[str, ...],
) -> tuple[str | None, str | None]:
    """Resolve a module path to its source file and content."""
    source_path = _as_existing_python_file(module_path)
    if source_path is None:
        spec = _find_module_spec(module_path, search_paths)
        if spec is None or not spec.origin or not spec.origin.endswith(".py"):
            raise ImportError(f"Cannot find Python source for {module_path}")
        source_path = Path(spec.origin)
    source_file = str(source_path.resolve())
    try:
        source = Path(source_file).read_text(encoding="utf-8")
    except OSError:
        return None, None
    return source_file, source


@icontract.require(
    lambda coverage_data: isinstance(coverage_data, dict),
    "coverage_data must be a dict",
)
@icontract.require(
    lambda module_path: is_non_empty_string(module_path),
    "module_path must be a non-empty string",
)
@icontract.ensure(
    lambda result: result is None or isinstance(result, CoverageFinding),
    "result must be a CoverageFinding or None",
)
def _check_coverage_error(
    coverage_data: dict[str, Any],
    module_path: str,
) -> CoverageFinding | None:
    """Return a finding if coverage data has an error, else None."""
    error_msg = coverage_data.get("_error")
    if isinstance(error_msg, str):
        return CoverageFinding(
            function_name="<module>", module_path=module_path,
            line_start=1, line_end=1,
            line_coverage_percent=0.0, branch_coverage_percent=0.0,
            uncovered_lines=(), uncovered_branches=(), suggestions=(),
            meets_threshold=False,
            message=f"Coverage analysis failed for '{module_path}': {error_msg}",
            finding_type=str(coverage_data.get("_error_type", "coverage_error")),
            test_exit_code=coverage_data.get("_test_exit_code"),
        )
    return None


@icontract.require(
    lambda coverage_data: isinstance(coverage_data, dict),
    "coverage_data must be a dict",
)
@icontract.require(
    lambda module_path: is_non_empty_string(module_path),
    "module_path must be a non-empty string",
)
@icontract.ensure(
    lambda result: result is None or isinstance(result, CoverageFinding),
    "result must be a CoverageFinding or None",
)
def _check_empty_coverage(
    coverage_data: dict[str, Any],
    module_path: str,
) -> CoverageFinding | None:
    """Return a finding if no tests exercised the module, else None."""
    if "_has_execution" not in coverage_data:
        coverage_data["_has_execution"] = any(
            f.get("executed_lines") for f in coverage_data.get("files", {}).values()
        )
    if not coverage_data["_has_execution"]:
        return CoverageFinding(
            function_name="<module>", module_path=module_path,
            line_start=1, line_end=1,
            line_coverage_percent=0.0, branch_coverage_percent=0.0,
            uncovered_lines=(), uncovered_branches=(), suggestions=(),
            meets_threshold=False,
            message=(
                f"No test coverage data for '{module_path}' — "
                "no tests found. Write tests to enable coverage analysis."
            ),
            finding_type="no_tests",
        )
    return None


@icontract.require(lambda fc: isinstance(fc, _FunctionCoverage), "fc must be a _FunctionCoverage")
@icontract.ensure(
    lambda fc, result: not result or len(fc.executed_lines | fc.missing_lines) > 0,
    "a measured body line implies coverage recorded at least one line",
)
def _has_measured_body_line(fc: _FunctionCoverage) -> bool:
    """Return True when coverage measured a line inside the function's body.

    Implements: REQ-058

    The ``def`` line runs when the module is imported, so it says nothing
    about whether the function was called. A body that is excluded from
    measurement, is a bare stub, or shares its line with the ``def`` leaves
    no line that could.
    """
    body_start = fc.function.body_start or fc.function.line_start + 1
    return any(line >= body_start for line in fc.executed_lines | fc.missing_lines)


@icontract.require(lambda function: isinstance(function, _FunctionNode), "function must be a _FunctionNode")
@icontract.require(
    lambda module_path: is_non_empty_string(module_path),
    "module_path must be a non-empty string",
)
@icontract.ensure(
    lambda result: result.finding_type == "no_measurable_lines" and not result.meets_threshold,
    "result must be a no-evidence finding",
)
def _no_measurable_lines_finding(function: _FunctionNode, module_path: str) -> CoverageFinding:
    """Build the finding for a function coverage cannot say anything about.

    Implements: REQ-058
    """
    return CoverageFinding(
        function_name=function.qualified_name, module_path=module_path,
        line_start=function.line_start, line_end=function.line_end,
        line_coverage_percent=0.0, branch_coverage_percent=0.0,
        uncovered_lines=(), uncovered_branches=(), suggestions=(),
        meets_threshold=False,
        message=(
            f"'{function.qualified_name}' has no measurable body lines — the body is "
            "excluded from coverage, is a stub, or shares its line with the def — "
            "so Level 3 provides no evidence that it was exercised"
        ),
        finding_type="no_measurable_lines",
    )


@icontract.require(
    lambda function_coverages: isinstance(function_coverages, list),
    "function_coverages must be a list",
)
@icontract.require(
    lambda source: isinstance(source, str),
    "source must be a string",
)
@icontract.require(
    lambda module_path: is_non_empty_string(module_path),
    "module_path must be a non-empty string",
)
@icontract.require(
    lambda threshold: isinstance(threshold, (int, float)),
    "threshold must be numeric",
)
@icontract.ensure(
    lambda function_coverages, result: isinstance(result, list)
    and len(result) == len(function_coverages),
    "result must contain one finding per function coverage entry",
)
def _build_coverage_findings(
    function_coverages: list[_FunctionCoverage],
    source: str,
    module_path: str,
    threshold: float,
) -> list[CoverageFinding]:
    """Build coverage findings from per-function metrics.

    Implements: REQ-058
    """
    findings: list[CoverageFinding] = []
    # Loop invariant: findings contains results for function_coverages[0..i]
    for fc in function_coverages:
        if fc.inactive:
            findings.append(CoverageFinding(
                function_name=fc.function.qualified_name, module_path=module_path,
                line_start=fc.function.line_start, line_end=fc.function.line_end,
                line_coverage_percent=0.0, branch_coverage_percent=0.0,
                uncovered_lines=(), uncovered_branches=(), suggestions=(),
                meets_threshold=False, finding_type="inactive_definition",
                message=f"Definition of '{fc.function.qualified_name}' was not reached in this run.",
            ))
            continue
        if not _has_measured_body_line(fc):
            findings.append(_no_measurable_lines_finding(fc.function, module_path))
            continue
        line_pct = (
            100.0 * len(fc.executed_lines) / fc.total_lines
            if fc.total_lines > 0 else 100.0
        )
        branch_pct = (
            100.0 * len(fc.executed_branches) / fc.total_branches
            if fc.total_branches > 0 else 100.0
        )
        meets = line_pct >= threshold and branch_pct >= threshold

        suggestions: tuple[CoverageSuggestion, ...] = ()
        if not meets and fc.missing_lines:
            suggestions = _generate_suggestions(fc, source, module_path)

        if meets:
            message = (
                f"'{fc.function.qualified_name}' has {line_pct:.0f}% line coverage "
                f"and {branch_pct:.0f}% branch coverage (threshold: {threshold:.0f}%)"
            )
        else:
            message = (
                f"'{fc.function.qualified_name}' has {line_pct:.0f}% line coverage "
                f"and {branch_pct:.0f}% branch coverage — "
                f"{len(fc.missing_lines)} lines uncovered (threshold: {threshold:.0f}%)"
            )

        findings.append(CoverageFinding(
            function_name=fc.function.qualified_name,
            module_path=module_path,
            line_start=fc.function.line_start,
            line_end=fc.function.line_end,
            line_coverage_percent=line_pct,
            branch_coverage_percent=branch_pct,
            uncovered_lines=tuple(sorted(fc.missing_lines)),
            uncovered_branches=fc.missing_branches,
            suggestions=suggestions,
            meets_threshold=meets,
            message=message,
        ))

    return findings


@icontract.require(
    lambda source: isinstance(source, str),
    "source must be a string",
)
@icontract.ensure(lambda result: isinstance(result, list), "result must be a list")
def _discover_functions(source: str) -> list[_FunctionNode]:
    """Parse source and extract all function definitions with line ranges.

    Recursively walks the AST to discover nested functions and methods
    in nested classes, not just top-level definitions.

    Args:
        source: Python source code.

    Returns:
        List of function nodes with name, line range, and class context.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []

    functions: list[_FunctionNode] = []
    _walk_for_functions(tree, functions, prefix="", class_name=None)
    return functions


@icontract.require(
    lambda node: isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)),
    "node must be a function definition",
)
@icontract.require(
    lambda in_protocol: isinstance(in_protocol, bool),
    "in_protocol must be a bool",
)
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _is_protocol_stub(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    in_protocol: bool,
) -> bool:
    """Return True for a Protocol method whose body is only `...`.

    Implements: REQ-051

    Such a body is never executed: what coverage records for it is whether
    the module was imported, not whether any implementation was exercised.
    A body that raises or returns something is real code and still counts.
    """
    if not in_protocol:
        return False
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if isinstance(body[0].value.value, str):
            body = body[1:]
    if len(body) != 1:
        return False
    statement = body[0]
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and statement.value.value is Ellipsis
    )


@icontract.require(
    lambda node: isinstance(node, ast.AST),
    "node must be an AST node",
)
@icontract.require(
    lambda functions: isinstance(functions, list),
    "functions must be a list",
)
@icontract.require(
    lambda prefix: isinstance(prefix, str),
    "prefix must be a string",
)
@icontract.ensure(
    lambda result: result is None,
    "function mutates the accumulator list in place",
)
def _walk_for_functions(
    node: ast.AST,
    functions: list[_FunctionNode],
    prefix: str,
    class_name: str | None,
    in_protocol: bool = False,
    conditional: bool = False,
) -> None:
    """Recursively discover function definitions in an AST subtree.

    Implements: REQ-051

    Args:
        node: Current AST node to examine.
        functions: Accumulator list for discovered functions.
        prefix: Dotted qualified name prefix from enclosing scopes.
        class_name: Enclosing class name if inside a class, None otherwise.
        in_protocol: True when the enclosing class is a typing.Protocol.
    """
    # Variant: AST depth decreases with each recursive call
    body = getattr(node, "body", [])
    direct = set(body)
    for child in _module_level_statements(body):
        guarded = conditional or child not in direct
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if _is_protocol_stub(child, in_protocol):
                continue
            qualified = f"{prefix}.{child.name}" if prefix else child.name
            functions.append(_FunctionNode(
                name=child.name,
                qualified_name=qualified,
                line_start=child.lineno,
                line_end=child.end_lineno or child.lineno,
                is_method=class_name is not None,
                class_name=class_name,
                conditional=guarded,
                body_start=max(child.body[0].lineno, child.lineno + 1),
            ))
            # Recurse into function body for nested functions
            _walk_for_functions(child, functions, prefix=qualified, class_name=None)
        elif isinstance(child, ast.ClassDef):
            qualified = f"{prefix}.{child.name}" if prefix else child.name
            # Recurse into class body for methods and nested classes
            _walk_for_functions(
                child, functions, prefix=qualified, class_name=child.name,
                in_protocol=_is_protocol_class(child), conditional=guarded,
            )


@icontract.require(
    lambda source_file: is_non_empty_string(source_file),
    "source_file must be a non-empty string",
)
@icontract.require(
    lambda search_paths: isinstance(search_paths, tuple),
    "search_paths must be a tuple",
)
@icontract.ensure(lambda result: isinstance(result, dict), "result must be a dict")
def _run_tests_with_coverage(
    source_file: str,
    search_paths: tuple[str, ...],
    test_timeout: int = 600,
    project_root: str | None = None,
) -> dict[str, Any]:
    """Run tests in subprocess with coverage and return JSON data.

    Implements: REQ-071

    Args:
        source_file: Absolute path to the source file being analyzed.
        search_paths: Import roots for the project.
        test_timeout: Maximum seconds for the pytest subprocess.

    Returns:
        Parsed coverage JSON data, or empty dict on failure.
    """
    # Find project root by walking up from source file
    project_root = project_root or _find_project_root(source_file, search_paths)
    if project_root is None:
        return {}

    # Determine coverage scope: use the source root (search paths) to
    # cover all project source in a single run, not just one file's dir.
    cov_source = _find_source_root(project_root, search_paths)

    with tempfile.TemporaryDirectory() as tmpdir:
        json_file = os.path.join(tmpdir, "coverage.json")

        cmd = [
            sys.executable, "-m", "pytest",
            "--no-header", "-q",
            f"--cov={cov_source}",
            "--cov-branch",
            f"--cov-report=json:{json_file}",
            "--cov-report=",
            "--tb=short",
        ]
        # Leave positional paths unset so pytest collects all configured testpaths.

        from serenecode.adapters import safe_subprocess_env

        extra: dict[str, str] = {}
        extra["COVERAGE_FILE"] = os.path.join(tmpdir, ".coverage")
        if search_paths:
            existing_pypath = os.environ.get("PYTHONPATH", "")
            existing_parts = set(existing_pypath.split(os.pathsep)) if existing_pypath else set()
            new_parts: list[str] = []
            # Loop invariant: new_parts contains search_paths[0..i] not already in existing
            for sp in search_paths:
                if sp not in existing_parts:
                    new_parts.append(sp)
            if new_parts or existing_pypath:
                all_parts = new_parts + ([existing_pypath] if existing_pypath else [])
                extra["PYTHONPATH"] = os.pathsep.join(all_parts)
        env = safe_subprocess_env(extra_paths=extra)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=test_timeout,
                cwd=project_root,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return {"_error": f"test execution timed out after {test_timeout} seconds"}
        except FileNotFoundError:
            return {"_error": "pytest not found — install pytest and pytest-cov"}
        except OSError as os_err:
            return {"_error": f"cannot run pytest: {os_err}"}

        if not os.path.exists(json_file):
            stderr_hint = (proc.stderr or "").strip()[:200]
            return {"_error": f"pytest did not produce coverage data (exit {proc.returncode})"
                    + (f": {stderr_hint}" if stderr_hint else ""),
                    "_error_type": "test_execution_error", "_test_exit_code": proc.returncode}

        try:
            with open(json_file, encoding="utf-8") as f:
                data: dict[str, Any] = json.load(f)
            data["_project_root"] = project_root
            data["_test_exit_code"] = proc.returncode
            if proc.returncode != 0:
                data["_error_type"] = "test_failure" if proc.returncode == 1 else "test_execution_error"
                output = "\n".join((proc.stdout.strip(), proc.stderr.strip())).strip()
                if len(output) > 4000:
                    failures = output.partition(" FAILURES ")[2] or output
                    output = failures[:2800] + "\n...\n" + output[-1100:]
                data["_error"] = f"pytest exited with code {proc.returncode}: {output}"
            return data
        except json.JSONDecodeError as json_err:
            return {"_error": f"coverage JSON is malformed: {json_err}"}
        except OSError as read_err:
            return {"_error": f"cannot read coverage JSON: {read_err}"}


@icontract.require(
    lambda source_file: isinstance(source_file, str),
    "source_file must be a string",
)
@icontract.require(
    lambda search_paths: isinstance(search_paths, tuple),
    "search_paths must be a tuple",
)
@icontract.ensure(
    lambda result: result is None or isinstance(result, str),
    "result must be a string or None",
)
def _find_project_root(
    source_file: str,
    search_paths: tuple[str, ...],
) -> str | None:
    """Find the project root directory.

    Walks up from source_file looking for pyproject.toml or setup.py.
    Falls back to the first search path.

    Args:
        source_file: Path to the source file.
        search_paths: Import roots.

    Returns:
        Project root path, or None.
    """
    current = Path(source_file).parent
    # Variant: depth decreases each iteration
    for _ in range(20):
        if any((current / marker).exists() for marker in ("pyproject.toml", "setup.py", "pytest.ini", "setup.cfg", "SERENECODE.md")):
            return str(current)
        parent = current.parent
        if parent == current:
            break
        current = parent

    if search_paths:
        return search_paths[0]
    return None


@icontract.require(
    lambda project_root: is_non_empty_string(project_root),
    "project_root must be a non-empty string",
)
@icontract.require(
    lambda search_paths: isinstance(search_paths, tuple),
    "search_paths must be a tuple",
)
@icontract.ensure(
    lambda result: isinstance(result, str),
    "result must be a non-empty string",
)
def _find_source_root(
    project_root: str,
    search_paths: tuple[str, ...],
) -> str:
    """Find the source root directory for coverage scoping.

    Uses the first search path that exists, then falls back to
    common source directory names, then the project root itself.

    Args:
        project_root: Project root directory.
        search_paths: Import roots for the project.

    Returns:
        Path to use as the --cov source root.
    """
    # Prefer an explicit search path that exists
    # Loop invariant: checked search_paths[0..i] for existence
    for sp in search_paths:
        if os.path.isdir(sp):
            return sp

    # Fall back to common source directory names
    # Loop invariant: checked candidates[0..i] for existence
    for candidate in ("src", "lib"):
        src_path = os.path.join(project_root, candidate)
        if os.path.isdir(src_path):
            return src_path

    return project_root


@icontract.require(
    lambda coverage_data: isinstance(coverage_data, dict),
    "coverage_data must be a dict",
)
@icontract.require(
    lambda functions: isinstance(functions, list),
    "functions must be a list",
)
@icontract.require(
    lambda source_file: isinstance(source_file, str),
    "source_file must be a string",
)
@icontract.ensure(lambda result: isinstance(result, list), "result must be a list")
def _map_coverage_to_functions(
    coverage_data: dict[str, Any],
    functions: list[_FunctionNode],
    source_file: str,
) -> list[_FunctionCoverage]:
    """Map file-level coverage data to per-function metrics.

    Args:
        coverage_data: Parsed JSON from coverage.py report.
        functions: AST-discovered functions.
        source_file: Absolute path to the source file.

    Returns:
        List of per-function coverage metrics.
    """
    if not coverage_data:
        return _zero_coverage_for_all(functions)

    file_info = _find_file_coverage_data(coverage_data, source_file)
    if file_info is None:
        return _zero_coverage_for_all(functions)

    return _map_file_info_to_functions(file_info, functions)


@icontract.require(
    lambda functions: isinstance(functions, list),
    "functions must be a list",
)
@icontract.ensure(
    lambda functions, result: isinstance(result, list) and len(result) == len(functions),
    "result must contain one zero-coverage entry per function",
)
def _zero_coverage_for_all(functions: list[_FunctionNode]) -> list[_FunctionCoverage]:
    """Return zero-coverage entries for all functions."""
    results: list[_FunctionCoverage] = []
    # Loop invariant: results contains zero-coverage entries for functions[0..i]
    for func in functions:
        total = max(1, func.line_end - func.line_start + 1)
        all_lines = frozenset(range(func.line_start, func.line_end + 1))
        results.append(_FunctionCoverage(
            function=func, total_lines=total,
            executed_lines=frozenset(), missing_lines=all_lines,
            total_branches=0, executed_branches=(), missing_branches=(),
        ))
    return results


@icontract.require(
    lambda coverage_data: isinstance(coverage_data, dict),
    "coverage_data must be a dict",
)
@icontract.require(
    lambda source_file: isinstance(source_file, str),
    "source_file must be a string",
)
@icontract.ensure(
    lambda result: result is None or isinstance(result, dict),
    "result must be a dict or None",
)
def _find_file_coverage_data(
    coverage_data: dict[str, Any],
    source_file: str,
) -> dict[str, Any] | None:
    """Find the coverage data entry matching source_file."""
    index = coverage_data.get("_file_index")
    if index is None:
        index = {}
        root = coverage_data.get("_project_root", "")
        # Loop invariant: each report file visited has at most one identity entry.
        for key, entry in coverage_data.get("files", {}).items():
            identity = _file_identity(os.path.join(root, key))
            if identity is not None:
                index.setdefault(identity, entry)
        coverage_data["_file_index"] = index
    match: dict[str, Any] | None = index.get(_file_identity(source_file))
    return match


@icontract.require(lambda path: isinstance(path, str), "a file name is required")
@icontract.ensure(lambda result: result is None or isinstance(result, str) or len(result) == 2,
                  "a measured file is keyed by path or device and inode")
def _file_identity(path: str) -> tuple[int, int] | str | None:
    """Match links like samefile, falling back to normalized paths for missing files."""
    try:
        stat = os.stat(path)
        return stat.st_dev, stat.st_ino
    except FileNotFoundError:
        return os.path.realpath(path)
    except (OSError, ValueError):
        return None


@icontract.require(
    lambda file_info: isinstance(file_info, dict),
    "file_info must be a dict",
)
@icontract.require(
    lambda functions: isinstance(functions, list),
    "functions must be a list",
)
@icontract.ensure(
    lambda functions, result: isinstance(result, list) and len(result) == len(functions),
    "result must contain one coverage entry per function",
)
def _map_file_info_to_functions(
    file_info: dict[str, Any],
    functions: list[_FunctionNode],
) -> list[_FunctionCoverage]:
    """Map file-level coverage data to per-function metrics."""
    executed_lines_set = frozenset(file_info.get("executed_lines", []))
    missing_lines_set = frozenset(file_info.get("missing_lines", []))
    executed_branches_raw: list[list[int]] = file_info.get("executed_branches", [])
    missing_branches_raw: list[list[int]] = file_info.get("missing_branches", [])
    executed_branches_all = tuple((b[0], b[1]) for b in executed_branches_raw if len(b) == 2)
    missing_branches_all = tuple((b[0], b[1]) for b in missing_branches_raw if len(b) == 2)

    results: list[_FunctionCoverage] = []
    # Loop invariant: results contains coverage for functions[0..i]
    for func in functions:
        func_range = range(func.line_start, func.line_end + 1)
        func_executed = frozenset(l for l in executed_lines_set if l in func_range)
        func_missing = frozenset(l for l in missing_lines_set if l in func_range)
        total = len(func_executed | func_missing)
        func_exec_branches = tuple(b for b in executed_branches_all if b[0] in func_range)
        func_miss_branches = tuple(b for b in missing_branches_all if b[0] in func_range)
        total_branches = len(func_exec_branches) + len(func_miss_branches)
        results.append(_FunctionCoverage(
            function=func, total_lines=total,
            executed_lines=func_executed, missing_lines=func_missing,
            total_branches=total_branches,
            executed_branches=func_exec_branches,
            missing_branches=func_miss_branches,
            inactive=(func.conditional and bool(executed_lines_set)
                      and func.line_start in func_missing and not func_executed),
        ))
    return results
