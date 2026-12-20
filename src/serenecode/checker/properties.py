"""Property-based testing checker for Serenecode (Level 4).

This module implements Level 4 verification: it transforms results from
property-based testing backends into structured CheckResult objects.
The actual test execution is delegated to adapters.

This is a core module — no I/O operations are permitted. Test results
are received as structured data, not generated here.
"""

from __future__ import annotations

import icontract

from serenecode.models import (
    CheckResult,
    CheckStatus,
    Detail,
    FunctionResult,
    VerificationLevel,
    make_check_result,
)
from serenecode.ports.property_tester import PropertyFinding


@icontract.require(
    lambda findings: isinstance(findings, list),
    "findings must be a list",
)
@icontract.ensure(
    lambda findings, result: len(result.results) == len(findings) + sum(f.weak_postcondition for f in findings),
    "retain every finding and any associated advisory",
)
def transform_property_results(
    findings: list[PropertyFinding],
    file_path: str,
    duration_seconds: float,
) -> CheckResult:
    """Transform property-based testing findings into a CheckResult.

    Maps each PropertyFinding to a FunctionResult with appropriate
    status and detail information including counterexamples.

    Args:
        findings: List of property findings from a testing adapter.
        file_path: Source file path for reporting.
        duration_seconds: How long the testing took.

    Returns:
        A CheckResult containing all property testing results.
    """
    func_results: list[FunctionResult] = []

    # Loop invariant: func_results contains transformed results for findings[0..i]
    for finding in findings:
        if not finding.passed:
            status = CheckStatus.FAILED
        elif finding.finding_type == "verified":
            status = CheckStatus.PASSED
        elif finding.finding_type == "excluded":
            status = CheckStatus.EXEMPT
        else:
            status = CheckStatus.SKIPPED

        detail = Detail(
            level=VerificationLevel.PROPERTIES,
            tool="hypothesis",
            finding_type=finding.finding_type,
            message=finding.message,
            examples_completed=finding.examples_completed,
            contract_fingerprint=finding.contract_fingerprint,
            counterexample=finding.counterexample,
            regression_test=finding.regression_test,
            suggestion=None if finding.passed else _suggest_fix(finding),
        )
        func_results.append(FunctionResult(
            function=finding.function_name,
            file=file_path,
            line=finding.line,
            level_requested=4,
            level_achieved=4 if status is CheckStatus.PASSED else 3,
            status=status,
            details=(detail,),
        ))

        if finding.weak_postcondition:
            func_results.append(FunctionResult(
                function=finding.function_name, file=file_path, line=finding.line,
                level_requested=4, level_achieved=4, status=CheckStatus.EXEMPT,
                details=(Detail(
                    level=VerificationLevel.PROPERTIES, tool="hypothesis",
                    finding_type="weak_postcondition",
                    message=(f"'{finding.function_name}' returned different values, but every postcondition "
                             "checks only the result. A constant return could satisfy those checks."),
                    suggestion=("Relate the result to the inputs or register an independent calculation "
                                "in __serenecode_oracles__."),
                    contract_fingerprint=finding.contract_fingerprint,
                ),),
            ))

    return make_check_result(
        tuple(func_results),
        level_requested=4,
        duration_seconds=duration_seconds,
    )


@icontract.require(
    lambda finding: isinstance(finding, PropertyFinding),
    "finding must be a PropertyFinding",
)
@icontract.ensure(
    lambda result: result is None or isinstance(result, str),
    "result must be None or a string",
)
def _suggest_fix(finding: PropertyFinding) -> str | None:
    """Generate a fix suggestion from a property finding.

    Args:
        finding: The property finding to generate a suggestion for.

    Returns:
        A suggestion string, or None if no suggestion can be generated.
    """
    if finding.finding_type == "reference_mismatch":
        return "Compare the implementation with the reference and review the captured expected value."
    if finding.finding_type == "postcondition_violated":
        if finding.counterexample is not None and isinstance(finding.counterexample, dict) and finding.counterexample:
            inputs = ", ".join(f"{k}={v}" for k, v in finding.counterexample.items())
            return (
                f"Postcondition violated with inputs: {inputs}. "
                "To fix: (1) if these inputs are invalid, add a @icontract.require "
                "precondition to exclude them; (2) if these inputs are valid, fix the "
                "implementation so the postcondition holds"
            )
        return (
            "Postcondition violated. Read the function's @icontract.ensure decorators "
            "and fix the implementation to satisfy them, or narrow inputs with @icontract.require"
        )
    elif finding.finding_type == "crash":
        return (
            f"Function crashed with {finding.exception_type}: {finding.exception_message}. "
            "To fix: (1) add a @icontract.require precondition to reject inputs that "
            "cause this crash, or (2) handle the edge case in the implementation"
        )
    return None
