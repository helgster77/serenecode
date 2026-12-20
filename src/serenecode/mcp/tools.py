"""MCP tool implementations.

Each function in this module is registered as an MCP tool by `server.py`.
The implementations are intentionally thin: they delegate to the existing
serenecode public API and project the result into a JSON-friendly shape.

This module is part of the MCP composition root and is exempt from
full structural verification.
"""

from __future__ import annotations

import ast
import os
from dataclasses import dataclass, field, replace
from typing import Callable

import icontract

from serenecode.adapters import project_output_on_stderr, wire_adapters
from serenecode.adapters.local_fs import LocalFileReader
from serenecode.checker.structural import check_structural
from serenecode.config import (
    ModuleHealthConfig,
    SerenecodeConfig,
    default_config,
    parse_serenecode_md,
)
from serenecode.core.exceptions import UnsafeCodeExecutionError
from serenecode.core.pipeline import SourceFile, run_pipeline
from serenecode.mcp.schemas import (
    CheckResponse,
    response_to_dict,
    to_check_response,
)
from serenecode.models import CheckResult
from serenecode.contracts.predicates import is_test_module_path
from serenecode.mcp.scope import filter_function_result, resolve_function_target, scope_error
from serenecode.adapters.change_scope import select_changes
from serenecode.adapters.traceability_context import discover_traceability_sources
from serenecode.source_discovery import (
    build_source_files,
    determine_context_root,
    discover_test_file_stems,
    find_serenecode_md,
    find_spec_md,
    is_test_file_path,
)


# ---------------------------------------------------------------------------
# Server-level state
# ---------------------------------------------------------------------------


# no-invariant: simple per-process state container; allow_code_execution / project_root mutate only at startup
@dataclass
class ServerState:
    """Per-process state for the MCP server.

    Holds the project root, the allow-code-execution flag granted at
    server startup, and a small cache of parsed configs keyed by
    SERENECODE.md path so repeated tool calls don't re-parse on every
    request. The cache invalidates whenever the file's contents change.
    """

    project_root: str | None = None
    allow_code_execution: bool = False
    last_check: CheckResponse | None = None
    contracts: dict[tuple[str, str, str], str] = field(default_factory=dict)
    config_cache: dict[str, tuple[str, SerenecodeConfig]] = field(default_factory=dict)


_STATE: ServerState = ServerState()


@icontract.ensure(
    lambda result: isinstance(result, ServerState),
    "result must be the singleton ServerState",
)
def get_state() -> ServerState:
    """Return the singleton server state (used by server.py)."""
    return _STATE


# allow-unused: used by test infrastructure
@icontract.ensure(
    lambda: _STATE.project_root is None and _STATE.allow_code_execution is False,
    "after reset, state is in its default read-only configuration",
)
def reset_state() -> None:
    """Reset server state. Used by tests."""
    global _STATE
    _STATE = ServerState()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@icontract.require(lambda path: isinstance(path, str), "a path is required")
@icontract.ensure(lambda result: os.path.isabs(result), "MCP paths resolve to absolute paths")
def _absolute_path(path: str) -> str:
    """Resolve every relative request against the configured workspace."""
    return os.path.abspath(os.path.join(_STATE.project_root or os.getcwd(), path))


@icontract.require(
    lambda path: path is None or isinstance(path, str),
    "path must be None or a string",
)
@icontract.ensure(
    lambda result: isinstance(result, str) and len(result) > 0,
    "result must be a non-empty path string",
)
def _resolve_root(path: str | None) -> str:
    """Resolve a project root from a tool argument or fall back to server state."""
    target = _absolute_path(path or ".")
    if _STATE.project_root and os.path.commonpath((target, _STATE.project_root)) == _STATE.project_root:
        return _STATE.project_root
    return determine_context_root(target)


@icontract.require(
    lambda project_root: isinstance(project_root, str) and len(project_root) > 0,
    "project_root must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, SerenecodeConfig),
    "result must be a SerenecodeConfig",
)
def _load_config(project_root: str) -> SerenecodeConfig:
    """Load (and cache) the SerenecodeConfig for a project root."""
    reader = LocalFileReader()
    serenecode_md = find_serenecode_md(project_root, reader)
    if serenecode_md is None:
        return default_config()
    content = reader.read_file(serenecode_md)
    cached = _STATE.config_cache.get(serenecode_md)
    if cached is not None and cached[0] == content:
        return cached[1]
    config = parse_serenecode_md(content)
    _STATE.config_cache[serenecode_md] = (content, config)
    return config


@icontract.require(
    lambda level: isinstance(level, int) and 1 <= level <= 6,
    "level must be 1-6",
)
@icontract.ensure(lambda result: result is None, "no return value")
def _gate_code_execution(level: int) -> None:
    """Raise UnsafeCodeExecutionError if level requires code execution but it's not allowed."""
    if level >= 3 and not _STATE.allow_code_execution:
        raise UnsafeCodeExecutionError(
            "Levels 3-6 import and execute project modules. "
            "Start the server with --allow-code-execution to enable them.",
        )


@icontract.require(
    lambda file_path: isinstance(file_path, str) and len(file_path) > 0,
    "file_path must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 3,
    "result must be a (config, source_files, project_root) triple",
)
def _build_pipeline_for_file(
    file_path: str,
) -> tuple[SerenecodeConfig, tuple[SourceFile, ...], str]:
    """Build a single-file SourceFile tuple plus the resolved project root."""
    project_root = _resolve_root(os.path.dirname(file_path))
    reader = LocalFileReader()
    config = _load_config(project_root)
    source_files = build_source_files([file_path], reader, project_root)
    return config, source_files, project_root


@icontract.require(
    lambda level: isinstance(level, int) and 1 <= level <= 6,
    "level must be 1-6",
)
@icontract.ensure(
    lambda result: isinstance(result, dict),
    "result is a dict of adapter handles (some may be None)",
)
def _wire_adapters(level: int, project_root: str | None = None) -> dict[str, object]:
    """Wire up the adapter set for the requested level (mirrors `_run_check`).

    Thin MCP shim over the shared `serenecode.adapters.wire_adapters`:
    silent on unavailable backends, and wires the unavailable-dead-code
    placeholder so vulture's absence surfaces as SKIPPED findings.
    """
    (type_checker, coverage_analyzer, property_tester,
     symbolic_checker, dead_code_analyzer) = wire_adapters(
        level, dead_code_placeholder=True, project_root=project_root,
        allow_code_execution=_STATE.allow_code_execution,
    )
    return {
        "type_checker": type_checker,
        "coverage_analyzer": coverage_analyzer,
        "property_tester": property_tester,
        "symbolic_checker": symbolic_checker,
        "dead_code_analyzer": dead_code_analyzer,
    }


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 2,
    "result must be a (spec_content, test_sources) pair",
)
def _load_spec_inputs(path: str) -> tuple[str | None, tuple[tuple[str, str], ...]]:
    """Load auto-discovered SPEC.md content and test sources for a path."""
    reader = LocalFileReader()
    spec_file = find_spec_md(path, reader)
    if spec_file is None:
        return None, ()

    spec_content = reader.read_file(spec_file)
    project_root = os.path.dirname(spec_file)
    tests_dir = os.path.join(project_root, "tests")
    if not os.path.isdir(tests_dir):
        return spec_content, ()

    try:
        test_files = reader.list_python_files(tests_dir)
    except OSError:
        return spec_content, ()

    test_sources: list[tuple[str, str]] = []
    # Loop invariant: test_sources contains collected test file sources from test_files[0..i]
    for test_file in test_files:
        try:
            test_sources.append((test_file, reader.read_file(test_file)))
        except OSError:
            continue
    return spec_content, tuple(test_sources)


# ---------------------------------------------------------------------------
# Tool: serenecode_check
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str),
    "path must be a string",
)
@icontract.require(
    lambda level: isinstance(level, int),
    "level must be an int",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "passed" in result,
    "result must be a JSON-friendly CheckResponse dict",
)
def tool_check(path: str = ".", level: int = 1, changed_paths: list[str] | None = None) -> dict[str, object]:
    """Run the verification pipeline on a directory or file path (CI / full tree).

    Prefer `tool_check_function` or `tool_check_file` during interactive editing.
    Mirrors the `serenecode check <path>` CLI behavior: the literal path
    is what gets scanned (not its enclosing project root). Configuration
    is loaded from the nearest SERENECODE.md walking up from `path`.

    Args:
        path: Directory or file to check. Defaults to the configured project root or the current directory.
        changed_paths: Changed files relative to the project root. Follow their importers within path.
        level: Verification level (1-6). Levels 3+ require the server to
            have been started with --allow-code-execution.

    Returns:
        A JSON-friendly dict shaped as a CheckResponse.
    """
    if not 1 <= level <= 6:
        raise ValueError(f"level must be between 1 and 6, got {level}")
    _gate_code_execution(level)
    abs_path = _absolute_path(path)
    reader = LocalFileReader()
    project_root = _resolve_root(abs_path)
    config = _load_config(project_root)
    files = reader.list_python_files(abs_path)
    source_files = build_source_files(files, reader, project_root)
    scope = None
    requested_sources = source_files
    if changed_paths:
        source_files, scope = select_changes(source_files, tuple(changed_paths), project_root, level, reader)
    test_stems = discover_test_file_stems(project_root, reader)
    spec_content, test_sources = _load_spec_inputs(project_root)
    adapters = _wire_adapters(level, project_root)
    with project_output_on_stderr():
        result = run_pipeline(
            source_files=source_files,
            level=level,
            start_level=1,
            config=config,
            known_test_stems=test_stems,
            spec_content=spec_content,
            test_sources=test_sources,
            dead_code_sources=requested_sources if changed_paths else None,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
            **adapters,  # type: ignore[arg-type]
        )
    response = replace(to_check_response(result, project_root), scope=scope)
    return _remember(response)


# ---------------------------------------------------------------------------
# Tool: serenecode_check_file
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda level: isinstance(level, int),
    "level must be an int",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "passed" in result,
    "result must be a JSON-friendly CheckResponse dict",
)
def tool_check_file(path: str, level: int = 1) -> dict[str, object]:
    """Run the verification pipeline scoped to a single source file.

    Use this during editing for focused results. Level 3 can still run the full suite.

    Args:
        path: Absolute or project-relative path to the source file.
            (Same parameter name as `serenecode_check` for consistency.)
        level: Verification level (1-6). Levels 3+ require the server to
            have been started with --allow-code-execution.

    Returns:
        A JSON-friendly dict shaped as a CheckResponse with findings only
        for the named file.
    """
    if not 1 <= level <= 6:
        raise ValueError(f"level must be between 1 and 6, got {level}")
    _gate_code_execution(level)
    abs_file = _absolute_path(path)
    config, source_files, project_root = _build_pipeline_for_file(abs_file)
    reader = LocalFileReader()
    test_stems = discover_test_file_stems(project_root, reader)
    spec_content, test_sources = _load_spec_inputs(abs_file)
    adapters = _wire_adapters(level, project_root)
    with project_output_on_stderr():
        result = run_pipeline(
            source_files=source_files,
            level=level,
            start_level=1,
            config=config,
            known_test_stems=test_stems,
            spec_content=spec_content,
            test_sources=test_sources,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
            **adapters,  # type: ignore[arg-type]
        )
    response = to_check_response(result, project_root)
    return _remember(response)


# ---------------------------------------------------------------------------
# Tool: serenecode_check_function
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda function: isinstance(function, str) and len(function) > 0,
    "function must be a non-empty string",
)
@icontract.require(
    lambda level: isinstance(level, int),
    "level must be an int",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "passed" in result,
    "result must be a JSON-friendly CheckResponse dict",
)
def tool_check_function(
    path: str,
    function: str,
    level: int = 1,
) -> dict[str, object]:
    """Primary MCP entry point while editing: one function in one file.

    Prefer this over `tool_check` (full tree) on each edit.

    For Level 1 this runs the structural checker on the file's source string
    and filters results to the named function. For Levels 2+ it runs the
    full pipeline on a single-file source set and filters afterward.

    Args:
        path: Path to the source file containing the function. (Same
            parameter name as `serenecode_check` for consistency.)
        function: Qualified function name (for example Class.method), or an
            unambiguous short name. Missing or ambiguous names fail explicitly.
        level: Verification level (1-6). Levels 3+ require the server to
            have been started with --allow-code-execution.

    Returns:
        A JSON-friendly dict shaped as a CheckResponse with findings only
        for the named function.
    """
    if not 1 <= level <= 6:
        raise ValueError(f"level must be between 1 and 6, got {level}")
    _gate_code_execution(level)
    abs_file = _absolute_path(path)
    config, source_files, project_root = _build_pipeline_for_file(abs_file)
    try:
        target = resolve_function_target(source_files[0], function)
    except (SyntaxError, ValueError) as exc:
        response = to_check_response(scope_error(abs_file, function, level, str(exc)), project_root)
        _STATE.last_check = response
        return response_to_dict(response)
    reader = LocalFileReader()
    test_stems = discover_test_file_stems(project_root, reader)
    spec_content, test_sources = _load_spec_inputs(abs_file)
    adapters = _wire_adapters(level, project_root)
    with project_output_on_stderr():
        result = run_pipeline(
            source_files=source_files,
            level=level,
            start_level=1,
            config=config,
            known_test_stems=test_stems,
            spec_content=spec_content,
            test_sources=test_sources,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
            **adapters,  # type: ignore[arg-type]
        )
    filtered = filter_function_result(result, target)
    response = to_check_response(filtered, project_root)
    # Successful checks can be silent. Include them only when the stage ran.
    ran = set(response.tools_run)
    if response.passed and not is_test_module_path(source_files[0].module_path):
        if adapters.get("dead_code_analyzer") is not None:
            ran.add("dead_code")
        if config.module_health.enabled:
            ran.add("module_health")
    if response.level_achieved >= 2:
        ran.add("mypy")
    response = replace(response, tools_run=tuple(sorted(ran)))
    return _remember(response)


@icontract.require(lambda response: isinstance(response, CheckResponse), "record a completed check")
@icontract.ensure(lambda: len(_STATE.contracts) <= 256, "bound the session history")
def _remember(response: CheckResponse) -> dict[str, object]:
    """Retain the original failing contract across rechecks, including unrelated edits."""
    _STATE.last_check = response
    for issue in response.findings:
        if issue.contract_fingerprint and issue.status == "failed":
            key = (_absolute_path(issue.file), issue.function, issue.rule_id)
            _STATE.contracts.setdefault(key, issue.contract_fingerprint)
            if len(_STATE.contracts) > 256:
                _STATE.contracts.pop(next(iter(_STATE.contracts)))
    return response_to_dict(response)


@icontract.require(lambda response: isinstance(response, dict), "a scoped check result is required")
@icontract.ensure(lambda result: result in ("fixed", "contract_changed", "indeterminate"), "report the repair status")
def _repair_status(
    path: str, function: str, rule: str | None, original: str | None, response: dict[str, object],
) -> str:
    """Require positive evidence from the same contract before declaring a repair."""
    evidence = response.get("evidence")
    if not isinstance(evidence, (list, tuple)):
        return "indeterminate" if original else "fixed"
    matched = False
    for item in evidence:
        if not isinstance(item, dict) or item.get("level") not in (4, 5) or item.get("status") != "passed":
            continue
        name = str(item.get("function"))
        if function not in (name, name.rsplit(".", 1)[-1]) or _absolute_path(str(item.get("file"))) != path:
            continue
        stage = str(item["level"]) + "."
        if rule and not rule.startswith(stage):
            continue
        keys = [k for k in _STATE.contracts if k[:2] == (path, name)
                and (k[2] == rule if rule else k[2].startswith(stage))]
        previous = {original} if original else {_STATE.contracts[k] for k in keys}
        if previous:
            current = item.get("contract_fingerprint")
            if not current:
                return "indeterminate"
            if previous != {current}:
                return "contract_changed"
            matched = True
            for key in keys:
                _STATE.contracts.pop(key, None)
    if not matched and (original or (rule or "").startswith(("4.", "5."))):
        return "indeterminate"
    return "fixed"


# ---------------------------------------------------------------------------
# Tool: serenecode_verify_fixed
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda function: isinstance(function, str) and len(function) > 0,
    "function must be a non-empty string",
)
@icontract.require(
    lambda finding_substring: isinstance(finding_substring, str) and len(finding_substring) > 0,
    "finding_substring must be a non-empty string",
)
@icontract.require(
    lambda level: isinstance(level, int),
    "level must be an int",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "fixed" in result,
    "result must contain a 'fixed' bool flag",
)
def tool_verify_fixed(
    path: str,
    function: str,
    finding_substring: str,
    level: int = 1,
    rule_id: str | None = None,
    contract_fingerprint: str | None = None,
) -> dict[str, object]:
    """Re-run the verification on one function and report whether a finding is gone.

    Args:
        path: Path to the source file.
        function: Function name to re-check.
        finding_substring: A substring of the original finding's `message`
            that uniquely identifies it (e.g. "missing @icontract.ensure").
        rule_id: Stable ID from the original finding. When supplied, require
            the corresponding stage and match the rule even if its text changed.
        contract_fingerprint: Original fingerprint for Level 4 or 5 findings.
            Pass this across sessions. Changed expectations require review.
        level: Verification level (1-6).

    Returns:
        A dict with keys:
            - fixed: bool — True only if verification passed and the finding is absent
            - status: remaining, fixed, indeterminate or contract_changed
            - remaining_findings: findings matching the rule ID, or the message if no ID was given
            - all_findings: full CheckResponse for the function
    """
    response_dict = tool_check_function(path=path, function=function, level=level)
    findings = response_dict.get("findings", [])
    valid_findings = isinstance(findings, list)
    if not isinstance(findings, list):
        findings = []
    needle = finding_substring.lower()
    remaining = [
        f for f in findings
        if isinstance(f, dict) and (
            f.get("rule_id") == rule_id if rule_id else
            isinstance(f.get("message"), str) and needle in f["message"].lower()
        )
    ]
    tools_run = response_dict.get("tools_run")
    stage, _, backend = (rule_id or "").partition(".")
    ran = not rule_id or (
        stage in {str(n) for n in range(1, level + 1)}
        and isinstance(tools_run, (list, tuple)) and backend.split(".")[0] in tools_run
    )
    status = "remaining" if remaining else "indeterminate"
    if valid_findings and ran and response_dict.get("passed") is True and not remaining:
        status = _repair_status(_absolute_path(path), function, rule_id, contract_fingerprint, response_dict)
    return {
        "fixed": status == "fixed",
        "status": status,
        "remaining_findings": remaining,
        "all_findings": response_dict,
    }


# ---------------------------------------------------------------------------
# Tool: serenecode_suggest_contracts
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda function: isinstance(function, str) and len(function) > 0,
    "function must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "suggestions" in result,
    "result must contain a 'suggestions' list",
)
def tool_suggest_contracts(path: str, function: str) -> dict[str, object]:
    """Suggest icontract decorators for a function.

    Runs the structural checker on the file and surfaces the
    `missing @icontract.require` / `missing @icontract.ensure` finding
    suggestions for the named function. The suggestions are produced by
    the existing structural checker, so contract recommendations stay
    consistent between the CLI and the MCP server.

    Args:
        path: Path to the source file.
        function: Function name.

    Returns:
        A dict with `function`, `path`, and `suggestions` (list of strings).
    """
    abs_file = _absolute_path(path)
    config, source_files, _ = _build_pipeline_for_file(abs_file)
    sf = source_files[0]
    result = check_structural(sf.source, config, sf.module_path, sf.file_path)
    suggestions: list[str] = []
    for r in result.results:
        if r.function != function:
            continue
        for d in r.details:
            if d.suggestion and "icontract" in d.message.lower():
                suggestions.append(d.suggestion)
    return {
        "path": abs_file,
        "function": function,
        "suggestions": suggestions,
    }


# ---------------------------------------------------------------------------
# Tool: serenecode_uncovered
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "findings" in result,
    "result must contain a findings list",
)
def tool_dead_code(path: str = ".") -> dict[str, object]:
    """Return structured likely dead-code findings for a path.

    Args:
        path: Directory or file path to analyze. Defaults to the configured project root or the current directory.

    Returns:
        A dict with:
            - `path`: absolute analyzed path
            - `status`: "ok", "unavailable", or "no_python_files"
            - `findings`: list of structured dead-code findings
    """
    abs_path = _absolute_path(path)
    reader = LocalFileReader()
    project_root = _resolve_root(abs_path)
    files = [
        file_path
        for file_path in reader.list_python_files(abs_path)
        if not is_test_file_path(file_path, project_root)
    ]
    if not files:
        return {
            "path": abs_path,
            "status": "no_python_files",
            "findings": [],
        }

    try:
        from serenecode.adapters.vulture_adapter import VultureDeadCodeAnalyzer
    except ImportError as exc:
        return {
            "path": abs_path,
            "status": "unavailable",
            "message": str(exc),
            "findings": [],
        }

    analyzer = VultureDeadCodeAnalyzer()
    findings = analyzer.analyze_paths(tuple(files))
    return {
        "path": abs_path,
        "status": "ok",
        "findings": [
            {
                "symbol_name": finding.symbol_name,
                "file": finding.file_path,
                "line": finding.line,
                "symbol_type": finding.symbol_type,
                "confidence": finding.confidence,
                "message": finding.message,
                "guidance": (
                    "Ask the user whether this code should be removed or "
                    "allowlisted before changing it."
                ),
            }
            for finding in findings
        ],
    }


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda function: isinstance(function, str) and len(function) > 0,
    "function must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "passed" in result,
    "result must be a JSON-friendly CheckResponse dict",
)
def tool_uncovered(path: str, function: str) -> dict[str, object]:
    """Report Level 3 coverage findings for a single function.

    Requires the server to have been started with --allow-code-execution.

    Args:
        path: Path to the source file.
        function: Function name.

    Returns:
        A JSON-friendly CheckResponse-shaped dict scoped to the function.
    """
    return tool_check_function(path=path, function=function, level=3)


# ---------------------------------------------------------------------------
# Tool: serenecode_suggest_test
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.require(
    lambda function: isinstance(function, str) and len(function) > 0,
    "function must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "suggestions" in result,
    "result must contain a 'suggestions' list",
)
def tool_suggest_test(path: str, function: str) -> dict[str, object]:
    """Return any test scaffold suggestion the coverage adapter generated.

    Runs Level 3 on the function and surfaces the `Detail.suggestion`
    field, which the coverage adapter populates with a runnable test
    scaffold for uncovered paths.

    Args:
        path: Path to the source file.
        function: Function name.

    Returns:
        A dict with `function`, `path`, and `suggestions` (list of strings).
    """
    response_dict = tool_check_function(path=path, function=function, level=3)
    findings = response_dict.get("findings", [])
    suggestions: list[str] = []
    if isinstance(findings, list):
        for f in findings:
            if isinstance(f, dict):
                s = f.get("suggestion")
                if isinstance(s, str) and s:
                    suggestions.append(s)
    return {
        "path": _absolute_path(path),
        "function": function,
        "suggestions": suggestions,
    }


# ---------------------------------------------------------------------------
# Tool: serenecode_module_health
# ---------------------------------------------------------------------------


@icontract.require(
    lambda path: isinstance(path, str) and len(path) > 0,
    "path must be a non-empty string",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "file" in result,
    "result must be a dict with a 'file' key",
)
def tool_module_health(path: str) -> dict[str, object]:
    """Return module health metrics for a single file without running verification.

    Use proactively before and after editing to monitor whether changes
    improve or degrade module structure. No --allow-code-execution needed.

    Implements: REQ-033, REQ-034, INT-004

    Args:
        path: Path to the Python source file.

    Returns:
        A dict with metrics, per-metric status, and split suggestions.
    """
    import ast as _ast

    from serenecode.core.module_health import count_non_receiver_params, suggest_split_points

    abs_path = _absolute_path(path)
    reader = LocalFileReader()
    # silent-except: file read errors should return a structured error, not crash the tool
    try:
        source = reader.read_file(abs_path)
    except Exception as exc:
        return {"file": abs_path, "error": f"Cannot read file: {exc}"}

    config = _load_config(abs_path)
    mh = config.module_health
    line_count = len(source.splitlines())

    # silent-except: syntax errors should return a structured error with partial metrics
    try:
        tree = _ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        return {"file": abs_path, "error": f"Syntax error: {exc}", "metrics": {"line_count": line_count}}

    metrics = _collect_health_metrics(tree, count_non_receiver_params)
    split_suggestions = suggest_split_points(source) if line_count > mh.file_length_warn else []

    return _format_health_response(abs_path, line_count, metrics, mh, split_suggestions)


@icontract.require(
    lambda tree: isinstance(tree, ast.Module),
    "tree must be a parsed ast.Module",
)
@icontract.require(
    lambda count_params: callable(count_params),
    "count_params must be a callable",
)
@icontract.ensure(
    lambda result: isinstance(result, dict)
    and "function_count" in result
    and "largest_function" in result,
    "result must be a metrics dict with function_count and largest_function",
)
def _collect_health_metrics(
    tree: ast.Module,
    count_params: Callable[[ast.FunctionDef | ast.AsyncFunctionDef], int],
) -> dict[str, object]:
    """Walk AST and collect function/class metrics."""
    import ast as _ast

    largest_func: dict[str, object] = {"name": "", "lines": 0, "line": 0}
    max_params: dict[str, object] = {"name": "", "count": 0, "line": 0}
    function_count = 0
    class_count = 0
    largest_class: dict[str, object] = {"name": "", "method_count": 0, "line": 0}

    # Loop invariant: metrics reflect nodes walked so far
    for node in _ast.iter_child_nodes(tree):
        func_nodes: list[_ast.FunctionDef | _ast.AsyncFunctionDef] = []
        if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
            func_nodes.append(node)
        elif isinstance(node, _ast.ClassDef):
            class_count += 1
            methods = [c for c in node.body if isinstance(c, (_ast.FunctionDef, _ast.AsyncFunctionDef))]
            if len(methods) > largest_class["method_count"]:  # type: ignore[operator]
                largest_class = {"name": node.name, "method_count": len(methods), "line": node.lineno}
            func_nodes.extend(methods)

        for func in func_nodes:
            function_count += 1
            if func.end_lineno is not None:
                length = func.end_lineno - func.lineno + 1
                if length > largest_func["lines"]:  # type: ignore[operator]
                    largest_func = {"name": func.name, "lines": length, "line": func.lineno}
            pc = count_params(func)
            if pc > max_params["count"]:  # type: ignore[operator]
                max_params = {"name": func.name, "count": pc, "line": func.lineno}

    return {
        "function_count": function_count, "class_count": class_count,
        "largest_function": largest_func, "max_parameters": max_params,
        "largest_class": largest_class,
    }


@icontract.require(
    lambda abs_path: isinstance(abs_path, str) and len(abs_path) > 0,
    "abs_path must be a non-empty string",
)
@icontract.require(
    lambda line_count: isinstance(line_count, int) and line_count >= 0,
    "line_count must be a non-negative int",
)
@icontract.require(
    lambda metrics: isinstance(metrics, dict) and "largest_function" in metrics,
    "metrics must be a dict produced by _collect_health_metrics",
)
@icontract.require(lambda mh: mh is not None, "mh config must be provided")
@icontract.require(
    lambda split_suggestions: isinstance(split_suggestions, list),
    "split_suggestions must be a list",
)
@icontract.ensure(
    lambda result: isinstance(result, dict) and "file" in result and "status" in result,
    "result must be a response dict with file and status keys",
)
def _format_health_response(
    abs_path: str, line_count: int, metrics: dict[str, object],
    mh: ModuleHealthConfig, split_suggestions: list[str],
) -> dict[str, object]:
    """Build the tool_module_health response dict."""
    def _status(value: int, warn: int, error: int) -> str:
        if value > error:
            return "error"
        if value > warn:
            return "warning"
        return "ok"

    return {
        "file": abs_path,
        "metrics": {"line_count": line_count, **metrics},
        "status": {
            "file_length": _status(line_count, mh.file_length_warn, mh.file_length_error),
            "function_length": _status(
                metrics["largest_function"]["lines"],  # type: ignore[index]
                mh.function_length_warn, mh.function_length_error,
            ),
            "parameter_count": _status(
                metrics["max_parameters"]["count"],  # type: ignore[index]
                mh.parameter_count_warn, mh.parameter_count_error,
            ),
            "class_method_count": _status(
                metrics["largest_class"]["method_count"],  # type: ignore[index]
                mh.class_method_count_warn, mh.class_method_count_error,
            ),
        },
        "split_suggestions": split_suggestions,
    }
