"""Request bodies for connector configuration. Validation errors stay generic."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from deltarag.connectors.models import ProviderName


class CredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str | None = None
    refresh_token: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    app_id: str | None = None
    app_secret: str | None = None
    api_token: str | None = None


class ConnectorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    provider: ProviderName
    enabled: bool = True
    config: dict[str, Any]
    credentials: CredentialInput | None = None
    credential_env: dict[str, str] | None = None
    clear_credentials: bool = False
    admin_publish_ack: bool | None = None


class ConnectorPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=160)
    enabled: bool | None = None
    config: dict[str, Any] | None = None
    credentials: CredentialInput | None = None
    credential_env: dict[str, str] | None = None
    clear_credentials: bool = False
    admin_publish_ack: bool | None = None


class BrowseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cursor: str | None = None
    parent_id: str | None = Field(default=None, min_length=1, max_length=500)
    collection: str | None = Field(default=None, max_length=200)


class DownloadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: str = Field(min_length=1, max_length=500)
    collection: str | None = Field(default=None, max_length=200)
