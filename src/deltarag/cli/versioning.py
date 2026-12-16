"""Compare the installed package with the service it is talking to.

The CLI does not keep a second version. Both sides use ``deltarag.__version__``.
Writes require the same major.minor. A newer or older minor is refused unless
the user passes ``--allow-version-skew``.
"""

from __future__ import annotations

import re

from deltarag import __version__
from deltarag.cli.errors import CliError

_VERSION = re.compile(r"v?(?P<major>\d+)\.(?P<minor>\d+)(?:\.(?P<patch>\d+))?")


def parse_version(value: str) -> tuple[int, int] | None:
    match = _VERSION.fullmatch((value or "").strip())
    if match is None:
        head = _VERSION.match((value or "").strip())
        if head is None or head.end() == 0:
            return None
        if (value or "").strip()[head.end():head.end() + 1] not in {"", "-", "+"}:
            return None
        match = head
    return int(match.group("major")), int(match.group("minor"))


def versions_compatible(client: str, server: str) -> bool:
    """True when a read against this server is safe for this package."""
    left = parse_version(client)
    right = parse_version(server)
    if left is None or right is None:
        return False
    return left[0] == right[0] and right[1] >= left[1]


def assert_write_compatible(server_version: str, *, allow_skew: bool) -> None:
    if allow_skew:
        return
    client = parse_version(__version__)
    server = parse_version(server_version)
    if client is None or server is None:
        raise CliError(
            "incompatible",
            f"The server version {server_version or '(empty)'} cannot be compared with {__version__}.",
        )
    if client != server:
        raise CliError(
            "incompatible",
            f"This package is {__version__} and the server is {server_version}. "
            "Pass --allow-version-skew to write anyway.",
        )
