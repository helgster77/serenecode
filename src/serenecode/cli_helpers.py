"""CLI helper functions extracted from cli.py.

This module contains private helper functions used by the CLI commands.
As a composition-root helper / adapter layer, it is exempt from full
contract requirements (no-invariant: stateless helper module).
"""

from __future__ import annotations

import os
from typing import Callable

import click
import icontract

from serenecode.adapters import BackendTimeouts, wire_adapters
from serenecode.adapters.local_fs import LocalFileReader
from serenecode.config import SerenecodeConfig
from serenecode.core.pipeline import SourceFile
from serenecode.contracts.predicates import (
    is_non_empty_string,
    is_positive_int,
    is_valid_exit_code,
    is_valid_verification_level,
)
from serenecode.models import CheckResult, ExitCode
from serenecode.ports.coverage_analyzer import CoverageAnalyzer
from serenecode.ports.dead_code_analyzer import DeadCodeAnalyzer
from serenecode.ports.property_tester import PropertyTester
from serenecode.ports.symbolic_checker import SymbolicChecker
from serenecode.ports.type_checker import TypeChecker
from serenecode.source_discovery import (
    determine_context_root,
    discover_narrative_spec_paths,
    find_spec_md,
)

_TRUST_REQUIRED_MESSAGE = (
    "Levels 3-6 import and execute project modules. "
    "Only run on trusted code with allow_code_execution=True / --allow-code-execution."
)

_SPEC_TRACEABILITY_HINT = (
    "If requirements live in another file (e.g. *_SPEC.md, PRD.md), convert it per "
    "\"Preparing a SereneCode-Ready Spec\" in SERENECODE.md and write SPEC.md with "
    "REQ/INT identifiers and a **Source:** line. SPEC.md is auto-discovered; --spec PATH selects another structured spec."
)


@icontract.require(
    lambda module_search_root: is_non_empty_string(module_search_root),
    "module_search_root must be a non-empty string",
)
@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.require(
    lambda spec_explicit_path: spec_explicit_path is None or is_non_empty_string(
        spec_explicit_path,
    ),
    "spec_explicit_path must be None or a non-empty string",
)
@icontract.ensure(lambda result: result is None, "hint helpers return None")
def _echo_spec_traceability_hints(
    module_search_root: str,
    reader: LocalFileReader,
    *,
    spec_explicit_path: str | None,
) -> None:
    """Print guidance when SPEC.md is missing or unreadable."""
    click.echo(_SPEC_TRACEABILITY_HINT, err=True)
    if spec_explicit_path is not None:
        return
    root = determine_context_root(module_search_root)
    candidates = discover_narrative_spec_paths(root)
    if candidates:
        click.echo("Source-like files in project root:", err=True)
        for candidate in candidates:
            click.echo(f"  {candidate}", err=True)


@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.ensure(lambda result: result is None, "doctor status printer returns None")
def _print_spec_status_for_doctor(reader: LocalFileReader) -> None:
    """Summarize SPEC.md vs narrative files for ``serenecode doctor``."""
    click.echo("Spec status (project root):")
    root = determine_context_root(".")
    spec_path = find_spec_md(".", reader)
    if spec_path:
        click.echo(f"  SPEC.md (traceability): {os.path.abspath(spec_path)}")
    else:
        click.echo("  SPEC.md (traceability): not found")
    narrative = discover_narrative_spec_paths(root)
    if narrative:
        click.echo("  Narrative / source-like files at root:")
        for p in narrative:
            click.echo(f"    {p}")
    else:
        click.echo("  Narrative / source-like files at root: none detected")
    click.echo("")


@icontract.require(lambda name: isinstance(name, str) and len(name) > 0, "name must be non-empty")
@icontract.require(lambda fallback: isinstance(fallback, int) and fallback >= 1, "fallback must be >= 1")
@icontract.ensure(lambda result: isinstance(result, int) and result >= 1, "result must be a positive int")
def _env_int_or(name: str, fallback: int) -> int:
    """Use integer from environment when set, otherwise ``fallback`` (e.g. CLI value)."""
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return fallback
    try:
        return max(1, int(str(raw).strip()))
    except ValueError:
        return fallback


@icontract.ensure(
    lambda result: isinstance(result, bool),
    "result must be a boolean",
)
def _mcp_extra_installed() -> bool:
    """Return True if the optional `mcp` package is importable.

    Used by `serenecode init` to decide whether to print the
    `pip install 'serenecode[mcp]'` line in the post-init MCP
    setup snippet, or skip it because the user already has it.
    """
    # silent-except: probing for an optional dependency; absence is the answer, not an error
    try:
        import mcp.server.fastmcp  # noqa: F401  pragma: no cover
    except ImportError:
        return False
    return True


@icontract.ensure(lambda result: result is None, "diagnostics print without returning a value")
def _print_backend_status() -> None:
    """Report verification dependencies in the interpreter used by child processes."""
    import importlib.util
    import sys

    click.echo(f"Verification interpreter: {sys.executable}")
    packages = (
        ("mypy", "mypy"), ("coverage", "coverage"), ("pytest", "pytest"),
        ("pytest_cov", "pytest-cov"), ("hypothesis", "hypothesis"),
        ("crosshair", "crosshair-tool"), ("vulture", "vulture"),
    )
    missing: list[str] = []
    # Loop invariant: missing lists unavailable dependencies examined so far.
    for module, package in packages:
        available = importlib.util.find_spec(module) is not None
        click.echo(f"  {'OK' if available else 'NOT FOUND'}: {package}")
        if not available:
            missing.append(package)
    if missing:
        click.echo(f"  Install with this interpreter: python -m pip install {' '.join(missing)}")
    click.echo("")


@icontract.require(
    lambda echo: callable(echo),
    "echo must be a callable that accepts one string",
)
@icontract.ensure(lambda result: result is None, "snippet printer returns None")
def _print_mcp_setup_snippet(echo: Callable[[str], None]) -> None:
    """Print the post-init MCP server setup instructions to the user.

    Detects whether the `mcp` extra is already installed and adapts
    the snippet (install + register, or register only).
    """
    echo("")
    echo("MCP server setup")
    echo("----------------")
    echo("Your AI assistant can verify code mid-edit by calling Serenecode")
    echo("tools through MCP, instead of waiting for `serenecode check` at")
    echo("the end. Recommended for any project where an AI is doing the work.")
    echo("")
    if not _mcp_extra_installed():
        echo("  1. Install the optional `mcp` extra:")
        echo("       # If you installed serenecode from PyPI:")
        echo("       pip install 'serenecode[mcp]'")
        echo("       # or: uv add 'serenecode[mcp]'")
        echo("")
        echo("       # If you cloned the repo and are running from source,")
        echo("       # from the serenecode repo root:")
        echo("       uv sync --extra mcp")
        echo("       # or: pip install -e '.[mcp]'")
        echo("")
        echo("       # From a sibling/subproject venv pointing at the source:")
        echo('       pip install -e "/path/to/serenecode[mcp]"')
        echo("       # The whole argument MUST be quoted — `[mcp]` is a shell glob.")
        echo("")
        echo("  2. Register the server with your AI coding tool:")
    else:
        echo("  Register the server with your AI coding tool:")
    echo("       # Claude Code:")
    echo("       claude mcp add serenecode -- uv run serenecode mcp")
    echo("       # For trusted projects, append --allow-code-execution to enable Levels 3-6.")
    echo("")
    echo("       # Cursor / Cline / Continue: see their MCP docs — same `serenecode mcp`")
    echo("       # stdio command works for every MCP-speaking client.")
    echo("")
    echo("Once registered, your assistant can call `serenecode_check_function`")
    echo("after every function it writes. See SERENECODE.md 'MCP Integration'")
    echo("for the full tool catalog and recommended workflow.")


@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.ensure(lambda result: isinstance(result, tuple), "result must be a tuple")
def _collect_test_sources(
    path: str,
    reader: LocalFileReader,
) -> tuple[tuple[str, str], ...]:
    """Collect test file sources for spec traceability scanning."""
    from serenecode.source_discovery import determine_context_root, normalize_search_root
    import os

    project_root = determine_context_root(normalize_search_root(path))
    tests_dir = os.path.join(project_root, "tests")

    if not os.path.isdir(tests_dir):
        return ()

    # silent-except: fallback to empty when test directory is unreadable
    try:
        test_files = reader.list_python_files(tests_dir)
    except Exception:
        return ()

    sources: list[tuple[str, str]] = []
    # Loop invariant: sources contains (path, content) for test_files[0..i]
    for test_file in test_files:
        # silent-except: skip unreadable test files, best-effort collection
        try:
            content = reader.read_file(test_file)
            sources.append((test_file, content))
        except Exception:
            continue
    return tuple(sources)


@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(
    lambda spec_path: spec_path is None or is_non_empty_string(spec_path),
    "spec_path must be None or a non-empty string",
)
@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 2,
    "result must be a (spec_content, test_sources) pair",
)
def _load_spec_inputs(
    path: str,
    spec_path: str | None,
    reader: LocalFileReader,
) -> tuple[str | None, tuple[tuple[str, str], ...]]:
    """Load SPEC.md content and test sources for baseline traceability checks."""
    resolved_spec = spec_path if spec_path is not None else find_spec_md(path, reader)
    if resolved_spec is None:
        return None, ()

    spec_content = reader.read_file(resolved_spec)
    test_sources = _collect_test_sources(path, reader)
    return spec_content, test_sources


@icontract.ensure(
    lambda result: result is None or hasattr(result, "analyze_paths"),
    "result must be None or a dead-code analyzer",
)
def _maybe_make_dead_code_analyzer() -> DeadCodeAnalyzer | None:
    """Construct the dead-code analyzer when its backend is available."""
    try:
        from serenecode.adapters.vulture_adapter import VultureDeadCodeAnalyzer
        return VultureDeadCodeAnalyzer()
    except ImportError:
        from serenecode.adapters.unavailable_dead_code_adapter import UnavailableDeadCodeAnalyzer
        return UnavailableDeadCodeAnalyzer("vulture is not installed")


@icontract.require(
    lambda config_search_root: is_non_empty_string(config_search_root),
    "config_search_root must be a non-empty string",
)
@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.require(
    lambda skip_module_health: isinstance(skip_module_health, bool),
    "skip_module_health must be a bool",
)
@icontract.ensure(
    lambda result: isinstance(result, SerenecodeConfig),
    "result must be a SerenecodeConfig",
)
@icontract.ensure(
    lambda skip_module_health, result: not skip_module_health or not result.module_health.enabled,
    "module health must be disabled when skip_module_health is set",
)
def _load_check_config(
    config_search_root: str,
    reader: LocalFileReader,
    skip_module_health: bool,
) -> SerenecodeConfig:
    """Load SerenecodeConfig from SERENECODE.md or return default."""
    from serenecode.config import parse_serenecode_md, default_config
    from serenecode.source_discovery import find_serenecode_md

    serenecode_md_path = find_serenecode_md(config_search_root, reader)
    if serenecode_md_path:
        config_content = reader.read_file(serenecode_md_path)
        config = parse_serenecode_md(config_content)
    else:
        config = default_config()
        click.echo("Warning: No SERENECODE.md found, using default configuration.", err=True)

    if skip_module_health:
        from dataclasses import replace as _replace
        config = _replace(
            config,
            module_health=_replace(config.module_health, enabled=False),
        )
    return config


@icontract.require(
    lambda level: level is None or is_valid_verification_level(level),
    "level must be between 1 and 6 when provided",
)
@icontract.require(
    lambda structural: isinstance(structural, bool),
    "structural must be a bool",
)
@icontract.require(lambda verify: isinstance(verify, bool), "verify must be a bool")
@icontract.require(lambda config: config is not None, "config must be provided")
@icontract.ensure(
    lambda result: isinstance(result, tuple)
    and len(result) == 2
    and is_valid_verification_level(result[0])
    and result[1] in (1, 3),
    "result must be an (effective_level, start_level) pair of valid levels",
)
@icontract.ensure(
    lambda result: result[1] <= result[0],
    "start_level must not exceed effective_level",
)
def _resolve_effective_level(
    level: int | None,
    structural: bool,
    verify: bool,
    config: SerenecodeConfig,
) -> tuple[int, int]:
    """Determine effective level and start_level from CLI flags.

    Returns:
        (effective_level, start_level)
    """
    if structural:
        return 1, 1

    recommended = config.recommended_level
    if level is not None:
        effective_level = level
        if verify:
            effective_level = max(effective_level, 3)
    else:
        effective_level = recommended
        if verify:
            effective_level = max(effective_level, 3)

    start_level = 3 if verify and not structural else 1
    return effective_level, start_level


@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(
    lambda module_search_root: is_non_empty_string(module_search_root),
    "module_search_root must be a non-empty string",
)
@icontract.require(
    lambda spec_path: spec_path is None or is_non_empty_string(spec_path),
    "spec_path must be None or a non-empty string",
)
@icontract.require(lambda reader: reader is not None, "reader must be provided")
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 4,
    "result must be a (source_files, test_stems, spec_content, test_sources) tuple",
)
@icontract.ensure(
    lambda result: len(result[0]) > 0,
    "result must contain at least one source file (empty discovery exits early)",
)
def _discover_sources_and_spec(
    path: str,
    module_search_root: str,
    spec_path: str | None,
    reader: LocalFileReader,
) -> tuple[tuple[SourceFile, ...], frozenset[str], str | None, tuple[tuple[str, str], ...]]:
    """Discover source files, test stems, and spec content.

    Returns:
        (source_files, test_stems, spec_content, test_sources)

    Raises:
        SystemExit on errors.
    """
    from serenecode.source_discovery import (
        build_source_files,
        determine_context_root,
        discover_narrative_spec_paths,
        discover_test_file_stems,
    )
    from serenecode.core.exceptions import ConfigurationError

    try:
        files = reader.list_python_files(path)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        import sys
        sys.exit(ExitCode.INTERNAL)

    if not files:
        click.echo("No Python files found.")
        import sys
        sys.exit(ExitCode.PASSED)

    try:
        source_files = build_source_files(files, reader, module_search_root)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        import sys
        sys.exit(ExitCode.INTERNAL)

    test_stems = discover_test_file_stems(module_search_root, reader)

    try:
        spec_content, test_sources = _load_spec_inputs(module_search_root, spec_path, reader)
    except ConfigurationError as exc:
        click.echo(f"Error reading spec: {exc}", err=True)
        _echo_spec_traceability_hints(
            module_search_root, reader, spec_explicit_path=spec_path,
        )
        import sys
        sys.exit(ExitCode.INTERNAL)

    if spec_content is None:
        root = determine_context_root(module_search_root)
        if discover_narrative_spec_paths(root):
            click.echo(
                "No SPEC.md found for traceability (searched upward from the search root).",
                err=True,
            )
            _echo_spec_traceability_hints(
                module_search_root, reader, spec_explicit_path=spec_path,
            )

    return source_files, test_stems, spec_content, test_sources


@icontract.require(
    lambda level: is_valid_verification_level(level),
    "level must be between 1 and 6",
)
@icontract.require(
    lambda per_condition_timeout: is_positive_int(per_condition_timeout),
    "per_condition_timeout must be at least 1",
)
@icontract.require(
    lambda per_path_timeout: is_positive_int(per_path_timeout),
    "per_path_timeout must be at least 1",
)
@icontract.require(
    lambda module_timeout: is_positive_int(module_timeout),
    "module_timeout must be at least 1",
)
@icontract.require(
    lambda coverage_timeout: is_positive_int(coverage_timeout),
    "coverage_timeout must be at least 1",
)
@icontract.ensure(
    lambda result: isinstance(result, tuple) and len(result) == 5,
    "result must be a 5-tuple of adapters (each possibly None)",
)
def _wire_adapters(
    level: int,
    per_condition_timeout: int,
    per_path_timeout: int,
    module_timeout: int,
    coverage_timeout: int,
    allow_code_execution: bool = False,
    project_root: str | None = None,
) -> tuple[
    TypeChecker | None,
    CoverageAnalyzer | None,
    PropertyTester | None,
    SymbolicChecker | None,
    DeadCodeAnalyzer | None,
]:
    """Wire up adapters for levels 2-5 and dead code, warning on stderr.

    Thin CLI shim over the shared `serenecode.adapters.wire_adapters`.

    Returns:
        (type_checker, coverage_analyzer, property_tester, symbolic_checker, dead_code_analyzer)
    """
    return wire_adapters(
        level,
        timeouts=BackendTimeouts(per_condition_timeout, per_path_timeout, module_timeout, coverage_timeout),
        project_root=project_root,
        on_unavailable=lambda message: click.echo(f"Warning: {message}", err=True),
        allow_code_execution=allow_code_execution,
    )


@icontract.require(lambda check_result: check_result is not None, "result must be provided")
@icontract.ensure(lambda result: is_valid_exit_code(result), "exit code must be valid")
def _determine_exit_code(check_result: CheckResult) -> int:
    """Determine the CLI exit code from a failed CheckResult.

    Uses the verification level of the first failure to determine
    the appropriate exit code; incomplete results without failures use 10.

    Args:
        check_result: A CheckResult with failures.

    Returns:
        An exit code integer (1-6 or 10).
    """
    from serenecode.models import CheckStatus

    # Find the lowest failing level across all failed results
    min_level = 10  # start above any valid level
    # Loop invariant: min_level is the lowest failure level seen in results[0..i]
    for func_result in check_result.results:
        if func_result.status == CheckStatus.FAILED:
            # Loop invariant: checked details[0..j] for level
            for detail in func_result.details:
                level_val = detail.level.value
                if 1 <= level_val <= 6 and level_val < min_level:
                    min_level = level_val

    if min_level <= 6:
        return min_level

    # No FAILED results found — we're here because of skips or
    # level_achieved < level_requested. Report as internal error
    # rather than a misleading level-specific exit code.
    has_any_failure = any(
        r.status == CheckStatus.FAILED for r in check_result.results
    )
    if not has_any_failure:
        return ExitCode.INTERNAL

    if check_result.level_achieved < check_result.level_requested:
        return min(check_result.level_achieved + 1, ExitCode.COMPOSITIONAL)
    return ExitCode.STRUCTURAL  # default to structural


# ---------------------------------------------------------------------------
# init command: prompt resolution
# ---------------------------------------------------------------------------


_INIT_TEMPLATE_BY_CHOICE = {1: "minimal", 2: "default", 3: "strict"}


@icontract.require(
    lambda spec_choice: spec_choice is None or spec_choice in ("existing", "generate"),
    "spec_choice must be a known spec mode or None",
)
@icontract.require(lambda assume_yes: isinstance(assume_yes, bool), "assume_yes must be a bool")
@icontract.ensure(lambda result: result in ("existing", "generate"), "result must be a spec mode")
def _resolve_init_spec_mode(spec_choice: str | None, assume_yes: bool) -> str:
    """Resolve the spec mode from a flag, or prompt for it.

    Implements: REQ-044
    """
    if spec_choice is not None:
        return spec_choice
    if assume_yes:
        return "generate"

    click.echo("Will you be building this project from a spec?")
    click.echo("")
    click.echo("  [1] I already have requirements in a document (any name)")
    click.echo("      Narrative PRDs and *_SPEC.md are inputs only. You must still")
    click.echo("      produce SPEC.md with REQ/INT identifiers — the auto-discovered")
    click.echo("      traceability spec for SereneCode.")
    click.echo("")
    click.echo("  [2] I'll write the spec with my coding assistant (recommended)")
    click.echo("      Your assistant will help you write SPEC.md with")
    click.echo("      requirement identifiers, then implement from it.")
    click.echo("")
    choice = click.prompt("Choose", type=click.IntRange(1, 2), default=2)
    click.echo("")
    return "existing" if choice == 1 else "generate"


@icontract.require(
    lambda level_choice: level_choice is None or level_choice in ("minimal", "default", "strict"),
    "level_choice must be a known template or None",
)
@icontract.require(lambda assume_yes: isinstance(assume_yes, bool), "assume_yes must be a bool")
@icontract.ensure(
    lambda result: result in ("minimal", "default", "strict"),
    "result must be a template name",
)
def _resolve_init_template(level_choice: str | None, assume_yes: bool) -> str:
    """Resolve the template from a flag, or prompt for it.

    Implements: REQ-044
    """
    if level_choice is not None:
        return level_choice
    if assume_yes:
        return "default"

    click.echo("What verification level would you like?")
    click.echo("")
    click.echo("  [1] Minimal  (Level 2)")
    click.echo("      Contracts and types only. Fast structural checks.")
    click.echo("      Best for: prototypes, scripts, small utilities.")
    click.echo("")
    click.echo("  [2] Default  (Level 4)")
    click.echo("      Contracts + types + test coverage + property testing.")
    click.echo("      Best for: most production projects. (recommended)")
    click.echo("")
    click.echo("  [3] Strict   (Level 6)")
    click.echo("      All of the above + symbolic + compositional verification.")
    click.echo("      Adds bounded symbolic search and architectural checks; not certification.")
    click.echo("")
    choice = click.prompt("Choose", type=click.IntRange(1, 3), default=2)
    click.echo("")
    return _INIT_TEMPLATE_BY_CHOICE[choice]


@icontract.require(
    lambda mcp_flag: mcp_flag is None or isinstance(mcp_flag, bool),
    "mcp_flag must be a bool or None",
)
@icontract.require(lambda assume_yes: isinstance(assume_yes, bool), "assume_yes must be a bool")
@icontract.ensure(lambda result: isinstance(result, bool), "result must be a bool")
def _resolve_init_mcp_setup(mcp_flag: bool | None, assume_yes: bool) -> bool:
    """Resolve whether to print MCP setup from a flag, or prompt for it.

    Implements: REQ-044
    """
    if mcp_flag is not None:
        return mcp_flag
    if assume_yes:
        return True

    click.echo("Set up the Serenecode MCP server for your AI coding assistant?")
    click.echo("")
    click.echo("  The MCP server lets your assistant call Serenecode tools while")
    click.echo("  it writes code — verifying contracts, running tests, and catching")
    click.echo("  findings inside its edit loop instead of waiting until the end.")
    click.echo("  Works with Claude Code, Cursor, Cline, Continue, and any other")
    click.echo("  MCP client. Highly recommended for AI-driven development.")
    click.echo("")
    confirmed = click.confirm("Set up MCP?", default=True)
    click.echo("")
    return confirmed


@icontract.require(lambda assume_yes: isinstance(assume_yes, bool), "assume_yes must be a bool")
@icontract.require(lambda interactive: isinstance(interactive, bool), "interactive must be a bool")
@icontract.ensure(lambda result: result is None or callable(result), "result must be a callback or None")
def _init_confirm_callback(
    assume_yes: bool,
    interactive: bool,
) -> Callable[[str], bool] | None:
    """Build the overwrite-confirmation callback for `serenecode init`.

    Implements: REQ-044

    With `--yes`, overwrites are confirmed without asking. When every prompt
    was answered by a flag there is nobody to ask, so an existing file is
    left alone and the reason is printed rather than prompting into a pipe.
    """
    if assume_yes:
        return None
    if interactive:
        return lambda message: click.confirm(message, default=True)

    def decline(message: str) -> bool:
        click.echo(f"{message} no — pass --yes to overwrite.")
        return False

    return decline
