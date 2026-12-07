"""Create a consistent snapshot of a Lite or Demo SQLite database."""

from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def backup(source: Path, destination: Path) -> None:
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
        with closing(sqlite3.connect(destination)) as writer:
            reader.backup(writer)
            if writer.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("The backup database failed its integrity check.")


if __name__ == "__main__":
    backup(Path(sys.argv[1]), Path(sys.argv[2]))
