"""Directory-sync bindings. A bound document is written back to its vault file."""

from __future__ import annotations

import json
import os
from pathlib import Path

from deltarag.config import DeltaRAGConfig


class CommitPendingError(RuntimeError):
    """The vault file was replaced and the version commit did not finish."""


def manifest_path(cfg: DeltaRAGConfig, collection: str) -> Path:
    root = Path(cfg.storage.sqlite_path).expanduser().resolve().parent
    return root / "sync" / f"{collection}.json"


def bound_target(cfg: DeltaRAGConfig, collection: str, external_id: str) -> Path | None:
    """Return the vault file for a bound document, or None when it is not bound."""
    path = manifest_path(cfg, collection)
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("The sync manifest could not be read.") from exc
    files = loaded.get("files") if isinstance(loaded, dict) else None
    if not isinstance(files, dict) or external_id not in files:
        return None
    root = Path(str(loaded.get("root") or "")).expanduser()
    relative = Path(external_id)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("The bound path leaves the sync directory.")
    if not root.is_dir():
        raise ValueError("The sync directory is missing.")
    cursor = root.resolve()
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("The bound path is a symbolic link.")
    if not cursor.is_relative_to(root.resolve()):
        raise ValueError("The bound path leaves the sync directory.")
    if cursor.exists() and not cursor.is_file():
        raise ValueError("The bound path is not a file.")
    return cursor


def replace_text(path: Path, content: str) -> None:
    """Replace a bound file after the temporary copy is flushed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.deltarag-tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
