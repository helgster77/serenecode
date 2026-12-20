"""Vulture-backed dead-code analyzer adapter.

This adapter integrates the third-party Vulture static analyzer and
projects its findings into Serenecode's dead-code analyzer port.

This module is an adapter layer — it performs file I/O and depends on
an external library.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import tokenize

import icontract

from serenecode.core.incremental import _MAX_CHARS
from serenecode.ports.dead_code_analyzer import DeadCodeAnalyzer, DeadCodeFinding

try:
    from vulture import Vulture  # type: ignore[import-untyped]
    from vulture.utils import get_modules  # type: ignore[import-untyped]
except ImportError as exc:  # pragma: no cover - import-time dependency gate
    raise ImportError(
        "The 'vulture' package is not installed. Install with: "
        "uv add vulture or pip install vulture",
    ) from exc


# no-invariant: stateless adapter over the Vulture library
class VultureDeadCodeAnalyzer(DeadCodeAnalyzer):
    """Dead-code analyzer backed by the Vulture library."""

    @icontract.require(
        lambda paths: isinstance(paths, tuple) and len(paths) > 0,
        "paths must be a non-empty tuple",
    )
    @icontract.require(
        lambda min_confidence: isinstance(min_confidence, int) and 0 <= min_confidence <= 100,
        "min_confidence must be between 0 and 100",
    )
    @icontract.ensure(
        lambda result: isinstance(result, list),
        "result must be a list",
    )
    def analyze_paths(
        self,
        paths: tuple[str, ...],
        min_confidence: int = 60,
    ) -> list[DeadCodeFinding]:
        """Recompute name usage across this inventory on every check.

        Implements: REQ-074
        """
        used: set[str] = set()
        candidates: list[DeadCodeFinding] = []
        for path in get_modules([Path(p) for p in paths]):
            with tokenize.open(path) as stream:
                source = stream.read()
            scan = _cached_scan if len(source) <= _MAX_CHARS else _scan
            names, local = scan(str(path), source)
            used.update(names)
            candidates.extend(local)

        # Vulture filters definitions by name. Unreachable statements are
        # independent of name usage, even for a matching name.
        return sorted(
            (item for item in candidates if item.confidence >= min_confidence and
             (item.symbol_type == "unreachable_code" or item.symbol_name not in used)),
            key=lambda item: (item.file_path.lower(), item.line),
        )


@icontract.require(lambda path: bool(path), "each scan needs a filename")
@icontract.ensure(lambda result: isinstance(result[0], frozenset), "name uses must be immutable")
def _scan(path: str, source: str) -> tuple[frozenset[str], tuple[DeadCodeFinding, ...]]:
    """Collect immutable local candidates and uses, including imported whitelists."""
    analyzer = Vulture()
    analyzer.scan(source, filename=path)
    # Apply the same import whitelists as a normal scavenge without rereading the file.
    analyzer.scavenge([])
    lines = source.splitlines()
    findings = []
    for item in analyzer.get_unused_code():
        line = item.first_lineno
        if any("allow-unused:" in text for text in lines[max(0, line - 2):line]):
            continue
        findings.append(DeadCodeFinding(
            symbol_name=item.name, file_path=str(item.filename), line=line,
            symbol_type=item.typ, confidence=item.confidence, message=item.message,
        ))
    return frozenset(analyzer.used_names), tuple(findings)


_cached_scan = lru_cache(maxsize=256)(_scan)
