import type {
  AuthStatusResponse,
  BrowseTreeResponse,
  ChatConversation,
  ChatMessage,
  ChatMetaResponse,
  ChunkRecord,
  CollectionInfo,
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
  InfrastructureItem,
  McpConfigResponse,
  RecentCommitItem,
  SampleDatasetInfo,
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
  UserRole,
  UserView,
  VersionCompareResult,
} from "./types";

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) {
        msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      msg = (await res.text()) || msg;
    }
    throw new ApiError(res.status, msg);
  }
  return (await res.json()) as T;
}

export const api = {
  // System
  getHealth: (probe = false) =>
    request<SystemHealth>(`/api/v1/system/health?probe=${probe ? "true" : "false"}`),

  getInfrastructure: () => request<InfrastructureItem[]>("/api/v1/system/infrastructure"),

  // Multi-Tenant Auth & RBAC
  getAuthStatus: () => request<AuthStatusResponse>("/api/v1/auth/status"),

  register: (payload: {
    email: string;
    username: string;
    password: string;
    tenant_name?: string;
  }) =>
    request<{ user: UserView; token: string }>("/api/v1/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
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

  createTenant: (payload: { name: string; plan?: string }) =>
    request<TenantView>("/api/v1/tenants", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listAdminUsers: () => request<UserView[]>("/api/v1/admin/users"),

  updateAdminUser: (
    userId: string,
    payload: { role?: UserRole; is_active?: boolean; tenant_id?: string },
  ) =>
    request<UserView>(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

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

  // Skills
  listSkills: (adminToken?: string) =>
    request<SkillsListResponse>("/api/v1/skills", {
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  createSkill: (payload: CustomSkillCreateRequest, adminToken?: string) =>
    request<CustomSkillView>("/api/v1/skills", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify(payload),
    }),

  uploadSkill: (file: File, adminToken?: string) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<CustomSkillView>("/api/v1/skills/upload", {
      method: "POST",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
      body: fd,
    });
  },

  toggleSkill: (skillId: string, enabled: boolean, adminToken?: string) =>
    request<CustomSkillView>(`/api/v1/skills/${encodeURIComponent(skillId)}`, {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : {}),
      },
      body: JSON.stringify({ enabled }),
    }),

  deleteSkill: (skillId: string, adminToken?: string) =>
    request<{ deleted: string }>(`/api/v1/skills/${encodeURIComponent(skillId)}`, {
      method: "DELETE",
      headers: adminToken ? { "X-DeltaRAG-Admin-Token": adminToken } : undefined,
    }),

  // Collections
  listCollections: () => request<CollectionInfo[]>("/api/v1/collections"),

  createCollection: (name: string, description = "") =>
    request<CollectionInfo>("/api/v1/collections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description }),
    }),

  deleteCollection: (name: string) =>
    request<{ deleted: string; blobs_purged: number }>(
      `/api/v1/collections/${encodeURIComponent(name)}`,
      { method: "DELETE" },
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

  // Documents
  listDocuments: (collection: string, includeDeleted = true) =>
    request<DocLineage[]>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents?include_deleted=${includeDeleted}`,
    ),

  upsertText: (
    collection: string,
    payload: {
      external_id: string;
      title?: string;
      content: string;
      source_format?: string;
      valid_from?: string | null;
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
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (externalId) fd.append("external_id", externalId);
    if (title) fd.append("title", title);
    if (validFrom) fd.append("valid_from", validFrom);
    if (asyncEmbed) fd.append("async_embed", "true");
    return request<DiffReceipt>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/upsert-file`,
      {
        method: "POST",
        body: fd,
      },
    );
  },

  deleteDocument: (collection: string, externalId: string, hardDelete = false) =>
    request<DeleteReceipt>(
      `/api/v1/collections/${encodeURIComponent(collection)}/documents/${encodeURI(externalId)}?hard_delete=${hardDelete}`,
      { method: "DELETE" },
    ),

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
  search: (
    collection: string,
    params: {
      query: string;
      temporal_mode: SearchTemporalMode;
      latency_mode: SearchLatencyMode;
      fusion_mode?: "rrf" | "potas";
      tree_boost_enabled?: boolean;
      at_time?: string | null;
      at_tx_time?: string | null;
      top_k?: number;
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
          fusion_mode: params.fusion_mode ?? "rrf",
          tree_boost_enabled: params.tree_boost_enabled ?? true,
          at_time: params.at_time ?? null,
          at_tx_time: params.at_tx_time ?? null,
          top_k: params.top_k ?? 5,
        }),
        signal,
      },
    );
  },
};
