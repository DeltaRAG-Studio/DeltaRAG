"""Byte sizes of the files a release attaches. Extras are not separate wheels."""

from __future__ import annotations

from pathlib import Path


def package_size_notes(directory: Path) -> str:
    lines = [
        f"- `{path.name}`: {path.stat().st_size} bytes"
        for path in sorted(directory.iterdir())
        if path.is_file() and (path.suffix == ".whl" or path.name.endswith(".tar.gz"))
    ]
    if not lines:
        return ""
    return "## Package size\n\n" + "\n".join(lines)
