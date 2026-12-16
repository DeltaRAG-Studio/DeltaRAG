import type { ProviderKeyInput, ProviderKeyView } from "./types";
import type { EffectiveResources, Resource, ScopeDefaults, ScopePolicy, emptyResource } from "@/components/settings/scopedResources";
import type {
  AuthProviders,
  AuthStatusResponse,
  BrowseTreeResponse,
  ChatConversation,
  ChatMessage,
  ChatMetaResponse,
  ChunkRecord,
  CollectionAccessDetail,
  CollectionInfo,
  CollectionVisualizationResponse,
  CustomSkillCreateRequest,
  CustomSkillView,
  DeleteReceipt,
  DiffReceipt,
  DocLineage,
  DocVersion,
  ExternalMcpServerCreateRequest,
  ExternalMcpServerView,
  FetchModelsRequest,
  FetchModelsResponse,
  IdentityConfig,
  IdentityConfigUpdate,
  JoinLink,
  JoinLinkPreview,
  PeopleDirectory,
  PublicProfile,
  PlatformConfigImportPlan,
  ImChannel,
  ImChannelUpsert,
  InfrastructureItem,
  IngestJobStatusView,
  McpConfigResponse,
  ApiKeyScope,
  ApiKeyView,
  BenchmarkCustomDataset,
  BenchmarkQuery,
  BenchmarkDataset,
  BenchmarkRun,
  ResearchCatalog,
  ResearchReplay,
  EditorAssistPayload,
  EditorDocumentContent,
  ConversationShare,
  ModelCatalogResponse,
  ModelProfileView,
  SharedConversation,
  UsageSummary,
  PasskeyCreationOptions,
  PasskeyRequestOptions,
  PasskeyVerifyPayload,
  RecentCommitItem,
  SampleDatasetInfo,
  FusionMode,
  SearchLatencyMode,
  SearchResponse,
  SearchTemporalMode,
  SkillsListResponse,
  SystemHealth,
  SystemSettingsResponse,
  SystemSettingsUpdateRequest,
  TenantView,
  TestConnectionRequest,
  TestConnectionResponse,
  UpdateCheckResult,
  UserRole,
  UserView,
  WorkspaceInvite,
  WorkspaceInviteResult,
  WorkspaceSsoOptions,
  WorkspaceSsoSettings,
  VersionCompareResult,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail: unknown = message) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

let unauthorizedHandler: (() => void) | null = null;
export function registerUnauthorizedHandler(fn: () => void) {
  unauthorizedHandler = fn;
}

function encodePathSegments(rawPath: string): string {
  return rawPath
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");
}

function formatApiDetail(detail: unknown): string {
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === "string" && message.trim()) return message;
  }
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const rec = item as { loc?: unknown[]; msg?: unknown };
          const msg =
            typeof rec.msg === "string" ? rec.msg.replace(/^Value error,\s*/i, "") : "";
          const field = Array.isArray(rec.loc)
            ? rec.loc.filter((seg) => seg !== "body").join(".")
            : "";
          if (msg && field) return `${field}: ${msg}`;
          if (msg) return msg;
        }
        return "";
      })
      .filter(Boolean);
    if (parts.length > 0) return parts.join("; ");
  }
  return JSON.stringify(detail);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    let detail: unknown;
    try {
      const raw = await res.text();
      if (raw) {
        try {
          const data = JSON.parse(raw);
          if (data?.detail) {
            detail = data.detail;
            msg = formatApiDetail(data.detail);
          } else {
            msg = raw;
          }
        } catch {
          msg = raw;
        }
      }
    } catch {
      // keep default HTTP status message
    }
    const accessBlocked = res.status === 403 && detail && typeof detail === "object"
      && (detail as { code?: unknown }).code === "access_blocked";
    if ((res.status === 401 || accessBlocked) && !path.startsWith("/api/v1/auth/") && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw new ApiError(res.status, msg, detail);
  }
  return (await res.json()) as T;
}

function workspaceSsoPath(tenantId: string) {
  return `/api/v1/tenants/${encodeURIComponent(tenantId)}/sso`;
}

function workspaceApiKeysPath(workspaceId: string) {
  return `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/api-keys`;
}

export const api = {
  // System
  exportPlatformConfig: () =>
    request<{ exported_at: string }>("/api/v1/system/settings/export", { cache: "no-store" }),

  importPlatformConfig: (snapshot: Record<string, unknown>, revision?: string) =>
    request<PlatformConfigImportPlan>("/api/v1/system/settings/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ snapshot, revision }),
    }),

  getHealth: (probe = false) =>
    request<SystemHealth>(`/api/v1/system/health?probe=${probe ? "true" : "false"}`),

  getInfrastructure: (adminToken?: string) =>
    request<InfrastructureItem[]>("/api/v1/system/infrastructure", {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  getRepositoryInfo: () => request<{ repo_url: string; stars: number | null }>("/api/v1/system/repository"),
  checkUpdate: () => request<UpdateCheckResult>("/api/v1/system/check-update"),

  // Multi-Tenant Auth & RBAC
  getAuthStatus: () => request<AuthStatusResponse>("/api/v1/auth/status"),

  acceptOAuthTerms: (termsVersion: string) =>
    request<{ ok: boolean }>("/api/v1/auth/terms", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ accept_terms: true, terms_version: termsVersion }),
    }),

  demoLogin: () =>
    request<{ user: UserView; token: string; demo_mode: boolean }>("/api/v1/auth/demo-login", {
      method: "POST",
    }),

  register: (payload: {
    email: string;
    username: string;
    password: string;
    tenant_name?: string;
    invite_token?: string;
    join_token?: string;
    accept_terms?: boolean;
    terms_version?: string;
  }, bootstrapToken?: string) =>
    request<{ user: UserView; token: string; verification_required?: boolean }>("/api/v1/auth/register", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(bootstrapToken ? { "X-DeltaRAG-Bootstrap-Token": bootstrapToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  login: (payload: { email: string; password: string; remember_me?: boolean }) =>
    request<{ user: UserView; token: string }>("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  logout: () => request<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" }),

  switchTenant: (tenantId: string) =>
    request<{ active_tenant: TenantView }>("/api/v1/auth/switch-tenant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tenant_id: tenantId }),
    }),

  updateProfile: (payload: {
    username?: string;
    bio?: string;
    title?: string;
    avatar_color?: string;
    avatar_url?: string;
    profile_visibility?: "public" | "private";
    people_enabled?: boolean;
  }) =>
    request<{ user: UserView }>("/api/v1/auth/profile", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  uploadAvatar: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ user: UserView; avatar_url: string }>("/api/v1/auth/profile/avatar", {
      method: "POST",
      body: fd,
    });
  },

  changePassword: (payload: {
    current_password: string;
    new_password: string;
    revoke_other_sessions?: boolean;
  }) =>
    request<{ ok: boolean; revoked_sessions: number }>("/api/v1/auth/change-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getAuthProviders: () => request<AuthProviders>("/api/v1/auth/providers"),

  sendPasswordReset: (account: string) =>
    request<{ ok: boolean; cooldown: number }>("/api/v1/auth/password-reset/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account }),
    }),

  confirmPasswordReset: (payload: { account: string; code: string; new_password?: string }) =>
    request<{ user: UserView; token: string }>("/api/v1/auth/password-reset/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  verifyEmail: (token: string) =>
    request<{ user: UserView; token: string }>("/api/v1/auth/verify-email", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    }),

  resendVerification: (email: string) =>
    request<{ ok: boolean; cooldown?: number }>("/api/v1/auth/resend-verification", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    }),

  unlinkOauth: (provider: string) =>
    request<{ user: UserView }>(`/api/v1/auth/oauth/${encodeURIComponent(provider)}`, {
      method: "DELETE",
    }),

  passkeyRegisterOptions: () =>
    request<PasskeyCreationOptions>("/api/v1/auth/passkeys/register/options", { method: "POST" }),

  passkeyRegisterVerify: (payload: PasskeyVerifyPayload) =>
    request<{ user: UserView }>("/api/v1/auth/passkeys/register/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  passkeyLoginOptions: () =>
    request<PasskeyRequestOptions>("/api/v1/auth/passkeys/login/options", { method: "POST" }),

  passkeyLoginVerify: (payload: PasskeyVerifyPayload) =>
    request<{ user: UserView; token: string }>("/api/v1/auth/passkeys/login/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deletePasskey: (credentialId: string) =>
    request<{ user: UserView }>(`/api/v1/auth/passkeys/${encodeURIComponent(credentialId)}`, {
      method: "DELETE",
    }),

  getWorkspaceSso: (tenantId: string) =>
    request<WorkspaceSsoSettings>(workspaceSsoPath(tenantId)),

  saveWorkspaceSso: (
    tenantId: string,
    payload: {
      revision: string;
      issuer: string;
      client_id: string;
      client_secret: string;
      options?: WorkspaceSsoOptions;
    },
  ) =>
    request<WorkspaceSsoSettings>(workspaceSsoPath(tenantId), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  setWorkspaceSsoEnabled: (tenantId: string, revision: string, enabled: boolean) =>
    request<WorkspaceSsoSettings>(workspaceSsoPath(tenantId) + "/enabled", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision, enabled }),
    }),

  beginWorkspaceSso: (tenantId: string, purpose: "bind" | "test") =>
    request<{ authorization_url: string }>(workspaceSsoPath(tenantId) + "/" + purpose, { method: "POST" }),

  previewInvite: (token: string) =>
    request<{ email: string; role: string; tenant_name: string; expires_at: string; sso_available?: boolean }>(
      `/api/v1/auth/invitations/preview?token=${encodeURIComponent(token)}`,
    ),

  listInvitations: (tenantId: string) =>
    request<WorkspaceInvite[]>("/api/v1/tenants/" + encodeURIComponent(tenantId) + "/invitations"),

  createInvitation: (
    tenantId: string,
    payload: { email?: string; username?: string; role: string },
  ) =>
    request<WorkspaceInviteResult>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/invitations`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  getPeople: () => request<PeopleDirectory>("/api/v1/people"),

  searchPeople: (query: string) =>
    request<PublicProfile[]>(`/api/v1/people/search?q=${encodeURIComponent(query)}`),

  previewJoinLink: (token: string) =>
    request<JoinLinkPreview>(`/api/v1/auth/join-links/preview?token=${encodeURIComponent(token)}`),

  redeemJoinLink: (token: string) =>
    request<{ status: string; tenant_id: string; role: string }>("/api/v1/people/join-links/redeem", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    }),

  listJoinLinks: (tenantId: string) =>
    request<JoinLink[]>(`/api/v1/tenants/${encodeURIComponent(tenantId)}/join-links`),

  createJoinLink: (
    tenantId: string,
    payload: { role: string; expires_in_days: number; max_uses: number },
  ) =>
    request<JoinLink>(`/api/v1/tenants/${encodeURIComponent(tenantId)}/join-links`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteJoinLink: (tenantId: string, linkId: string) =>
    request<{ deleted: string }>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/join-links/${encodeURIComponent(linkId)}`,
      { method: "DELETE" },
    ),

  acceptInvite: (inviteId: string) =>
    request<{ status: string; tenant_id: string }>(
      `/api/v1/people/invitations/${encodeURIComponent(inviteId)}/accept`,
      { method: "POST" },
    ),

  declineInvite: (inviteId: string, reason: string) =>
    request<{ status: string; tenant_id: string }>(
      `/api/v1/people/invitations/${encodeURIComponent(inviteId)}/decline`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ invite_id: inviteId, reason }),
      },
    ),

  uploadOauthIcon: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ icon_url: string }>("/api/v1/identity/oauth-icon", {
      method: "POST",
      body: fd,
    });
  },

  revokeInvitation: (tenantId: string, inviteId: string) =>
    request<{ deleted: string }>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}/invitations/${encodeURIComponent(inviteId)}`,
      { method: "DELETE" },
    ),

  getIdentityConfig: () => request<IdentityConfig>("/api/v1/identity/config"),

  updateIdentityConfig: (payload: IdentityConfigUpdate) =>
    request<IdentityConfig>("/api/v1/identity/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  testSmtp: (
    to: string,
    smtp?: {
      enabled?: boolean;
      host?: string;
      port?: number;
      username?: string;
      password?: string;
      clear_password?: boolean;
      from_address?: string;
      from_name?: string;
      security?: "starttls" | "ssl" | "none";
    },
  ) =>
    request<{ ok: boolean; to: string }>("/api/v1/identity/smtp/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(smtp ? { to, smtp } : { to }),
    }),

  getCollectionAccess: (name: string) =>
    request<CollectionAccessDetail>(
      `/api/v1/collections/${encodeURIComponent(name)}/access`,
    ),

  setCollectionAccess: (name: string, payload: { mode: "inherit" | "custom"; grants: Record<string, string> }) =>
    request<{ mode: string; grants: Record<string, string> }>(
      `/api/v1/collections/${encodeURIComponent(name)}/access`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  listImChannels: () => request<ImChannel[]>("/api/v1/im/channels"),

  startWeChatLink: (payload: Pick<ImChannelUpsert, "name" | "locale" | "collection_name" | "enabled"> & { channel_id?: string }) =>
    request<{ link_id: string; qr_image: string }>("/api/v1/im/wechat/link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  pollWeChatLink: (linkId: string, code: string, signal: AbortSignal) =>
    request<{ status: "waiting" | "scanned" | "verification_required" | "verifying" | "connected" | "expired" }>(
      `/api/v1/im/wechat/link/${encodeURIComponent(linkId)}/status`, {
        method: "POST", signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ verify_code: code }),
      },
    ),

  createImChannel: (payload: ImChannelUpsert) =>
    request<ImChannel>("/api/v1/im/channels", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateImChannel: (channelId: string, payload: ImChannelUpsert) =>
    request<ImChannel>(`/api/v1/im/channels/${encodeURIComponent(channelId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteImChannel: (channelId: string) =>
    request<{ deleted: string }>(`/api/v1/im/channels/${encodeURIComponent(channelId)}`, {
      method: "DELETE",
    }),

  testImChannel: (channelId: string) =>
    request<{ ok: boolean; detail: string }>(
      `/api/v1/im/channels/${encodeURIComponent(channelId)}/test`,
      { method: "POST" },
    ),

  listTenants: () => request<TenantView[]>("/api/v1/tenants"),

  createTenant: (payload: { name: string; plan?: string }) =>
    request<TenantView>("/api/v1/tenants", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateTenant: (tenantId: string, payload: { name?: string; plan?: string }) =>
    request<TenantView>(`/api/v1/tenants/${encodeURIComponent(tenantId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteTenant: (tenantId: string) =>
    request<{ deleted: string; name: string }>(
      `/api/v1/tenants/${encodeURIComponent(tenantId)}`,
      { method: "DELETE" },
    ),

  listAdminUsers: () => request<UserView[]>("/api/v1/admin/users"),

  createAdminUser: (payload: {
    email: string;
    username: string;
    password: string;
    role: UserRole;
    tenant_ids?: string[];
    tenant_roles?: Record<string, UserRole>;
  }) =>
    request<UserView>("/api/v1/admin/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateAdminUser: (
    userId: string,
    payload: {
      role?: UserRole;
      is_active?: boolean;
      tenant_id?: string;
      tenant_ids?: string[];
      tenant_roles?: Record<string, UserRole>;
    },
  ) =>
    request<UserView>(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  setUserAccess: (userId: string, payload: { status: "active" | "disabled" | "banned"; reason?: string }) =>
    request<{ user: UserView }>(`/api/v1/auth/moderation/users/${encodeURIComponent(userId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  setWorkspaceAccess: (
    tenantId: string,
    payload: { status: "active" | "disabled" | "banned"; reason?: string },
  ) =>
    request<{ tenant: TenantView }>(`/api/v1/auth/moderation/workspaces/${encodeURIComponent(tenantId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  setAppealContact: (userId: string | null) =>
    request<{ appeal_contact_user_id: string; platform_contact_email: string | null }>(
      "/api/v1/auth/moderation/appeal-contact",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId }),
      },
    ),

  deleteAdminUser: (userId: string) =>
    request<{ deleted: string; username: string }>(
      `/api/v1/admin/users/${encodeURIComponent(userId)}`,
      { method: "DELETE" },
    ),

  updateAdminPolicy: (payload: {
    allow_open_signup?: boolean;
    default_signup_role?: string;
    min_password_length?: number;
    session_ttl_hours?: number;
    allowed_email_domains?: string[];
    allow_workspace_creation?: boolean;
  }) =>
    request<{
      allow_open_signup: boolean;
      default_signup_role: string;
      min_password_length: number;
      session_ttl_hours: number;
      allowed_email_domains: string[];
      allow_workspace_creation: boolean;
    }>("/api/v1/admin/policy", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  stopChatStream: (conversationId: string) =>
    request<{ conversation_id: string; cancelled: boolean }>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/stop`,
      { method: "POST" },
    ),

  getActiveChatStream: (conversationId: string) =>
    request<{
      active: boolean;
      snapshot: {
        active: boolean;
        content?: string;
        thinking?: string;
        tool_calls?: Array<{
          id: string;
          name: string;
          arguments: Record<string, unknown>;
          result?: Record<string, unknown>;
          latency_ms?: number;
          status: "running" | "done" | "error";
        }>;
      } | null;
    }>(`/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/active-stream`),

  getMcpConfig: () => request<McpConfigResponse>("/api/v1/system/mcp-config"),

  installMcpHarness: (harness: string, adminToken?: string) =>
    request<{ ok: boolean; harness: string; config_path: string }>(
      `/api/v1/system/mcp-install/${encodeURIComponent(harness)}`,
      {
        method: "POST",
        headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
      },
    ),

  listSampleDatasets: () => request<SampleDatasetInfo[]>("/api/v1/system/sample-datasets"),

  // Chat
  getChatMeta: () => request<ChatMetaResponse>("/api/v1/chat/meta"),

  listConversations: () => request<ChatConversation[]>("/api/v1/chat/conversations"),

  createConversation: (payload: {
    collection_name: string;
    title?: string;
    model?: string;
  }) =>
    request<ChatConversation>("/api/v1/chat/conversations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  regenerateConversationTitle: (id: string) =>
    request<ChatConversation>(`/api/v1/chat/conversations/${encodeURIComponent(id)}/regenerate-title`, { method: "POST" }),

  updateConversation: (
    conversationId: string,
    payload: { title?: string; model?: string; collection_name?: string },
  ) =>
    request<ChatConversation>(`/api/v1/chat/conversations/${encodeURIComponent(conversationId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteConversation: (conversationId: string) =>
    request<{ deleted: string }>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    ),

  listChatMessages: (conversationId: string) =>
    request<ChatMessage[]>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/messages`,
    ),

  deleteChatMessage: (conversationId: string, messageId: string) =>
    request<{ deleted: string }>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}`,
      { method: "DELETE" },
    ),

  indexMaintenance: (adminToken?: string) =>
    request<{ backend: string; action: string; index_bytes?: number; churn_ratio?: number;
      history?: { time: number; action: string; elapsed_ms?: number }[] }>("/api/v1/system/index-maintenance", {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),
  getSettings: (adminToken?: string) =>
    request<SystemSettingsResponse>("/api/v1/system/settings", {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  updateSettings: (payload: SystemSettingsUpdateRequest, adminToken?: string) =>
    request<SystemSettingsResponse>("/api/v1/system/settings", {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  testConnection: (payload: TestConnectionRequest, adminToken?: string) =>
    request<TestConnectionResponse>("/api/v1/system/settings/test-connection", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  fetchModels: (payload: FetchModelsRequest, adminToken?: string) =>
    request<FetchModelsResponse>("/api/v1/system/settings/fetch-models", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  fetchModelCatalog: (
    params: { q?: string; role?: string; provider?: string; limit?: number; refresh?: boolean } = {},
    adminToken?: string,
  ) => {
    const search = new URLSearchParams();
    if (params.q) search.set("q", params.q);
    if (params.role) search.set("role", params.role);
    if (params.provider) search.set("provider", params.provider);
    if (params.limit) search.set("limit", String(params.limit));
    if (params.refresh) search.set("refresh", "true");
    const qs = search.toString();
    return request<ModelCatalogResponse>(`/api/v1/system/model-catalog${qs ? `?${qs}` : ""}`, {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    });
  },

  // External MCP Servers
  listExternalMcp: (adminToken?: string) =>
    request<ExternalMcpServerView[]>("/api/v1/mcp/external", {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  createExternalMcp: (payload: ExternalMcpServerCreateRequest, adminToken?: string) =>
    request<ExternalMcpServerView>("/api/v1/mcp/external", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  toggleExternalMcp: (serverId: string, enabled: boolean, adminToken?: string) =>
    request<ExternalMcpServerView>(`/api/v1/mcp/external/${encodeURIComponent(serverId)}`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify({ enabled }),
    }),

  deleteExternalMcp: (serverId: string, adminToken?: string) =>
    request<{ deleted: string }>(`/api/v1/mcp/external/${encodeURIComponent(serverId)}`, {
      method: "DELETE",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  testExternalMcp: (serverId: string, adminToken?: string) =>
    request<ExternalMcpServerView>(`/api/v1/mcp/external/${encodeURIComponent(serverId)}/test`, {
      method: "POST",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  listScopedResources: (path: string) => request<Resource[]>(path),
  saveScopedResource: (path: string, value: Partial<typeof emptyResource> & { enabled?: boolean }, current?: Resource) =>
    request<Resource>(current ? `${path}/${encodeURIComponent(current.id)}` : path, {
      method: current ? "PATCH" : "POST",
      headers: { "Content-Type": "application/json", ...(current && { "If-Match": `"${current.version}"` }) },
      body: JSON.stringify(value),
    }),
  deleteScopedResource: (path: string, current: Resource) =>
    request<Resource>(`${path}/${encodeURIComponent(current.id)}`, {
      method: "DELETE", headers: { "If-Match": `"${current.version}"` },
    }),
  testScopedResource: (path: string, id: string) =>
    request<{ ok: boolean; detail: string }>(`${path}/${encodeURIComponent(id)}/test`, { method: "POST" }),
  getScopedDefaults: (path: string) => request<ScopeDefaults>(path + "/defaults"),
  saveScopedDefaults: (path: string, value: ScopeDefaults) => request<ScopeDefaults>(path + "/defaults", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
  }),
  getScopePolicy: (path: string) => request<ScopePolicy>(path + "/policy"),
  saveScopePolicy: (path: string, value: ScopePolicy) => request<ScopePolicy>(path + "/policy", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value),
  }),
  getEffectiveResources: (workspace?: string) => request<EffectiveResources>(workspace
    ? `/api/v1/workspaces/${encodeURIComponent(workspace)}/settings/effective`
    : "/api/v1/platform/settings/effective"),

  // Skills
  listSkills: (path: string, adminToken?: string) =>
    request<SkillsListResponse>(path, {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  createSkill: (path: string, payload: CustomSkillCreateRequest, adminToken?: string) =>
    request<CustomSkillView>(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  listProviderKeys: (adminToken?: string) => request<ProviderKeyView[]>("/api/v1/platform/settings/provider-keys", {
    headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
  }),

  saveProviderKey: (id: string | undefined, input: ProviderKeyInput, adminToken?: string) => request<ProviderKeyView[]>(
    "/api/v1/platform/settings/provider-keys" + (id ? `/${encodeURIComponent(id)}` : ""), {
      method: id ? "PUT" : "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(input),
    },
  ),

  deleteProviderKey: (id: string, adminToken?: string) => request<ProviderKeyView[]>(
    `/api/v1/platform/settings/provider-keys/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    },
  ),

  importGitHubSkills: (path: string, spec: { repository: string; ref: string; directory: string }, adminToken?: string) =>
    request<CustomSkillView[]>(path + "/import-github", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(spec),
    }),

  uploadSkill: (path: string, file: File, adminToken?: string) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<CustomSkillView>(path + "/upload", {
      method: "POST",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
      body: fd,
    });
  },

  toggleSkill: (path: string, skill: CustomSkillView, enabled: boolean, adminToken?: string) =>
    request<CustomSkillView>(`${path}/${encodeURIComponent(skill.id)}`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        "If-Match": `"${skill.version}"`,
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify({ enabled }),
    }),

  deleteSkill: (path: string, skill: CustomSkillView, adminToken?: string) =>
    request<{ deleted: string }>(`${path}/${encodeURIComponent(skill.id)}`, {
      method: "DELETE",
      headers: {
        "If-Match": `"${skill.version}"`,
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
    }),

  // Collections
  listCollections: () => request<CollectionInfo[]>("/api/v1/collections"),

  getCollectionModelOptions: () =>
    request<ModelProfileView[]>("/api/v1/collections/model-options"),

  createCollection: (
    name: string,
    description = "",
    options?: {
      embedding_profile_id?: string;
      rerank_profile_id?: string;
      embedding_dim?: number | null;
      requires_vision?: boolean;
      formal_only?: boolean;
    },
  ) =>
    request<CollectionInfo>("/api/v1/collections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description, ...(options ?? {}) }),
    }),

  updateCollection: (
    name: string,
    patch: {
      name?: string;
      description?: string;
      embedding_profile_id?: string;
      rerank_profile_id?: string;
      embedding_dim?: number | null;
      requires_vision?: boolean;
    },
  ) =>
    request<CollectionInfo>(`/api/v1/collections/${encodeURIComponent(name)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  deleteCollection: (name: string) =>
    request<{ deleted: string; blobs_purged: number }>(
      `/api/v1/collections/${encodeURIComponent(name)}`,
      { method: "DELETE" },
    ),

  clearCollection: (name: string) =>
    request<{ cleared: string; blobs_purged: number }>(
      `/api/v1/collections/${encodeURIComponent(name)}/clear`,
      { method: "POST" },
    ),

  seedDemo: (collection: string, dataset = "saas_sla") =>
    request<DiffReceipt[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/seed-demo?dataset=${encodeURIComponent(dataset)}`,
      { method: "POST" },
    ),

  compactCollection: (collection: string) =>
    request<{ backend: string; action: string; elapsed_ms: number }>(
      `/api/v1/collections/${encodeURIComponent(collection)}/compact`,
      { method: "POST" },
    ),

  listCommits: (collection: string, limit = 25) =>
    request<RecentCommitItem[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/commits?limit=${limit}`,
    ),

  visualizeCollection: (collection: string, maxChunks = 400) =>
    request<CollectionVisualizationResponse>(
      `/api/v1/collections/${encodeURIComponent(collection)}/visualize?max_chunks=${maxChunks}`,
    ),

  // Documents
  listDocuments: (collection: string, includeDeleted = true) =>
    request<DocLineage[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents?include_deleted=${includeDeleted}`,
    ),

  gitRemote: (collection: string) =>
    request<{
      enabled: boolean;
      remote_url: string;
      branch: string;
      last_sync: {
        at?: string;
        updated?: number;
        removed?: number;
        skipped?: number;
        errors?: { path?: string; error?: string }[];
      } | null;
    }>(`/api/v1/collections/${encodeURIComponent(collection)}/git`),

  upsertText: (
    collection: string,
    payload: {
      external_id: string;
      title?: string;
      content: string;
      source_format?: string;
      valid_from?: string | null;
      publication_status?: "published" | "draft" | "unconfirmed";
      async_embed?: boolean;
    },
  ) =>
    request<DiffReceipt>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/upsert-text`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  upsertFile: (
    collection: string,
    file: File,
    externalId?: string,
    title?: string,
    validFrom?: string | null,
    asyncEmbed = false,
    publicationStatus?: "published" | "draft" | "unconfirmed",
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (externalId) fd.append("external_id", externalId);
    if (title) fd.append("title", title);
    if (validFrom) fd.append("valid_from", validFrom);
    if (publicationStatus) fd.append("publication_status", publicationStatus);
    if (asyncEmbed) fd.append("async_embed", "true");
    return request<DiffReceipt | IngestJobStatusView>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/upsert-file`,
      {
        method: "POST",
        body: fd,
      },
    );
  },

  getIngestJob: (collection: string, jobId: string) =>
    request<IngestJobStatusView>(
      `/api/v1/collections/${encodeURIComponent(collection)}/ingest-jobs/${encodeURIComponent(jobId)}`,
    ),

  deleteDocument: (collection: string, externalId: string, hardDelete = false) =>
    request<DeleteReceipt>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/${encodePathSegments(externalId)}?hard_delete=${hardDelete}`,
      { method: "DELETE" },
    ),

  getDocumentContent: (collection: string, externalId: string) =>
    request<EditorDocumentContent>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/${encodePathSegments(externalId)}/content`,
    ),

  uploadEditorImage: (collection: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return request<{ url: string; visual_index: boolean }>(
      `/api/v1/editor/${encodeURIComponent(collection)}/images`, { method: "POST", body },
    );
  },
  assistEditor: (payload: EditorAssistPayload) =>
    request<{ text: string }>("/api/v1/editor/assist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  getConversationShare: (conversationId: string) =>
    request<ConversationShare | null>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/share`,
    ),

  upsertConversationShare: (
    conversationId: string,
    payload: { scope: ConversationShare["scope"]; tenant_ids: string[]; allow_clone: boolean },
  ) =>
    request<ConversationShare>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/share`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  revokeConversationShare: (conversationId: string) =>
    request<{ revoked: boolean }>(
      `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/share`,
      { method: "DELETE" },
    ),

  getPublicShare: (token: string) =>
    request<SharedConversation>(`/api/v1/public/shares/${encodeURIComponent(token)}`),

  clonePublicShare: (token: string) =>
    request<{ conversation: ChatConversation; cloned_messages: number }>(
      `/api/v1/public/shares/${encodeURIComponent(token)}/clone`,
      { method: "POST" },
    ),

  loginOrRegister: (payload: {
    email: string;
    password: string;
    remember_me?: boolean;
    username?: string;
    tenant_name?: string;
    invite_token?: string;
    join_token?: string;
    accept_terms?: boolean;
    terms_version?: string;
  }) =>
    request<{ user: UserView; token: string; created: boolean; verification_required?: boolean }>(
      "/api/v1/auth/login-or-register",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  // Usage
  getUsageSummary: (
    days = 30,
    scope: "workspace" | "me" = "workspace",
    refreshPricing = false,
  ) =>
    request<UsageSummary>(
      `/api/v1/usage/summary?days=${days}&scope=${scope}${refreshPricing ? "&refresh_pricing=true" : ""}`,
    ),

  // API keys
  listApiKeyScopes: (workspaceId: string) => request<ApiKeyScope[]>(workspaceApiKeysPath(workspaceId) + "/scopes"),
  listApiKeys: (workspaceId: string) => request<ApiKeyView[]>(workspaceApiKeysPath(workspaceId)),
  createApiKey: (workspaceId: string, name: string, scopes: string[]) =>
    request<{ key: ApiKeyView; plaintext: string }>(workspaceApiKeysPath(workspaceId), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, scopes }),
    }),
  revokeApiKey: (workspaceId: string, keyId: string) =>
    request<{ revoked: boolean }>(`${workspaceApiKeysPath(workspaceId)}/${encodeURIComponent(keyId)}`, {
      method: "DELETE",
    }),

  // Benchmarks
  listBenchmarkDatasets: () =>
    request<{ datasets: BenchmarkDataset[] }>("/api/v1/benchmark/datasets"),
  startBenchmarkRun: (payload: {
    dataset: string;
    custom_dataset?: BenchmarkCustomDataset;
    collection?: string;
    queries?: BenchmarkQuery[];
    mode?: "sample" | "full";
    top_k?: number;
    latency_mode?: "accurate" | "fast";
    fusion_mode?: "rrf" | "potas";
  }) =>
    request<BenchmarkRun>("/api/v1/benchmark/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getBenchmarkRun: (runId: string) =>
    request<BenchmarkRun>(`/api/v1/benchmark/runs/${encodeURIComponent(runId)}`),
  listBenchmarkRuns: () => request<{ runs: BenchmarkRun[] }>("/api/v1/benchmark/runs"),
  researchCatalog: () => request<ResearchCatalog>("/api/v1/benchmark/research"),
  researchReplay: (studyId: string) =>
    request<ResearchReplay>(`/api/v1/benchmark/research/${encodeURIComponent(studyId)}/replay`),

  // Versions, Diff & Tree
  listVersions: (collection: string, lineageId: string) =>
    request<DocVersion[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/lineages/${lineageId}/versions`,
    ),

  compareVersions: (collection: string, lineageId: string, fromV?: number, toV?: number) => {
    const params = new URLSearchParams();
    if (fromV !== undefined) params.set("from_v", String(fromV));
    if (toV !== undefined) params.set("to_v", String(toV));
    const q = params.toString() ? `?${params.toString()}` : "";
    return request<VersionCompareResult>(
      `/api/v1/collections/${encodeURIComponent(collection)}/lineages/${lineageId}/diff${q}`,
    );
  },

  browseTree: (
    collection: string,
    lineageId: string,
    version?: number,
    sectionPath = "",
  ) => {
    const params = new URLSearchParams();
    if (version !== undefined) params.set("version", String(version));
    if (sectionPath) params.set("section_path", sectionPath);
    const q = params.toString() ? `?${params.toString()}` : "";
    return request<BrowseTreeResponse>(
      `/api/v1/collections/${encodeURIComponent(collection)}/lineages/${lineageId}/tree${q}`,
    );
  },

  getAnchorChain: (collection: string, anchorId: string) =>
    request<ChunkRecord[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/anchors/${anchorId}`,
    ),

  // Search
  retrieve: (
    collection: string,
    params: {
      query: string;
      temporal_mode: SearchTemporalMode;
      latency_mode: SearchLatencyMode;
      fusion_mode?: FusionMode;
      tree_boost_enabled: boolean;
      at_time: string | null;
      at_tx_time: string | null;
      top_k: number;
      lineage_id?: string;
      intent_routing?: boolean;
      merge_evidence?: boolean;
      outline_rerank?: boolean;
    },
  ) => request<{
    search: SearchResponse | null;
    section_changes?: SearchResponse["section_changes"];
    outline_rerank?: SearchResponse["outline_rerank"];
    latency_ms: number;
  }>(`/api/v1/collections/${encodeURIComponent(collection)}/retrieve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  }),

  search: (
    collection: string,
    params: {
      query: string;
      temporal_mode: SearchTemporalMode;
      latency_mode: SearchLatencyMode;
      fusion_mode?: "rrf" | "potas";
      tree_boost_enabled?: boolean;
      historical_tree_boost?: boolean;
      at_time?: string | null;
      at_tx_time?: string | null;
      top_k?: number;
      lineage_ids?: string[];
      image?: File | null;
    },
    signal?: AbortSignal,
  ) => {
    if (params.image) {
      const fd = new FormData();
      fd.append("query", params.query);
      fd.append("temporal_mode", params.temporal_mode);
      fd.append("latency_mode", params.latency_mode);
      if (params.fusion_mode) fd.append("fusion_mode", params.fusion_mode);
      if (params.tree_boost_enabled !== undefined) {
        fd.append("tree_boost_enabled", String(params.tree_boost_enabled));
      }
      if (params.historical_tree_boost !== undefined) {
        fd.append("historical_tree_boost", String(params.historical_tree_boost));
      }
      if (params.at_time) fd.append("at_time", params.at_time);
      if (params.at_tx_time) fd.append("at_tx_time", params.at_tx_time);
      fd.append("top_k", String(params.top_k ?? 5));
      fd.append("image", params.image);
      return request<SearchResponse>(
        `/api/v1/collections/${encodeURIComponent(collection)}/search-multimodal`,
        { method: "POST", body: fd, signal },
      );
    }
    return request<SearchResponse>(
      `/api/v1/collections/${encodeURIComponent(collection)}/search`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: params.query,
          temporal_mode: params.temporal_mode,
          latency_mode: params.latency_mode,
          fusion_mode: params.fusion_mode,
          lineage_ids: params.lineage_ids,
          tree_boost_enabled: params.tree_boost_enabled ?? true,
          historical_tree_boost: params.historical_tree_boost,
          at_time: params.at_time ?? null,
          at_tx_time: params.at_tx_time ?? null,
          top_k: params.top_k ?? 5,
        }),
        signal,
      },
    );
  },
};
