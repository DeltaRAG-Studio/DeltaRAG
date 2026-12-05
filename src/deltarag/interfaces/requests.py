from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from deltarag.auth import RoleType
from deltarag.models import (
    FusionMode,
    SearchLatencyMode,
    SearchTemporalMode,
)


class ToggleEnabledRequest(BaseModel):
    enabled: bool


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=6, max_length=128)
    tenant_name: str = ""


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = True


class CreateTenantRequest(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    plan: str = "team"


class UpdateTenantRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    plan: str | None = None


class SwitchTenantRequest(BaseModel):
    tenant_id: str = Field(min_length=1)


class UpdateProfileRequest(BaseModel):
    username: str | None = Field(default=None, min_length=2, max_length=48)
    bio: str | None = Field(default=None, max_length=280)
    title: str | None = Field(default=None, max_length=64)
    avatar_color: str | None = Field(default=None, max_length=16)
    avatar_url: str | None = Field(default=None, max_length=300)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)
    revoke_other_sessions: bool = False


class AdminCreateUserRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=6, max_length=128)
    role: RoleType = "member"
    tenant_ids: list[str] = Field(default_factory=list)
    tenant_roles: dict[str, RoleType] = Field(default_factory=dict)


class AdminUpdateUserRequest(BaseModel):
    role: RoleType | None = None
    is_active: bool | None = None
    tenant_id: str | None = None
    tenant_ids: list[str] | None = None
    tenant_roles: dict[str, RoleType] | None = None


class AdminPolicyUpdateRequest(BaseModel):
    allow_open_signup: bool | None = None
    default_signup_role: str | None = None
    min_password_length: int | None = None
    session_ttl_hours: int | None = None
    allowed_email_domains: list[str] | None = None
    allow_workspace_creation: bool | None = None


_INVALID_COLLECTION_CHARS_RE = re.compile(r"[/\\?#%\x00-\x1f\x7f]")


class UpdateCollectionRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: object) -> object:
        if value is None:
            return None
        return CreateCollectionRequest._validate_name(value)


class CreateCollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64, strict=True)
    description: str = ""

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Collection name cannot be empty.")
        if cleaned in {".", ".."} or _INVALID_COLLECTION_CHARS_RE.search(cleaned):
            raise ValueError(
                "Collection name cannot contain '/', '\\', '?', '#', '%', control characters, or be '.' / '..'."
            )
        return cleaned


class UpsertTextRequest(BaseModel):
    external_id: str = Field(min_length=1)
    title: str | None = None
    content: str = Field(min_length=1)
    source_format: str = "md"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    async_embed: bool = False


class SearchRequest(BaseModel):
    query: str = ""
    temporal_mode: SearchTemporalMode = "latest"
    latency_mode: SearchLatencyMode = "accurate"
    fusion_mode: FusionMode = "rrf"
    tree_boost_enabled: bool = True
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    top_k: int = Field(default=5, ge=1, le=30)


class CreateConversationRequest(BaseModel):
    collection_name: str = "default"
    title: str = "New Chat"
    model: str = ""


class UpdateConversationRequest(BaseModel):
    title: str | None = None
    model: str | None = None
    collection_name: str | None = None
