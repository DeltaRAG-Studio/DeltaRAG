"""Provider-owned reader contract for persistent connector settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, Field


class ConnectorReadError(Exception):
    code = "unavailable"


class ConnectorItemMissing(ConnectorReadError):
    code = "missing"


class ConnectorTooLarge(ConnectorReadError):
    code = "too_large"


class ConnectorDenied(ConnectorReadError):
    code = "denied"


class ConnectorInvalid(ConnectorReadError):
    code = "invalid"


class ConnectorNode(BaseModel):
    remote_id: str
    name: str = ""
    kind: Literal["file", "folder"]
    revision: str = ""
    size_bytes: int = 0
    import_self: bool = False


class ConnectorPage(BaseModel):
    items: list[ConnectorNode] = Field(default_factory=list)
    next_cursor: str | None = None


@dataclass(frozen=True)
class ConnectorFile:
    filename: str
    content: bytes
    revision: str


class ConnectorReader(Protocol):
    provider_id: str
    issuer_label: str

    async def list_children(
        self, folder_id: str, cursor: str | None, *, limit: int,
    ) -> ConnectorPage:
        """Return one bounded page. Do not follow a caller-supplied URL."""

    async def stat(self, remote_id: str) -> ConnectorNode | None:
        """Return the current revision, or None when the item is gone."""

    async def read_file(self, remote_id: str, *, max_bytes: int) -> ConnectorFile:
        """Return bounded bytes. Raise ConnectorTooLarge instead of truncating a URL fetch."""


@dataclass(frozen=True)
class ImportableConnector:
    resource_id: str
    provider_id: str
    issuer_label: str
    tenant_id: str
    owner_user_id: str
    reader: ConnectorReader
    scope_type: str
