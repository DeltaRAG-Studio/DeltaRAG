"""Typed connector fields. Unknown keys and fetch URLs are rejected."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from deltarag.connectors.paths import (
    require_git_ref,
    require_guid,
    require_sharepoint_host,
    require_site,
    safe_docs_path,
)

ProviderName = Literal[
    "github",
    "google_drive",
    "microsoft_graph",
    "notion",
    "feishu",
    "confluence",
]
ENV_FIELDS: dict[str, frozenset[str]] = {
    "token": frozenset(
        {
            "GITHUB_TOKEN",
            "GOOGLE_ACCESS_TOKEN",
            "GRAPH_ACCESS_TOKEN",
            "NOTION_TOKEN",
        }
    ),
    "refresh_token": frozenset({"GOOGLE_REFRESH_TOKEN", "GRAPH_REFRESH_TOKEN"}),
    "client_id": frozenset({"GOOGLE_CLIENT_ID", "GRAPH_CLIENT_ID"}),
    "client_secret": frozenset({"GOOGLE_CLIENT_SECRET", "GRAPH_CLIENT_SECRET"}),
    "app_id": frozenset({"FEISHU_APP_ID", "LARK_APP_ID"}),
    "app_secret": frozenset({"FEISHU_APP_SECRET", "LARK_APP_SECRET"}),
    "api_token": frozenset({"CONFLUENCE_API_TOKEN"}),
}
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_DRIVE = re.compile(r"[A-Za-z0-9_-]{10,200}")
_GRAPH = re.compile(r"[A-Za-z0-9!._-]{1,200}")
_TOKEN = re.compile(r"[A-Za-z0-9]{1,200}")
_PAGE = re.compile(r"[0-9]{1,18}")
_EMAIL = re.compile(r"[^@:\s]{1,64}@[^@:\s]{1,190}")


def _exact(pattern: re.Pattern[str], value: str) -> str:
    if not pattern.fullmatch(value):
        raise ValueError("Connector configuration is invalid.")
    return value


class GitHubConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: str
    repo: str
    ref: str
    docs_path: str = ""
    allow_repo_root: bool = False

    @field_validator("owner", "repo")
    @classmethod
    def names(cls, value: str) -> str:
        return _exact(_NAME, value)

    @field_validator("ref")
    @classmethod
    def git_ref(cls, value: str) -> str:
        return require_git_ref(value)

    @field_validator("docs_path")
    @classmethod
    def docs(cls, value: str) -> str:
        return safe_docs_path(value)

    @model_validator(mode="after")
    def root_gate(self) -> GitHubConfig:
        if not self.docs_path and not self.allow_repo_root:
            raise ValueError("Connector configuration is invalid.")
        return self


class GoogleDriveConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_id: str

    @field_validator("folder_id")
    @classmethod
    def folder(cls, value: str) -> str:
        return _exact(_DRIVE, value)


class GraphConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drive_id: str
    account_host: str
    directory_id: str = ""
    folder_id: str = "root"

    @field_validator("drive_id", "folder_id")
    @classmethod
    def ids(cls, value: str) -> str:
        return _exact(_GRAPH, value)

    @field_validator("account_host")
    @classmethod
    def host(cls, value: str) -> str:
        return require_sharepoint_host(value)

    @field_validator("directory_id")
    @classmethod
    def directory(cls, value: str) -> str:
        return require_guid(value) if value else ""


class NotionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root_page_id: str

    @field_validator("root_page_id")
    @classmethod
    def page(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", value):
            raise ValueError("Connector configuration is invalid.")
        return value


class FeishuConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: Literal["feishu", "lark"] = "feishu"
    folder_token: str

    @field_validator("folder_token")
    @classmethod
    def folder(cls, value: str) -> str:
        return _exact(_TOKEN, value)


class ConfluenceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site: str
    root_page_id: str
    email: str

    @field_validator("site")
    @classmethod
    def site_name(cls, value: str) -> str:
        return require_site(value)

    @field_validator("root_page_id")
    @classmethod
    def page(cls, value: str) -> str:
        return _exact(_PAGE, value)

    @field_validator("email")
    @classmethod
    def mail(cls, value: str) -> str:
        return _exact(_EMAIL, value)


CONFIGS: dict[str, type[BaseModel]] = {
    "github": GitHubConfig,
    "google_drive": GoogleDriveConfig,
    "microsoft_graph": GraphConfig,
    "notion": NotionConfig,
    "feishu": FeishuConfig,
    "confluence": ConfluenceConfig,
}


def parse_config(provider: str, raw: Any) -> dict[str, Any]:
    model = CONFIGS.get(provider)
    if model is None or not isinstance(raw, dict):
        raise ValueError("Connector configuration is invalid.")
    try:
        return model.model_validate(raw).model_dump()
    except ValueError:
        raise ValueError("Connector configuration is invalid.") from None


def parse_env(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > len(ENV_FIELDS):
        raise ValueError("Connector credentials are invalid.")
    parsed: dict[str, str] = {}
    for key, name in raw.items():
        allowed = ENV_FIELDS.get(str(key))
        if allowed is None or not isinstance(name, str) or name not in allowed:
            raise ValueError("Connector credentials are invalid.")
        parsed[str(key)] = name
    return parsed


def parse_credentials(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or set(raw) - set(ENV_FIELDS):
        raise ValueError("Connector credentials are invalid.")
    parsed: dict[str, str] = {}
    for key, value in raw.items():
        if value is None or value == "":
            continue
        if not isinstance(value, str) or len(value) > 4000 or any(ord(ch) < 32 for ch in value):
            raise ValueError("Connector credentials are invalid.")
        parsed[str(key)] = value
    return parsed
