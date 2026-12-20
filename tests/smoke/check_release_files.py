"""Check the actual PyPI archives locally without extracting files or logging secrets."""

from __future__ import annotations

import re
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath


_PRIVATE_NAMES = {".env", ".pypirc", ".netrc", "credentials.json", "id_rsa", "id_ed25519"}
_PRIVATE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_SECRET = re.compile(
    rb"pypi-[A-Za-z0-9_-]{32,}"
    rb"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]{30,}"
)


def check_member(name: str, data: bytes) -> None:
    """Fail without including the matched bytes or a sensitive filename in logs."""
    parts = PurePosixPath(name.lower()).parts
    if any(part in _PRIVATE_NAMES or part.startswith(".env.") or part.endswith(_PRIVATE_SUFFIXES)
           for part in parts):
        raise SystemExit("Private file in release archive. Stop publication.")
    if _SECRET.search(name.encode()) or _SECRET.search(data):
        raise SystemExit("Possible credential in release archive. Stop publication.")


def main(directory: Path) -> None:
    """Check one wheel and one source archive from a fresh build directory."""
    wheels = list(directory.glob("*.whl"))
    sources = list(directory.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        raise SystemExit("Expected one wheel and one source archive.")
    with zipfile.ZipFile(wheels[0]) as wheel:
        for member in wheel.infolist():
            check_member(member.filename, wheel.read(member))
    with tarfile.open(sources[0], "r:gz") as source:
        for entry in source:
            if entry.isdir():
                continue
            if not entry.isfile():
                raise SystemExit("Unexpected link or special file in source archive.")
            stream = source.extractfile(entry)
            if stream is None:
                raise SystemExit("Cannot read source archive member.")
            with stream:
                check_member(entry.name, stream.read())
    print("Checked both archives for private files and common credential patterns.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
