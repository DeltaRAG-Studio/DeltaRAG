"""HTTP calls made by the CLI.

Cloudflare rejects the default Python client name. Every request identifies
itself as deltarag-cli so the token exchange reaches the API.
"""

from __future__ import annotations

import urllib.request

from deltarag import __version__

USER_AGENT = f"deltarag-cli/{__version__}"


def build_request(
    url: str,
    *,
    data: bytes | None = None,
    method: str | None = None,
    headers: dict[str, str] | None = None,
) -> urllib.request.Request:
    merged = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        merged.update(headers)
    return urllib.request.Request(url, data=data, method=method, headers=merged)
