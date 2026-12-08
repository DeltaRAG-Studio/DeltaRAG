"""Provider failures that never carry credentials, URLs, or response bodies."""

from __future__ import annotations


class ProviderFailure(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind
