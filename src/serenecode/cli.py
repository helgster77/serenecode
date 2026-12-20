"""CLI entry point for Serenecode.

This module is the composition root for the command-line interface.
It wires adapters to ports and delegates to core logic. As a thin
adapter layer, it is exempt from full contract requirements but
must have type annotations and pass mypy.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import click
import icontract

from serenecode.adapters import project_output_on_stderr
from serenecode.adapters.change_scope import select_changes
from serenecode.adapters.local_fs import LocalFileReader, LocalFileWriter
from serenecode.config import parse_serenecode_md
from serenecode.contracts.predicates import (
    is_non_empty_string,
    is_positive_int,
    is_valid_verification_level,
)
from serenecode.core.pipeline import run_pipeline
from serenecode.init import initialize_project
from serenecode.models import CheckResult, ExitCode
from serenecode.reporter import format_html, format_human, format_json
from serenecode.adapters.traceability_context import discover_traceability_sources
from serenecode.source_discovery import (
    build_source_files,
    discover_test_file_stems,
    find_serenecode_md,
)

from serenecode.cli_helpers import (
    _print_backend_status,
    _TRUST_REQUIRED_MESSAGE,
    _determine_exit_code,
    _echo_spec_traceability_hints,
    _env_int_or,
    _load_spec_inputs,
    _maybe_make_dead_code_analyzer,
    _mcp_extra_installed,
    _print_mcp_setup_snippet,
    _print_spec_status_for_doctor,
    _wire_adapters,
    _load_check_config,
    _resolve_effective_level,
    _discover_sources_and_spec,
    _init_confirm_callback,
    _resolve_init_mcp_setup,
    _resolve_init_spec_mode,
    _resolve_init_template,
)


@click.group()
@icontract.ensure(lambda result: result is None, "CLI entrypoint returns None")
def main() -> None:
    """SereneCode checks Python code against types, tests, contracts and a structured spec."""


@main.command("tidy-tags")
@click.argument("path", default=".", type=click.Path(exists=True, path_type=Path))
@click.option("--apply", is_flag=True, help="Write the previewed heading changes.")
@icontract.require(lambda path: isinstance(path, Path), "an input path is required")
@icontract.ensure(lambda result: result is None, "the command prints the diff")
def tidy_tags(path: Path, apply: bool) -> None:
    """Preview duplicate module heading renames without importing project code."""
    from serenecode.adapters.tag_cleanup import tidy_file

    count = 0
    for name in LocalFileReader().list_python_files(str(path)):
        try:
            diff = tidy_file(Path(name), apply)
        except OSError as exc:
            raise click.ClickException(str(exc)) from exc
        if diff:
            click.echo(diff, nl=False)
            count += 1
    click.echo(f"{count} files {'updated' if apply else 'eligible for --apply'}")


@main.command()
@click.argument("path", default=".")
@click.option(
    "--level",
    "level_choice",
    type=click.Choice(["minimal", "default", "strict"]),
    default=None,
    help="Template to install, skipping the verification-level prompt.",
)
@click.option(
    "--spec",
    "spec_choice",
    type=click.Choice(["existing", "generate"]),
    default=None,
    help=(
        "Whether requirements already exist ('existing') or will be written "
        "with a coding assistant ('generate'), skipping the spec prompt."
    ),
)
@click.option(
    "--mcp/--no-mcp",
    "mcp_flag",
    default=None,
    help="Print (or omit) the MCP setup snippet, skipping the MCP prompt.",
)
@click.option(
    "--yes",
    "-y",
    "assume_yes",
    is_flag=True,
    default=False,
    help=(
        "Answer every remaining prompt with its recommended default and "
        "replace SERENECODE.md and add a missing SereneCode section to CLAUDE.md."
    ),
)
@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def init(
    path: str,
    level_choice: str | None,
    spec_choice: str | None,
    mcp_flag: bool | None,
    assume_yes: bool,
) -> None:
    """Initialize a Serenecode project.

    Implements: REQ-044

    Runs unattended when every answer is supplied by a flag, or when --yes
    selects the recommended default for the answers that are missing.
    """
    interactive = not assume_yes and (
        spec_choice is None or level_choice is None or mcp_flag is None
    )
    if interactive:
        click.echo("")
        click.echo("Welcome to Serenecode!")
        click.echo("")

    spec_mode = _resolve_init_spec_mode(spec_choice, assume_yes)
    template = _resolve_init_template(level_choice, assume_yes)
    setup_mcp = _resolve_init_mcp_setup(mcp_flag, assume_yes)

    if interactive:
        # Final notice before writing files. Existing SERENECODE.md / CLAUDE.md
        # are protected by the confirm_callback inside initialize_project — this
        # text is informational, not a separate confirmation step.
        click.echo("Note: your choices will be written to SERENECODE.md and become the")
        click.echo("contract between you, your coding assistant, and the verification")
        click.echo("tool. Revise conventions deliberately and rerun checks when they change.")
        click.echo("")

    result = initialize_project(
        directory=path,
        template=template,
        file_reader=LocalFileReader(),
        file_writer=LocalFileWriter(),
        confirm_callback=_init_confirm_callback(assume_yes, interactive),
        spec_mode=spec_mode,
    )

    click.echo("")
    if result.serenecode_md_created:
        click.echo(f"Created SERENECODE.md ({template} template)")
    if result.claude_md_created:
        click.echo("Created CLAUDE.md with Serenecode directive")
    if result.claude_md_updated:
        click.echo("Updated CLAUDE.md with Serenecode directive")

    click.echo("")
    click.echo("Ready. Review SERENECODE.md with your coding assistant.")
    click.echo("Replace any placeholder requirements and run `serenecode spec SPEC.md`.")
    click.echo("Tip: run `serenecode doctor` to confirm the MCP optional install and")
    click.echo("      registration commands if you use an AI client with MCP.")
    if spec_mode == "existing":
        click.echo("")
        click.echo("Place narrative requirements in the project (or link them from SPEC.md).")
        click.echo("Use REQ and INT identifiers in the structured SPEC.md.")

    if setup_mcp:
        _print_mcp_setup_snippet(click.echo)


@main.command()
@click.argument("spec_file", type=click.Path(exists=True))
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["human", "json"]),
    default="human",
    help="Output format",
)
@icontract.require(lambda spec_file: is_non_empty_string(spec_file), "spec_file must be a non-empty string")
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def spec(spec_file: str, output_format: str) -> None:
    """Validate a SPEC.md file for SereneCode readiness.

    Checks that the spec has well-formed REQ-xxx and INT-xxx identifiers,
    no duplicates, no gaps, descriptions on all headings, and valid
    integration-point structure. Run this before starting implementation.
    """
    reader = LocalFileReader()
    try:
        content = reader.read_file(spec_file)
    except Exception as exc:
        click.echo(f"Error reading {spec_file}: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)

    from serenecode.checker.spec_traceability import validate_spec

    result = validate_spec(content)

    if output_format == "json":
        click.echo(format_json(result))
    else:
        click.echo(format_human(result))

    if result.passed:
        sys.exit(ExitCode.PASSED)
    else:
        sys.exit(ExitCode.STRUCTURAL)


# allow-unused: Click command registered via @main.command()
@main.command()
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def doctor() -> None:
    """Show MCP and optional-dependency setup hints (install + IDE registration)."""
    click.echo("")
    click.echo("Serenecode doctor")
    click.echo("-----------------")
    click.echo("")
    _print_backend_status()
    if _mcp_extra_installed():
        click.echo("OK: MCP Python package is available (`mcp` import succeeds).")
    else:
        click.echo("NOT FOUND: MCP extra is not installed (or not mcp>=1.2,<2) — AI tools cannot load the server.")
        click.echo("  Install one of:")
        click.echo("    uv add 'serenecode[mcp]'")
        click.echo("    pip install 'serenecode[mcp]'")
        click.echo("    # from a Serenecode git clone: uv sync --extra mcp")
    click.echo("")
    click.echo("Register the stdio server once in your IDE (examples):")
    click.echo("  claude mcp add serenecode -- uv run serenecode mcp")
    click.echo("  # For trusted projects, append --allow-code-execution to enable Levels 3-6.")
    click.echo("  # Cursor / VS Code: Settings → MCP → add the same command.")
    click.echo("")
    click.echo("Workflow: prefer MCP tools (especially serenecode_check_function) while")
    click.echo("editing; use `serenecode check` in CI or for full-tree batch runs.")
    click.echo("")
    reader = LocalFileReader()
    _print_spec_status_for_doctor(reader)


# allow-unused: Click command registered via @main.command()
@main.command()
@click.option(
    "--allow-code-execution",
    is_flag=True,
    help="Permit Levels 3-6 tools (which import and execute project modules)",
)
@click.option(
    "--project-root",
    "project_root",
    type=click.Path(file_okay=False, dir_okay=True),
    default=None,
    help="Default project root used when a tool call doesn't include a path",
)
@icontract.require(
    lambda allow_code_execution: isinstance(allow_code_execution, bool),
    "allow_code_execution must be a bool",
)
@icontract.require(
    lambda project_root: project_root is None or isinstance(project_root, str),
    "project_root must be None or a string",
)
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def mcp(allow_code_execution: bool, project_root: str | None) -> None:
    """Boot the Serenecode MCP server over stdio.

    Implements: REQ-067

    Exposes the verification pipeline as MCP tools an AI agent can call
    mid-edit. Register with Claude Code via:

        claude mcp add serenecode -- uv run serenecode mcp

    Tool paths and ``--project-root`` are not sandboxed: the client can
    point verification at any directory the user can read. With
    ``--allow-code-execution``, Levels 3-6 run project code like a local
    ``pytest``/import (see docs/SECURITY.md). Without that flag the server
    stays read-only for those levels.
    """
    try:
        from serenecode.mcp.server import run_stdio_server
    except ImportError as exc:
        click.echo(
            "Error: the MCP server is unavailable — the 'mcp' optional dependency is "
            "missing or is not a supported version (>=1.2,<2).\n"
            "Install with: uv add 'mcp>=1.2,<2' or pip install 'serenecode[mcp]'\n"
            f"Underlying error: {exc}",
            err=True,
        )
        sys.exit(ExitCode.INTERNAL)
    run_stdio_server(
        project_root=project_root,
        allow_code_execution=allow_code_execution,
    )


@main.command()
@click.argument("path", default=".")
@click.option("--level", type=click.IntRange(1, 6), default=None, help="Verification level (1-6, default: from config template)")
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["human", "json"]),
    default="human",
    help="Output format",
)
@click.option("--changed", multiple=True, metavar="FILE",
              help="Focus on a changed project-relative file and its importers. Repeat for more files.")
@click.option("--write-regressions", type=click.Path(file_okay=False, path_type=Path),
              help="Save replayable Level 4 and 5 failures as new pytest files in this directory.")
@click.option("--structural", is_flag=True, help="Run only structural check (Level 1)")
@click.option("--verify", is_flag=True, help="Start at Level 3 and run through the selected depth (at least 3)")
@click.option("--per-condition-timeout", type=int, default=30, show_default=True, help="Timeout in seconds per condition for symbolic verification (Level 5)")
@click.option("--per-path-timeout", type=int, default=10, show_default=True, help="Timeout in seconds per execution path for symbolic verification (Level 5)")
@click.option("--module-timeout", type=int, default=300, show_default=True, help="Timeout in seconds per module for symbolic verification (Level 5)")
@click.option("--coverage-timeout", type=int, default=600, show_default=True, help="Timeout in seconds for the L3 coverage subprocess (whole pytest run, cached per project within this request)")
@click.option("--workers", type=int, default=4, show_default=True, help="Number of parallel workers for symbolic verification (Level 5); SERENECODE_MAX_WORKERS overrides when set")
@click.option("--spec", "spec_path", default=None, help="Path to SPEC.md for traceability checking")
@click.option(
    "--project-root",
    "project_root",
    type=click.Path(file_okay=False, dir_okay=True, path_type=str),
    default=None,
    help=(
        "Repository root for module paths, SERENECODE.md lookup, and spec discovery. "
        "Defaults to PATH. Use when PATH is a subfolder but the project root is elsewhere."
    ),
)
@click.option(
    "--skip-module-health",
    is_flag=True,
    help="Skip module health checks (file length, function length, parameter count, class size).",
)
@click.option(
    "--fail-on-advisory",
    is_flag=True,
    help="Exit 11 if advisories remain, including weak postconditions.",
)
@click.option(
    "--allow-code-execution",
    is_flag=True,
    help=(
        "Allow Levels 3-6 to import and execute project code in-process (same trust as "
        "running pytest or `python -m` on the project). Not a sandbox — see docs/SECURITY.md."
    ),
)
@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(
    lambda level: level is None or is_valid_verification_level(level),
    "level must be between 1 and 6 when provided",
)
@icontract.require(
    lambda output_format: output_format in {"human", "json"},
    "output_format must be human or json",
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
@icontract.require(
    lambda workers: is_positive_int(workers),
    "workers must be at least 1",
)
@icontract.require(
    lambda project_root: project_root is None or isinstance(project_root, str),
    "project_root must be None or a string",
)
@icontract.require(
    lambda skip_module_health: isinstance(skip_module_health, bool),
    "skip_module_health must be a bool",
)
@icontract.require(
    lambda fail_on_advisory: isinstance(fail_on_advisory, bool),
    "fail_on_advisory must be a bool",
)
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def check(  # allow-many-params: Click requires one parameter per CLI flag
    path: str,
    level: int | None,
    output_format: str,
    changed: tuple[str, ...],
    write_regressions: Path | None,
    structural: bool,
    verify: bool,
    per_condition_timeout: int,
    per_path_timeout: int,
    module_timeout: int,
    coverage_timeout: int,
    workers: int,
    spec_path: str | None,
    project_root: str | None,
    skip_module_health: bool,
    fail_on_advisory: bool,
    allow_code_execution: bool,
) -> None:
    """Run verification checks on Python source files.

    Implements: REQ-031, REQ-032, REQ-043, INT-003
    """
    wall_start = time.monotonic()
    reader = LocalFileReader()

    workers = min(_env_int_or("SERENECODE_MAX_WORKERS", workers), 32)
    coverage_timeout = _env_int_or("SERENECODE_COVERAGE_TIMEOUT", coverage_timeout)
    config_search_root = project_root if project_root is not None else path

    config = _load_check_config(config_search_root, reader, skip_module_health)

    effective_level, start_level = _resolve_effective_level(
        level, structural, verify, config,
    )
    level = effective_level

    if level >= 3 and not allow_code_execution:
        click.echo(f"Error: {_TRUST_REQUIRED_MESSAGE}", err=True)
        sys.exit(ExitCode.INTERNAL)
    if write_regressions is not None and level < 4:
        raise click.UsageError("--write-regressions requires Level 4 or higher")

    module_search_root = project_root if project_root is not None else path
    source_files, test_stems, spec_content, test_sources = _discover_sources_and_spec(
        path, module_search_root, spec_path, reader,
    )

    scope = None
    requested_sources = source_files
    if changed:
        source_files, scope = select_changes(
            source_files, changed, source_files[0].context_root or module_search_root, level, reader,
        )
    (type_checker, coverage_analyzer, property_tester,
     symbolic_checker, dead_code_analyzer) = _wire_adapters(
        level, per_condition_timeout, per_path_timeout,
        module_timeout, coverage_timeout, allow_code_execution,
        project_root=source_files[0].context_root,
    )

    with project_output_on_stderr():
        final_result = run_pipeline(
            source_files=source_files,
            level=level,
            start_level=start_level,
            config=config,
            type_checker=type_checker,
            coverage_analyzer=coverage_analyzer,
            property_tester=property_tester,
            symbolic_checker=symbolic_checker,
            dead_code_analyzer=dead_code_analyzer,
            progress=lambda msg: click.echo(msg, err=True),
            max_workers=workers,
            known_test_stems=test_stems,
            spec_content=spec_content,
            test_sources=test_sources,
            dead_code_sources=requested_sources if changed else None,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
        )

    if write_regressions is not None:
        _save_regressions(final_result, write_regressions)
    _output_and_exit(final_result, output_format, wall_start, fail_on_advisory, scope)


@icontract.require(lambda directory: isinstance(directory, Path), "a destination path is required")
@icontract.ensure(lambda result: result is None, "writing regressions returns no verification result")
def _save_regressions(check: CheckResult, directory: Path) -> None:
    """Write reproducible failures only on request. Never replace an existing test."""
    from hashlib import sha256

    for finding in check.results:
        for detail in finding.details:
            source = detail.regression_test
            if not source:
                continue
            key = sha256(source.encode()).hexdigest()[:16]
            path = directory / f"test_serenecode_{key}.py"
            try:
                directory.mkdir(parents=True, exist_ok=True)
                with path.open("x", encoding="utf-8") as stream:
                    stream.write(source)
            except FileExistsError:
                click.echo(f"Kept existing file {path}", err=True)
            except OSError as exc:
                raise click.ClickException(f"Cannot save regression in {directory}. {exc}") from exc
            else:
                click.echo(f"Saved regression for {finding.function} in {path}", err=True)


@icontract.require(
    lambda final_result: final_result is not None,
    "final_result must be provided",
)
@icontract.require(
    lambda output_format: output_format in {"human", "json"},
    "output_format must be human or json",
)
@icontract.require(
    lambda wall_start: isinstance(wall_start, (int, float)),
    "wall_start must be a monotonic timestamp",
)
@icontract.require(
    lambda fail_on_advisory: isinstance(fail_on_advisory, bool),
    "fail_on_advisory must be a bool",
)
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def _output_and_exit(
    final_result: CheckResult,
    output_format: str,
    wall_start: float,
    fail_on_advisory: bool,
    scope: dict[str, object] | None = None,
) -> None:
    """Format output, print wall time, and exit with appropriate code."""
    if output_format == "json":
        output = format_json(final_result)
        if scope:
            output = json.dumps({**json.loads(output), "scope": scope}, indent=2)
        click.echo(output)
    else:
        if scope:
            click.echo(f"Verification scope is {scope['mode']}. {scope['reason']}.")
            click.echo(f"Selected files {scope['selected_files']}")
            click.echo(f"Related tests {scope['affected_tests']}")
            click.echo(f"Spec references {scope['references']}")
        click.echo(format_human(final_result))

    wall_elapsed = time.monotonic() - wall_start
    minutes, seconds = divmod(wall_elapsed, 60)
    if minutes >= 1:
        click.echo(f"Total wall time: {int(minutes)}m {seconds:.1f}s", err=True)
    else:
        click.echo(f"Total wall time: {seconds:.1f}s", err=True)

    if not final_result.passed:
        exit_code = _determine_exit_code(final_result)
        sys.exit(exit_code)

    if fail_on_advisory and final_result.summary.advisory_count > 0:
        click.echo(
            f"Exiting: {final_result.summary.advisory_count} advisory(ies) remain "
            "(--fail-on-advisory).",
            err=True,
        )
        sys.exit(ExitCode.ADVISORY)

    sys.exit(ExitCode.PASSED)


@main.command()
@click.argument("path", default=".")
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["human", "json"]),
    default="human",
    help="Output format",
)
@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(
    lambda output_format: output_format in {"human", "json"},
    "output_format must be human or json",
)
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def status(path: str, output_format: str) -> None:
    """Show verification status of the codebase."""
    reader = LocalFileReader()

    # Load config
    serenecode_md_path = find_serenecode_md(path, reader)
    if serenecode_md_path:
        config_content = reader.read_file(serenecode_md_path)
        config = parse_serenecode_md(config_content)
    else:
        from serenecode.config import default_config
        config = default_config()

    # List and check files
    try:
        files = reader.list_python_files(path)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)

    if not files:
        click.echo("No Python files found.")
        return

    try:
        source_files = build_source_files(files, reader, path)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)
    test_stems = discover_test_file_stems(path, reader)
    try:
        spec_content, test_sources = _load_spec_inputs(path, None, reader)
    except Exception as exc:
        click.echo(f"Error reading spec: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)
    with project_output_on_stderr():
        result = run_pipeline(
            source_files, level=1, start_level=1, config=config,
            known_test_stems=test_stems,
            dead_code_analyzer=_maybe_make_dead_code_analyzer(),
            spec_content=spec_content,
            test_sources=test_sources,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
        )

    if output_format == "json":
        click.echo(format_json(result))
    else:
        click.echo(format_human(result))


# allow-unused: Click command registered via @main.command()
@main.command()
@click.argument("path", default=".")
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["human", "json", "html"]),
    default="human",
    help="Report format",
)
@click.option("--output", "output_file", default=None, help="Write report to file")
@click.option(
    "--allow-code-execution",
    is_flag=True,
    help="Allow deep reports to import and execute project modules",
)
@icontract.require(lambda path: is_non_empty_string(path), "path must be a non-empty string")
@icontract.require(
    lambda output_format: output_format in {"human", "json", "html"},
    "output_format must be human, json, or html",
)
@icontract.require(
    lambda output_file: output_file is None or is_non_empty_string(output_file),
    "output_file must be a non-empty string when provided",
)
@icontract.ensure(lambda result: result is None, "CLI commands return None")
def report(
    path: str,
    output_format: str,
    output_file: str | None,
    allow_code_execution: bool,
) -> None:
    """Generate a verification report for the entire project."""
    reader = LocalFileReader()
    config = _load_check_config(path, reader, skip_module_health=False)

    try:
        files = reader.list_python_files(path)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)

    if not files:
        click.echo("No Python files found.")
        return

    try:
        source_files = build_source_files(files, reader, path)
    except Exception as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)

    level = config.recommended_level
    if level >= 3 and not allow_code_execution:
        click.echo(f"Error: {_TRUST_REQUIRED_MESSAGE}", err=True)
        sys.exit(ExitCode.INTERNAL)

    (type_checker, coverage_analyzer, property_tester,
     symbolic_checker, dead_code_analyzer) = _wire_adapters(
        level, 30, 10, 300, 600, allow_code_execution, project_root=source_files[0].context_root,
    )

    test_stems = discover_test_file_stems(path, reader)
    try:
        spec_content, test_sources = _load_spec_inputs(path, None, reader)
    except Exception as exc:
        click.echo(f"Error reading spec: {exc}", err=True)
        sys.exit(ExitCode.INTERNAL)

    with project_output_on_stderr():
        final_result = run_pipeline(
            source_files, level=level, start_level=1, config=config,
            type_checker=type_checker, coverage_analyzer=coverage_analyzer,
            property_tester=property_tester, symbolic_checker=symbolic_checker,
            dead_code_analyzer=dead_code_analyzer,
            known_test_stems=test_stems,
            spec_content=spec_content, test_sources=test_sources,
            traceability_sources=(
                discover_traceability_sources(source_files, reader) if spec_content is not None else None
            ),
        )

    if output_format == "json":
        formatted = format_json(final_result)
    elif output_format == "html":
        formatted = format_html(final_result)
    else:
        formatted = format_human(final_result)

    if output_file:
        writer = LocalFileWriter()
        writer.write_file(output_file, formatted)
        click.echo(f"Report written to {output_file}")
    else:
        click.echo(formatted)
