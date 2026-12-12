"""Write verifiable per-run evidence indexes."""

import json
from hashlib import file_digest
from pathlib import Path


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")


def manifest(output: Path, sources: list[Path]) -> None:
    root = Path(__file__).resolve().parents[1]
    write_json(output / "manifest.json", {
        "algorithm": "SHA-256",
        "files": {str(path.relative_to(output)): digest(path)
                  for path in sorted(output.rglob("*"))
                  if path.is_file() and path != output / "manifest.json"},
        "sources": {str(path.relative_to(root)): digest(path) for path in sources},
    })
