"""Stable CLI exit codes. Human output and --json share the same code names."""

from __future__ import annotations

EXIT_CODES = {
    "invalid_argument": 1,
    "not_found": 2,
    "conflict": 3,
    "unauthorized": 4,
    "forbidden": 5,
    "unavailable": 6,
    "partial": 7,
    "incompatible": 8,
}


class CliError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.exit_code = EXIT_CODES[code]
        self.message = message
        super().__init__(message)
