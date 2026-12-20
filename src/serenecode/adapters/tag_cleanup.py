"""Preview or rename duplicated module index headings while preserving symbol tags."""

from __future__ import annotations

import ast
import difflib
import os
from pathlib import Path
import re
import stat
import tempfile

import icontract

from serenecode.checker.spec_traceability import (
    _IMPLEMENTS_PATTERN, _SPEC_ITEM_PATTERN, _VERIFIES_PATTERN,
    extract_implementations, extract_verifications,
)

_KINDS = (
    (_IMPLEMENTS_PATTERN, extract_implementations, "Implementation index:"),
    (_VERIFIES_PATTERN, extract_verifications, "Test index:"),
)


@icontract.require(lambda doc: isinstance(doc, str), "a module docstring is required")
@icontract.ensure(lambda doc, result: result.count("\n") == doc.count("\n"), "keep headings on their lines")
def _rename(doc: str, source: str) -> str:
    """Limit automatic edits to complete headings on otherwise empty lines."""
    for pattern, extract, replacement in _KINDS:
        if not pattern.search(doc):
            continue
        known = {ref for _, ref, _ in extract(source)}
        for match in reversed(list(pattern.finditer(doc))):
            if not set(_SPEC_ITEM_PATTERN.findall(match[0])) <= known:
                continue
            start = match.start()
            before = doc[doc.rfind("\n", 0, start) + 1:start]
            after = doc[match.end():].split("\n", 1)[0]
            if before.strip() or after.strip():
                continue
            doc = doc[:start] + replacement + doc[doc.index(":", start) + 1:]
    return doc


@icontract.require(lambda source: isinstance(source, str), "a Python source string is required")
@icontract.ensure(lambda source, result: result.count("\n") == source.count("\n"), "preserve line numbers")
def rename_duplicate_tags(source: str) -> str:
    """Edit only a plain module docstring. Skip unusual literal forms and invalid syntax.

    Implements: REQ-082
    """
    if "Implements:" not in source and "Verifies:" not in source:
        return source
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return source
    doc = ast.get_docstring(tree, clean=False)
    if not doc:
        return source
    updated = _rename(doc, source)
    if updated == doc:
        return source
    first = tree.body[0]
    literal = ast.get_source_segment(source, first)
    if not literal or literal.count(doc) != 1:
        return source
    start = sum(len(line) for line in source.splitlines(keepends=True)[:first.lineno - 1])
    if not source.startswith(literal, start):
        return source
    return source[:start] + literal.replace(doc, updated, 1) + source[start + len(literal):]


@icontract.require(lambda path: isinstance(path, Path), "a source path is required")
@icontract.ensure(lambda result: isinstance(result, str), "the preview is a unified diff")
def tidy_file(path: Path, apply: bool) -> str:
    """Write only on request, preserving permissions, newline style and UTF-8 bytes."""
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        return ""
    data = path.read_bytes()
    if re.search(rb"\r(?!\n)|(?<!\r)\n", data) and b"\r" in data:
        return ""
    try:
        source = data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return ""
    updated = rename_duplicate_tags(source)
    if source == updated:
        return ""
    if apply:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temp = Path(out.name)
        try:
            temp.write_bytes(updated.encode().replace(b"\n", b"\r\n" if b"\r\n" in data else b"\n"))
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
            if path.is_symlink() or path.read_bytes() != data:
                raise OSError(f"File changed during cleanup of {path}")
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return "".join(difflib.unified_diff(source.splitlines(True), updated.splitlines(True), str(path), str(path)))
