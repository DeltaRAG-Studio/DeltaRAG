from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from deltarag.auth import RoleType
from deltarag.interfaces.ingest_limit import MAX_DOCUMENT_TEXT_CHARS
from deltarag.models import (
    FusionMode,
    PublicationStatus,
    SearchLatencyMode,
    SearchTemporalMode,
)
from deltarag.models import (
    RoutedSearchRequest as RoutedSearchFields,
)


class ToggleEnabledRequest(BaseModel):
    enabled: bool


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    username: str = Field(min_length=2, max_length=48)
    password: str = Field(min_length=6, max_length=128)
    tenant_name: str = ""
    invite_token: str = ""
    join_token: str = ""
    accept_terms: bool = False
    terms_version: str = Field(default="", max_length=40)


class MergedLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = True
    username: str = Field(default="", max_length=48)
    tenant_name: str = ""
    invite_token: str = ""
    join_token: str = ""
    accept_terms: bool = False
    terms_version: str = Field(default="", max_length=40)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=8, max_length=256)


class ResendVerificationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=120)


class PasskeyVerifyRequest(BaseModel):
    id: str = Field(min_length=8, max_length=512)
    response: dict[str, str]
    name: str = "Passkey"


class WorkspaceInviteRequest(BaseModel):
    email: str = ""
    username: str = ""
    role: str = "member"


class JoinLinkCreateRequest(BaseModel):
    role: str = "member"
    expires_in_days: int = Field(default=7, ge=1, le=30)
    max_uses: int = Field(default=1, ge=1, le=100)


class JoinLinkRedeemRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)


class CollectionAccessRequest(BaseModel):
    mode: str = "inherit"
    grants: dict[str, str] = Field(default_factory=dict)


class IdentityConfigUpdate(BaseModel):
    public_base_url: str | None = None
    oauth: dict[str, Any] = Field(default_factory=dict)
    smtp: dict[str, Any] = Field(default_factory=dict)


class SmtpTestDraft(BaseModel):
    enabled: bool | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    clear_password: bool = False
    from_address: str | None = None
    from_name: str | None = None
    security: str | None = None


class SmtpTestRequest(BaseModel):
    to: str = ""
    smtp: SmtpTestDraft | None = None


class PasswordResetSendRequest(BaseModel):
    account: str = Field(min_length=1, max_length=120)


class PasswordResetConfirmRequest(BaseModel):
    account: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=6, max_length=6)
    new_password: str = ""


class InviteRespondRequest(BaseModel):
    invite_id: str = Field(min_length=4, max_length=40)
    reason: str = Field(default="", max_length=280)


class ImChannelUpsert(BaseModel):
    platform: str
    name: str = ""
    mode: str = ""
    enabled: bool = True
    collection_name: str = ""
    locale: str = "en"
    credentials: dict[str, str] = Field(default_factory=dict)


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
    profile_visibility: str | None = None
    people_enabled: bool | None = None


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
    embedding_profile_id: str | None = None
    rerank_profile_id: str | None = None
    embedding_dim: int | None = Field(default=None, ge=16, le=4096)
    requires_vision: bool | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: object) -> object:
        if value is None:
            return None
        return CreateCollectionRequest._validate_name(value)


class CreateCollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64, strict=True)
    description: str = ""
    embedding_profile_id: str | None = None
    rerank_profile_id: str | None = None
    embedding_dim: int | None = Field(default=None, ge=16, le=4096)
    requires_vision: bool = False
    formal_only: bool = False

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
    publication_status: PublicationStatus | None = None
    external_id: str = Field(min_length=1)
    title: str | None = None
    content: str = Field(min_length=1, max_length=MAX_DOCUMENT_TEXT_CHARS)
    source_format: str = "md"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    async_embed: bool = False
    metadata: dict[str, str] | None = None


class SearchRequest(BaseModel):
    lineage_ids: list[str] | None = Field(default=None,min_length=1,max_length=100)
    query: str = ""
    temporal_mode: SearchTemporalMode = "latest"
    latency_mode: SearchLatencyMode = "accurate"
    fusion_mode: FusionMode | None = None
    tree_boost_enabled: bool = True
    historical_tree_boost: bool | None = None
    at_time: datetime | None = None
    at_tx_time: datetime | None = None
    top_k: int = Field(default=5, ge=1, le=30)
    metadata_filter: dict[str, Any] | None = None


class RoutedSearchRequest(RoutedSearchFields):
    """Request body for the unified retrieval endpoint."""
    merge_evidence: bool = False


class CreateConversationRequest(BaseModel):
    collection_name: str = "default"
    title: str = "New Chat"
    model: str = ""


class EditorAssistRequest(BaseModel):
    action: Literal[
        "improve", "expand", "shorten", "continue", "outline", "summarize", "translate", "tone", "custom"
    ] = "improve"
    text: str = Field(max_length=20000)
    instruction: str = Field(default="", max_length=2000)
    locale: str = Field(default="en", max_length=8)


class ShareConversationRequest(BaseModel):
    scope: Literal["workspace", "tenants", "public"] = "workspace"
    tenant_ids: list[str] = Field(default_factory=list, max_length=50)
    allow_clone: bool = True


class UpdateConversationRequest(BaseModel):
    title: str | None = None
    model: str | None = None
    collection_name: str | None = None
