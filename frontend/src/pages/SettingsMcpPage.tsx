import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  Cloud,
  Copy,
  Cpu,
  Database,
  ExternalLink,
  Eye,
  EyeOff,
  FileCode2,
  FolderCheck,
  Globe,
  KeyRound,
  Layers,
  Loader2,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Shield,
  Sliders,
  Sparkles,
  Terminal,
  Trash2,
  Upload,
  Users,
  XCircle,
  Zap,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type {
  EngineDefaultsView,
  ExternalMcpServerView,
  McpHarnessItem,
  ParserSettingsView,
  SystemSettingsResponse,
  SystemSettingsUpdateRequest,
  TestConnectionResponse,
  UserRole,
} from "@/api/types";
import { HarnessLogo } from "@/components/mcp/HarnessLogos";
import { ModelCombobox } from "@/components/ui/ModelCombobox";
import {
  Badge,
  Button,
  Card,
  Collapsible,
  Input,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn, formatBytes, formatMs } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

type PresetId = "dashscope" | "vllm" | "openai_compat" | "mock";
type RoleKey = "embedding" | "reranker" | "llm";
type TestRoleKey = RoleKey | "web_search";

interface RoleDraft {
  provider: string;
  model: string;
  default_model: string;
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  dimensions: number;
  supports_vision: boolean;
  batch_size: number;
  top_n_candidates: number;
  timeout_seconds: number;
}

interface WebSearchDraft {
  provider: "none" | "tavily" | "exa";
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  max_results: number;
  search_depth: "basic" | "advanced";
  timeout_seconds: number;
}

interface SettingsDraft {
  embedding: RoleDraft;
  reranker: RoleDraft;
  llm: RoleDraft;
  web_search: WebSearchDraft;
  parser: ParserSettingsView;
  engine: EngineDefaultsView;
}

interface PresetDef {
  id: PresetId;
  titleKey: MessageKey;
  subKey: MessageKey;
  badgeKey: MessageKey;
  icon: typeof Cloud;
  sharedKeyDefault: boolean;
  embedding: Partial<RoleDraft>;
  reranker: Partial<RoleDraft>;
  llm: Partial<RoleDraft>;
}

const FALLBACK_MODELS: Record<RoleKey, string[]> = {
  embedding: [
    "qwen3-vl-embedding",
    "text-embedding-v4",
    "text-embedding-v3",
    "Qwen/Qwen3-VL-Embedding-2B",
    "Qwen/Qwen3-Embedding-8B",
    "BAAI/bge-m3",
    "text-embedding-3-large",
    "text-embedding-3-small",
  ],
  reranker: [
    "qwen3-vl-rerank",
    "gte-rerank-v2",
    "Qwen/Qwen3-VL-Reranker-2B",
    "Qwen/Qwen3-Reranker-4B",
    "BAAI/bge-reranker-v2-m3",
  ],
  llm: [
    "qwen3.5-plus",
    "qwen3.5-flash",
    "qwen3.8-max",
    "qwen3-max",
    "deepseek-chat",
    "deepseek-reasoner",
    "deepseek-v3.2",
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "claude-sonnet-4-6",
    "claude-opus-4-6",
    "gemini-3.8-flash",
  ],
};

const PRESETS: PresetDef[] = [
  {
    id: "dashscope",
    titleKey: "settings.presetDashscopeTitle",
    subKey: "settings.presetDashscopeSub",
    badgeKey: "settings.presetDashscopeBadge",
    icon: Cloud,
    sharedKeyDefault: true,
    embedding: {
      provider: "dashscope",
      model: "qwen3-vl-embedding",
      base_url: "https://dashscope.aliyuncs.com/api/v1",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "dashscope",
      model: "qwen3-vl-rerank",
      base_url: "https://dashscope.aliyuncs.com/api/v1",
      supports_vision: true,
      top_n_candidates: 12,
    },
    llm: {
      provider: "openai_compat",
      model: "qwen3.5-plus",
      default_model: "qwen3.5-flash",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    },
  },
  {
    id: "vllm",
    titleKey: "settings.presetVllmTitle",
    subKey: "settings.presetVllmSub",
    badgeKey: "settings.presetVllmBadge",
    icon: Server,
    sharedKeyDefault: false,
    embedding: {
      provider: "vllm",
      model: "Qwen/Qwen3-VL-Embedding-2B",
      base_url: "http://127.0.0.1:8001/v1",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "vllm",
      model: "Qwen/Qwen3-VL-Reranker-2B",
      base_url: "http://127.0.0.1:8002/v1",
      supports_vision: true,
      top_n_candidates: 12,
    },
    llm: {
      provider: "vllm",
      model: "Qwen/Qwen3.8-27B",
      default_model: "Qwen/Qwen3.8-27B",
      base_url: "http://127.0.0.1:8003/v1",
    },
  },
  {
    id: "openai_compat",
    titleKey: "settings.presetOpenaiTitle",
    subKey: "settings.presetOpenaiSub",
    badgeKey: "settings.presetOpenaiBadge",
    icon: Layers,
    sharedKeyDefault: true,
    embedding: {
      provider: "openai_compat",
      model: "text-embedding-v4",
      base_url: "https://api.siliconflow.cn/v1",
      dimensions: 1024,
      supports_vision: false,
      batch_size: 16,
    },
    reranker: {
      provider: "openai_compat",
      model: "Qwen/Qwen3-Reranker-4B",
      base_url: "https://api.siliconflow.cn/v1",
      supports_vision: false,
      top_n_candidates: 12,
    },
    llm: {
      provider: "openai_compat",
      model: "deepseek-ai/DeepSeek-V3.2",
      default_model: "Qwen/Qwen3.8-27B",
      base_url: "https://api.siliconflow.cn/v1",
    },
  },
  {
    id: "mock",
    titleKey: "settings.presetMockTitle",
    subKey: "settings.presetMockSub",
    badgeKey: "settings.presetMockBadge",
    icon: Sparkles,
    sharedKeyDefault: false,
    embedding: {
      provider: "mock",
      model: "mock-qwen3-vl-embedding",
      base_url: "local://mock",
      dimensions: 1024,
      supports_vision: true,
      batch_size: 8,
    },
    reranker: {
      provider: "mock",
      model: "mock-qwen3-vl-rerank",
      base_url: "local://mock",
      supports_vision: true,
      top_n_candidates: 12,
    },
    llm: {
      provider: "none",
      model: "disabled",
      default_model: "",
      base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    },
  },
];

const SELECT_CLS =
  "flex h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-[13px] text-fg focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 disabled:opacity-50";

function buildDraftFromServer(s: SystemSettingsResponse): SettingsDraft {
  return {
    embedding: {
      provider: s.embedding.provider,
      model: s.embedding.model,
      default_model: "",
      base_url: s.embedding.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: s.embedding.dimensions ?? 1024,
      supports_vision: s.embedding.supports_vision,
      batch_size: s.embedding.batch_size ?? 8,
      top_n_candidates: 12,
      timeout_seconds: s.embedding.timeout_seconds,
    },
    reranker: {
      provider: s.reranker.provider,
      model: s.reranker.model,
      default_model: "",
      base_url: s.reranker.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: 1024,
      supports_vision: s.reranker.supports_vision,
      batch_size: 8,
      top_n_candidates: s.reranker.top_n_candidates ?? 12,
      timeout_seconds: s.reranker.timeout_seconds,
    },
    llm: {
      provider: s.llm.provider,
      model: s.llm.model,
      default_model: s.llm.default_model ?? "",
      base_url: s.llm.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: 1024,
      supports_vision: false,
      batch_size: 8,
      top_n_candidates: 12,
      timeout_seconds: s.llm.timeout_seconds,
    },
    web_search: {
      provider: s.web_search?.provider ?? "none",
      base_url: s.web_search?.base_url ?? "https://api.tavily.com",
      api_key: "",
      clear_api_key: false,
      max_results: s.web_search?.max_results ?? 5,
      search_depth: s.web_search?.search_depth ?? "basic",
      timeout_seconds: s.web_search?.timeout_seconds ?? 20,
    },
    parser: { ...s.parser },
    engine: { ...s.engine },
  };
}

export function SettingsMcpPage() {
  const queryClient = useQueryClient();
  const { activeCollection } = useWorkspaceStore();
  const { locale, t } = useI18n();

  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState<string>("");
  const [draft, setDraft] = useState<SettingsDraft | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [shareApiKey, setShareApiKey] = useState(true);
  const [sharedKeyInput, setSharedKeyInput] = useState("");
  const [showKey, setShowKey] = useState<Record<string, boolean>>({});
  const [testResults, setTestResults] = useState<
    Partial<Record<TestRoleKey, TestConnectionResponse>>
  >({});
  const [testingRole, setTestingRole] = useState<TestRoleKey | null>(null);

  // External MCP state
  const [addMcpOpen, setAddMcpOpen] = useState(false);
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"http" | "stdio">("http");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgsText, setMcpArgsText] = useState("");
  const [mcpToken, setMcpToken] = useState("");
  const [expandedMcpIds, setExpandedMcpIds] = useState<Record<string, boolean>>({});
  const [testingMcpId, setTestingMcpId] = useState<string | null>(null);
  const [manualMcpOpen, setManualMcpOpen] = useState(false);

  // Skills state
  const [addSkillOpen, setAddSkillOpen] = useState(false);
  const [skillName, setSkillName] = useState("");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillPrompt, setSkillPrompt] = useState("");
  const [expandedSkillIds, setExpandedSkillIds] = useState<Record<string, boolean>>({});
  const skillFileRef = useRef<HTMLInputElement>(null);

  const {
    data: settings,
    isLoading: loadingSettings,
    error: settingsError,
    refetch: refetchSettings,
  } = useQuery({
    queryKey: ["system-settings", adminToken],
    queryFn: () => api.getSettings(adminToken || undefined),
    retry: false,
  });

  const { data: health } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
  });

  const { data: mcpCfg } = useQuery({
    queryKey: ["mcp-config"],
    queryFn: api.getMcpConfig,
  });

  const { data: externalMcps = [] } = useQuery({
    queryKey: ["external-mcp", adminToken],
    queryFn: () => api.listExternalMcp(adminToken || undefined),
    retry: false,
  });

  const { data: skillsData } = useQuery({
    queryKey: ["skills-list", adminToken],
    queryFn: () => api.listSkills(adminToken || undefined),
    retry: false,
  });

  const { data: infraItems = [] } = useQuery({
    queryKey: ["system-infrastructure"],
    queryFn: api.getInfrastructure,
  });

  const {
    initialized: rbacInitialized,
    currentUser,
    tenants,
    allowOpenSignup,
    defaultSignupRole,
    minPasswordLength,
    sessionTtlHours,
    allowedEmailDomains,
    allowWorkspaceCreation,
    refresh: refreshAuth,
  } = useAuthStore();
  const [newTenantName, setNewTenantName] = useState("");
  const [newTenantPlan, setNewTenantPlan] = useState<"personal" | "team" | "enterprise">("team");
  const [domainsDraft, setDomainsDraft] = useState("");

  useEffect(() => {
    setDomainsDraft(allowedEmailDomains.join(", "));
  }, [allowedEmailDomains]);

  const { data: adminUsers = [], refetch: refetchAdminUsers } = useQuery({
    queryKey: ["admin-users", currentUser?.user_id],
    queryFn: api.listAdminUsers,
    enabled: !rbacInitialized || currentUser?.role === "admin",
    retry: false,
  });

  const createTenantMutation = useMutation({
    mutationFn: () =>
      api.createTenant({ name: newTenantName.trim(), plan: newTenantPlan }),
    onSuccess: async (tn) => {
      setNewTenantName("");
      await refreshAuth();
      toast.success(t("rbac.tenantCreated", { name: tn.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateUserMutation = useMutation({
    mutationFn: ({
      userId,
      role,
      is_active,
    }: {
      userId: string;
      role?: UserRole;
      is_active?: boolean;
    }) => api.updateAdminUser(userId, { role, is_active }),
    onSuccess: async () => {
      await refetchAdminUsers();
      await refreshAuth();
      toast.success(t("rbac.userUpdated"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updatePolicyMutation = useMutation({
    mutationFn: (payload: {
      allow_open_signup?: boolean;
      default_signup_role?: string;
      min_password_length?: number;
      session_ttl_hours?: number;
      allowed_email_domains?: string[];
      allow_workspace_creation?: boolean;
    }) => api.updateAdminPolicy(payload),
    onSuccess: async () => {
      await refreshAuth();
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  useEffect(() => {
    if (settings && !isDirty) {
      setDraft(buildDraftFromServer(settings));
      setShareApiKey(
        settings.embedding.provider === "dashscope" ||
          settings.embedding.provider === "openai_compat",
      );
    }
  }, [settings, isDirty]);

  const saveMutation = useMutation({
    mutationFn: (payload: SystemSettingsUpdateRequest) =>
      api.updateSettings(payload, adminToken || undefined),
    onSuccess: (updated) => {
      setDraft(buildDraftFromServer(updated));
      setSharedKeyInput("");
      setIsDirty(false);
      setTestResults({});
      queryClient.setQueryData(["system-settings", adminToken], updated);
      queryClient.invalidateQueries({ queryKey: ["system-health"] });
      queryClient.invalidateQueries({ queryKey: ["collections"] });
      queryClient.invalidateQueries({ queryKey: ["mcp-config"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const compactMutation = useMutation({
    mutationFn: () => api.compactCollection(activeCollection),
    onSuccess: (res) => toast.success(t("overview.compacted", { ms: formatMs(res.elapsed_ms) })),
    onError: (err: Error) => toast.error(err.message),
  });

  // External MCP mutations
  const createMcpMutation = useMutation({
    mutationFn: () =>
      api.createExternalMcp(
        {
          name: mcpName.trim(),
          transport: mcpTransport,
          url: mcpTransport === "http" ? mcpUrl.trim() : "",
          command: mcpTransport === "stdio" ? mcpCommand.trim() : "",
          args:
            mcpTransport === "stdio"
              ? mcpArgsText
                  .split(/\s+/)
                  .map((s) => s.trim())
                  .filter(Boolean)
              : [],
          auth_token: mcpToken.trim() || undefined,
          enabled: true,
        },
        adminToken || undefined,
      ),
    onSuccess: async (created) => {
      setMcpName("");
      setMcpUrl("");
      setMcpCommand("");
      setMcpArgsText("");
      setMcpToken("");
      setAddMcpOpen(false);
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("mcp.extAddedToast", { name: created.name }));
      // Auto-probe newly added MCP server to discover tools
      setTestingMcpId(created.id);
      try {
        await api.testExternalMcp(created.id, adminToken || undefined);
        queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
        queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      } finally {
        setTestingMcpId(null);
      }
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const toggleMcpMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.toggleExternalMcp(id, enabled, adminToken || undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteMcpMutation = useMutation({
    mutationFn: (id: string) => api.deleteExternalMcp(id, adminToken || undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("mcp.extDeletedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const handleTestExternalMcp = async (srv: ExternalMcpServerView) => {
    setTestingMcpId(srv.id);
    try {
      const updated = await api.testExternalMcp(srv.id, adminToken || undefined);
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      if (updated.status === "connected") {
        toast.success(t("mcp.extTestOk", { name: srv.name, count: updated.tools.length }));
        setExpandedMcpIds((prev) => ({ ...prev, [srv.id]: true }));
      } else {
        toast.error(updated.last_error || t("mcp.extTestFail"));
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setTestingMcpId(null);
    }
  };

  // Skills mutations
  const createSkillMutation = useMutation({
    mutationFn: () =>
      api.createSkill(
        {
          name: skillName.trim(),
          description: skillDesc.trim(),
          prompt: skillPrompt.trim(),
          enabled: true,
        },
        adminToken || undefined,
      ),
    onSuccess: (created) => {
      setSkillName("");
      setSkillDesc("");
      setSkillPrompt("");
      setAddSkillOpen(false);
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.addedToast", { name: created.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const uploadSkillMutation = useMutation({
    mutationFn: (file: File) => api.uploadSkill(file, adminToken || undefined),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.uploadedToast", { name: created.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const toggleSkillMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.toggleSkill(id, enabled, adminToken || undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteSkillMutation = useMutation({
    mutationFn: (id: string) => api.deleteSkill(id, adminToken || undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["skills-list"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("skills.deletedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const [installingHarness, setInstallingHarness] = useState<string | null>(null);

  const handleLocalHarnessInstall = async (h: McpHarnessItem) => {
    setInstallingHarness(h.id);
    try {
      await api.installMcpHarness(h.id, adminToken || undefined);
      toast.success(t("mcp.installedToast", { name: h.name }));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setInstallingHarness(null);
    }
  };

  const handleCopyCli = (h: McpHarnessItem) => {
    if (!h.cli_command) return;
    navigator.clipboard.writeText(h.cli_command);
    toast.success(t("mcp.cliCopiedToast", { name: h.name }));
  };

  const updateRole = (role: RoleKey, patch: Partial<RoleDraft>) => {
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        [role]: { ...prev[role], ...patch },
      };
    });
    setIsDirty(true);
  };

  const updateWebSearch = (patch: Partial<WebSearchDraft>) => {
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        web_search: { ...prev.web_search, ...patch },
      };
    });
    setIsDirty(true);
  };

  const applyPreset = (preset: PresetDef) => {
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        embedding: {
          ...prev.embedding,
          ...preset.embedding,
          clear_api_key: false,
        },
        reranker: {
          ...prev.reranker,
          ...preset.reranker,
          clear_api_key: false,
        },
        llm: {
          ...prev.llm,
          ...preset.llm,
          clear_api_key: false,
        },
      };
    });
    setShareApiKey(preset.sharedKeyDefault);
    setTestResults({});
    setIsDirty(true);
    toast(t("settings.presetApplied", { name: t(preset.titleKey) }));
  };

  const resolveKeyForRole = (role: RoleKey): string | undefined => {
    if (!draft) return undefined;
    if (shareApiKey && sharedKeyInput.trim()) {
      return sharedKeyInput.trim();
    }
    return draft[role].api_key.trim() || undefined;
  };

  const handleTestRole = async (role: RoleKey) => {
    if (!draft) return;
    const cfg = draft[role];
    setTestingRole(role);
    try {
      const res = await api.testConnection(
        {
          role,
          provider: cfg.provider,
          model: cfg.model,
          base_url: cfg.base_url,
          api_key: resolveKeyForRole(role),
          dimensions: role === "embedding" ? cfg.dimensions : 1024,
          supports_vision: cfg.supports_vision,
          timeout_seconds: Math.min(25, cfg.timeout_seconds),
        },
        adminToken || undefined,
      );
      setTestResults((prev) => ({ ...prev, [role]: res }));
      if (res.ok) {
        toast.success(t("settings.testOk", { ms: formatMs(res.latency_ms) }));
      } else {
        toast.error(t("settings.testFail", { msg: res.detail }));
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setTestResults((prev) => ({
        ...prev,
        [role]: {
          ok: false,
          role,
          provider: cfg.provider,
          model: cfg.model,
          latency_ms: 0,
          dimensions: null,
          detail: msg,
        },
      }));
      toast.error(msg);
    } finally {
      setTestingRole(null);
    }
  };

  const handleTestWebSearch = async () => {
    if (!draft) return;
    const ws = draft.web_search;
    setTestingRole("web_search");
    try {
      const res = await api.testConnection(
        {
          role: "web_search",
          provider: ws.provider,
          model: ws.provider,
          base_url: ws.base_url,
          api_key: ws.api_key.trim() || undefined,
          timeout_seconds: Math.min(25, ws.timeout_seconds),
        },
        adminToken || undefined,
      );
      setTestResults((prev) => ({ ...prev, web_search: res }));
      if (res.ok) {
        toast.success(t("settings.testOk", { ms: formatMs(res.latency_ms) }));
      } else {
        toast.error(t("settings.testFail", { msg: res.detail }));
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setTestResults((prev) => ({
        ...prev,
        web_search: {
          ok: false,
          role: "web_search",
          provider: ws.provider,
          model: ws.provider,
          latency_ms: 0,
          dimensions: null,
          detail: msg,
        },
      }));
      toast.error(msg);
    } finally {
      setTestingRole(null);
    }
  };

  const handleSaveAll = () => {
    if (!draft) return;
    const payload: SystemSettingsUpdateRequest = {
      embedding: {
        provider: draft.embedding.provider,
        model: draft.embedding.model,
        base_url: draft.embedding.base_url,
        api_key: resolveKeyForRole("embedding"),
        clear_api_key: draft.embedding.clear_api_key,
        dimensions: draft.embedding.dimensions,
        supports_vision: draft.embedding.supports_vision,
        batch_size: draft.embedding.batch_size,
        timeout_seconds: draft.embedding.timeout_seconds,
      },
      reranker: {
        provider: draft.reranker.provider,
        model: draft.reranker.model,
        base_url: draft.reranker.base_url,
        api_key: resolveKeyForRole("reranker"),
        clear_api_key: draft.reranker.clear_api_key,
        supports_vision: draft.reranker.supports_vision,
        top_n_candidates: draft.reranker.top_n_candidates,
        timeout_seconds: draft.reranker.timeout_seconds,
      },
      llm: {
        provider: draft.llm.provider,
        model: draft.llm.model,
        default_model: draft.llm.default_model,
        base_url: draft.llm.base_url,
        api_key: resolveKeyForRole("llm"),
        clear_api_key: draft.llm.clear_api_key,
        timeout_seconds: draft.llm.timeout_seconds,
      },
      web_search: {
        provider: draft.web_search.provider,
        base_url: draft.web_search.base_url,
        api_key: draft.web_search.api_key.trim() || undefined,
        clear_api_key: draft.web_search.clear_api_key,
        max_results: draft.web_search.max_results,
        search_depth: draft.web_search.search_depth,
        timeout_seconds: draft.web_search.timeout_seconds,
      },
      parser: draft.parser,
      engine: draft.engine,
    };
    saveMutation.mutate(payload);
  };

  const handleDiscard = () => {
    if (!settings) return;
    setDraft(buildDraftFromServer(settings));
    setSharedKeyInput("");
    setTestResults({});
    setIsDirty(false);
  };

  const copyJson = (key: string, obj: unknown) => {
    navigator.clipboard.writeText(JSON.stringify(obj, null, 2));
    setCopiedKey(key);
    toast.success(t("settings.copiedToast"));
    setTimeout(() => setCopiedKey(null), 1600);
  };

  const activePresetId = draft
    ? draft.embedding.provider === "dashscope"
      ? "dashscope"
      : draft.embedding.provider === "vllm"
        ? "vllm"
        : draft.embedding.provider === "openai_compat"
          ? "openai_compat"
          : "mock"
    : null;

  if (settingsError && settingsError.message.toLowerCase().includes("admin token")) {
    return (
      <div className="mx-auto max-w-md p-10">
        <Card className="p-6 space-y-4">
          <h1 className="text-base font-semibold text-fg">{t("settings.adminTitle")}</h1>
          <p className="text-xs leading-relaxed text-fg-muted">{t("settings.adminDesc")}</p>
          <Input
            type="password"
            placeholder={t("settings.adminPlaceholder")}
            value={adminToken}
            onChange={(e) => setAdminToken(e.target.value)}
          />
          <Button variant="primary" className="w-full" onClick={() => refetchSettings()}>
            {t("settings.adminUnlock")}
          </Button>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 px-6 py-6">
      {/* Header with inline Save / Reset */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-fg">{t("settings.title")}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{t("settings.subtitle")}</p>
        </div>

        {draft && (
          <div className="flex items-center gap-2">
            {isDirty && (
              <Button variant="ghost" size="sm" onClick={handleDiscard}>
                <RotateCcw className="h-3.5 w-3.5" />
                {t("settings.discard")}
              </Button>
            )}
            <Button
              variant="primary"
              size="sm"
              disabled={!isDirty || saveMutation.isPending}
              onClick={handleSaveAll}
            >
              {saveMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              {saveMutation.isPending ? t("settings.saving") : t("settings.save")}
            </Button>
          </div>
        )}
      </div>

      {/* Collection Vector Compatibility Notice */}
      {settings && settings.collection_warnings.length > 0 && (
        <div className="rounded-lg border border-delta-inserted/40 bg-delta-inserted/8 p-3.5">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-delta-inserted" />
            <div className="space-y-1 text-xs">
              <div className="font-medium text-fg">{t("settings.mismatchTitle")}</div>
              <p className="text-fg-secondary">{t("settings.mismatchDesc")}</p>
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {settings.collection_warnings.map((w) => (
                  <Badge key={w.collection_name} className="font-mono text-[10px]">
                    {w.collection_name}: {w.collection_model} ({w.collection_dim}d · {w.chunk_count})
                  </Badge>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      <Tabs defaultValue="providers" className="space-y-6">
        <TabsList>
          <TabsTrigger value="providers">
            <Cpu className="h-3.5 w-3.5" /> {t("settings.tabModels")}
          </TabsTrigger>
          <TabsTrigger value="engine">
            <Sliders className="h-3.5 w-3.5" /> {t("settings.tabEngine")}
          </TabsTrigger>
          <TabsTrigger value="mcp">
            <Plug className="h-3.5 w-3.5" /> {t("settings.tabMcp")}
          </TabsTrigger>
          <TabsTrigger value="skills">
            <BookOpen className="h-3.5 w-3.5" /> {t("settings.tabSkills")}
          </TabsTrigger>
          <TabsTrigger value="rbac">
            <Shield className="h-3.5 w-3.5" /> {t("settings.tabRbac")}
          </TabsTrigger>
        </TabsList>

        {/* ==================== TAB 1: MODELS & WEB SEARCH ==================== */}
        <TabsContent value="providers" className="space-y-6">
          {loadingSettings || !draft || !settings ? (
            <div className="flex items-center justify-center gap-2 py-12 text-xs text-fg-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t("settings.loading")}
            </div>
          ) : (
            <div className="divide-y divide-hairline space-y-6">
              {/* Presets */}
              <section className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-fg-secondary">
                    {t("settings.presetsTitle")}
                  </span>
                  <span className="text-[11px] text-fg-muted">{t("settings.presetHint")}</span>
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                  {PRESETS.map((preset) => {
                    const Icon = preset.icon;
                    const active = activePresetId === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => applyPreset(preset)}
                        className={cn(
                          "group flex flex-col items-start gap-1.5 rounded-xl border p-3.5 text-left transition-all cursor-pointer",
                          active
                            ? "border-fg/40 bg-elevated ring-1 ring-fg/15"
                            : "border-hairline bg-sidebar/30 hover:border-hairline-strong hover:bg-sidebar/70",
                        )}
                      >
                        <div className="flex w-full items-center justify-between">
                          <Icon
                            className={cn(
                              "h-4 w-4",
                              active ? "text-fg" : "text-fg-muted group-hover:text-fg-secondary",
                            )}
                          />
                          <Badge
                            className={cn(
                              "text-[10px]",
                              active && "border-fg/25 bg-accent text-accent-fg",
                            )}
                          >
                            {t(preset.badgeKey)}
                          </Badge>
                        </div>
                        <div className="text-[13px] font-medium text-fg">
                          {t(preset.titleKey)}
                        </div>
                        <div className="text-[11px] leading-snug text-fg-muted">
                          {t(preset.subKey)}
                        </div>
                      </button>
                    );
                  })}
                </div>

                {/* Shared API Key (flat inline strip) */}
                {draft.embedding.provider !== "mock" && (
                  <div className="pt-2 space-y-2.5">
                    <label className="flex items-center gap-2 text-xs font-medium text-fg cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={shareApiKey}
                        onChange={(e) => {
                          setShareApiKey(e.target.checked);
                          if (!e.target.checked) setSharedKeyInput("");
                        }}
                        className="h-3.5 w-3.5 rounded accent-fg"
                      />
                      <KeyRound className="h-3.5 w-3.5 text-fg-muted" />
                      {t("settings.shareKeyLabel")}
                    </label>

                    <Collapsible open={shareApiKey}>
                      <div className="relative max-w-lg pb-1">
                        <Input
                          type={showKey.shared ? "text" : "password"}
                          autoComplete="off"
                          spellCheck={false}
                          placeholder={
                            settings.embedding.has_api_key
                              ? t("settings.shareKeySavedPlaceholder", {
                                  mask: settings.embedding.api_key_masked,
                                })
                              : t("settings.shareKeyPlaceholder")
                          }
                          value={sharedKeyInput}
                          onChange={(e) => {
                            setSharedKeyInput(e.target.value);
                            setIsDirty(true);
                          }}
                          className="pr-9 font-mono text-xs"
                        />
                        <button
                          type="button"
                          onClick={() => setShowKey((s) => ({ ...s, shared: !s.shared }))}
                          className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg cursor-pointer"
                        >
                          {showKey.shared ? (
                            <EyeOff className="h-3.5 w-3.5" />
                          ) : (
                            <Eye className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>
                    </Collapsible>
                  </div>
                )}
              </section>

              {/* Role 1: Embedding */}
              <RoleConfigSection
                role="embedding"
                title={t("settings.roleEmbedding")}
                subtitle={t("settings.roleEmbeddingSub")}
                draft={draft.embedding}
                serverView={settings.embedding}
                resolvedApiKey={resolveKeyForRole("embedding")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "mock", label: "Local Demo (Mock)" },
                ]}
                hideKeyInput={shareApiKey && draft.embedding.provider !== "mock"}
                showKey={Boolean(showKey.embedding)}
                onToggleShowKey={() =>
                  setShowKey((s) => ({ ...s, embedding: !s.embedding }))
                }
                onChange={(patch) => updateRole("embedding", patch)}
                onTest={() => handleTestRole("embedding")}
                testing={testingRole === "embedding"}
                testResult={testResults.embedding}
              />

              {/* Role 2: Reranker */}
              <RoleConfigSection
                role="reranker"
                title={t("settings.roleReranker")}
                subtitle={t("settings.roleRerankerSub")}
                draft={draft.reranker}
                serverView={settings.reranker}
                resolvedApiKey={resolveKeyForRole("reranker")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "mock", label: "Local Demo (Mock)" },
                  { value: "none", label: "Disabled" },
                ]}
                hideKeyInput={
                  shareApiKey &&
                  draft.reranker.provider !== "mock" &&
                  draft.reranker.provider !== "none"
                }
                showKey={Boolean(showKey.reranker)}
                onToggleShowKey={() =>
                  setShowKey((s) => ({ ...s, reranker: !s.reranker }))
                }
                onChange={(patch) => updateRole("reranker", patch)}
                onTest={() => handleTestRole("reranker")}
                testing={testingRole === "reranker"}
                testResult={testResults.reranker}
              />

              {/* Role 3: Chat LLM + Default Utility Model */}
              <RoleConfigSection
                role="llm"
                title={t("settings.roleLlm")}
                subtitle={t("settings.roleLlmSub")}
                draft={draft.llm}
                serverView={settings.llm}
                resolvedApiKey={resolveKeyForRole("llm")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "none", label: "Disabled" },
                ]}
                hideKeyInput={shareApiKey && draft.llm.provider !== "none"}
                showKey={Boolean(showKey.llm)}
                onToggleShowKey={() => setShowKey((s) => ({ ...s, llm: !s.llm }))}
                onChange={(patch) => updateRole("llm", patch)}
                onTest={() => handleTestRole("llm")}
                testing={testingRole === "llm"}
                testResult={testResults.llm}
              />

              {/* Role 4: Web Search (Tavily / Exa) */}
              <section className="pt-6 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <Globe className="h-4 w-4 text-fg-muted" />
                      <h2 className="text-sm font-semibold text-fg">
                        {t("settings.webSearchTitle")}
                      </h2>
                      {settings.web_search?.has_api_key &&
                        draft.web_search.provider !== "none" &&
                        !draft.web_search.clear_api_key && (
                          <Badge className="border-delta-reused/30 bg-delta-reused/10 font-mono text-[10px] text-delta-reused">
                            {settings.web_search.api_key_source === "ui"
                              ? `${t("settings.savedBadge")}: ${settings.web_search.api_key_masked}`
                              : `${t("settings.envBadge")}: ${settings.web_search.api_key_masked}`}
                          </Badge>
                        )}
                    </div>
                    <p className="mt-0.5 text-xs text-fg-muted">
                      {t("settings.webSearchSub")}
                    </p>
                  </div>

                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={testingRole === "web_search"}
                    onClick={handleTestWebSearch}
                  >
                    {testingRole === "web_search" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Zap className="h-3.5 w-3.5" />
                    )}
                    {testingRole === "web_search" ? t("settings.testing") : t("settings.test")}
                  </Button>
                </div>

                {testResults.web_search && (
                  <div
                    className={cn(
                      "flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs",
                      testResults.web_search.ok
                        ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
                        : "border-delta-danger/30 bg-delta-danger/10 text-delta-danger",
                    )}
                  >
                    <span className="flex items-center gap-1.5 font-medium">
                      {testResults.web_search.ok ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span className="break-all">{testResults.web_search.detail}</span>
                    </span>
                    <span className="shrink-0 font-mono text-[11px]">
                      {formatMs(testResults.web_search.latency_ms)}
                    </span>
                  </div>
                )}

                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.webSearchProvider")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      value={draft.web_search.provider}
                      onChange={(e) => {
                        const p = e.target.value as "none" | "tavily" | "exa";
                        updateWebSearch({
                          provider: p,
                          base_url:
                            p === "exa" ? "https://api.exa.ai" : "https://api.tavily.com",
                        });
                      }}
                    >
                      <option value="none">{t("settings.webSearchNone")}</option>
                      <option value="tavily">Tavily Search</option>
                      <option value="exa">Exa Search</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.webSearchMaxResults")}
                    </label>
                    <Input
                      type="number"
                      min={1}
                      max={15}
                      disabled={draft.web_search.provider === "none"}
                      value={draft.web_search.max_results}
                      onChange={(e) =>
                        updateWebSearch({ max_results: Number(e.target.value) || 5 })
                      }
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.webSearchDepth")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      disabled={draft.web_search.provider !== "tavily"}
                      value={draft.web_search.search_depth}
                      onChange={(e) =>
                        updateWebSearch({
                          search_depth: e.target.value as "basic" | "advanced",
                        })
                      }
                    >
                      <option value="basic">Basic (Fast)</option>
                      <option value="advanced">Advanced (Deep)</option>
                    </select>
                  </div>
                </div>

                <Collapsible open={draft.web_search.provider !== "none"}>
                  <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 pt-1">
                    <div className="space-y-1.5">
                      <label className="text-[11px] font-medium text-fg-secondary">
                        {t("settings.baseUrl")}
                      </label>
                      <Input
                        className="font-mono text-xs"
                        value={draft.web_search.base_url}
                        onChange={(e) => updateWebSearch({ base_url: e.target.value })}
                        placeholder={
                          draft.web_search.provider === "exa"
                            ? "https://api.exa.ai"
                            : "https://api.tavily.com"
                        }
                      />
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between">
                        <label className="text-[11px] font-medium text-fg-secondary">
                          {t("settings.apiKey")}
                        </label>
                        {settings.web_search?.api_key_source === "ui" &&
                          !draft.web_search.clear_api_key && (
                            <button
                              type="button"
                              onClick={() =>
                                updateWebSearch({ api_key: "", clear_api_key: true })
                              }
                              className="inline-flex items-center gap-1 text-[11px] text-delta-danger hover:underline cursor-pointer"
                            >
                              <Trash2 className="h-3 w-3" /> {t("settings.clearKey")}
                            </button>
                          )}
                      </div>
                      <div className="relative">
                        <Input
                          type={showKey.web_search ? "text" : "password"}
                          autoComplete="off"
                          spellCheck={false}
                          className="pr-9 font-mono text-xs"
                          value={draft.web_search.api_key}
                          onChange={(e) =>
                            updateWebSearch({
                              api_key: e.target.value,
                              clear_api_key: false,
                            })
                          }
                          placeholder={
                            settings.web_search?.has_api_key && !draft.web_search.clear_api_key
                              ? t("settings.apiKeySavedPlaceholder", {
                                  mask: settings.web_search.api_key_masked,
                                })
                              : draft.web_search.provider === "exa"
                                ? "exa-..."
                                : "tvly-..."
                          }
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setShowKey((s) => ({ ...s, web_search: !s.web_search }))
                          }
                          className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg cursor-pointer"
                        >
                          {showKey.web_search ? (
                            <EyeOff className="h-3.5 w-3.5" />
                          ) : (
                            <Eye className="h-3.5 w-3.5" />
                          )}
                        </button>
                      </div>
                    </div>
                  </div>
                </Collapsible>
              </section>
            </div>
          )}
        </TabsContent>

        {/* ==================== TAB 2: ENGINE & PARSER ==================== */}
        <TabsContent value="engine" className="space-y-6">
          {draft && (
            <div className="divide-y divide-hairline space-y-6">
              <section className="space-y-4">
                <div>
                  <h2 className="text-sm font-semibold text-fg">{t("settings.parserTitle")}</h2>
                  <p className="text-xs text-fg-muted">{t("settings.parserSub")}</p>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.parserBackend")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      value={draft.parser.backend}
                      onChange={(e) => {
                        setDraft({
                          ...draft,
                          parser: {
                            ...draft.parser,
                            backend: e.target.value as "docling" | "mineru",
                          },
                        });
                        setIsDirty(true);
                      }}
                    >
                      <option value="docling">Docling</option>
                      <option value="mineru">MinerU</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.renderDpi")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      value={draft.parser.render_dpi}
                      onChange={(e) => {
                        setDraft({
                          ...draft,
                          parser: { ...draft.parser, render_dpi: Number(e.target.value) },
                        });
                        setIsDirty(true);
                      }}
                    >
                      <option value={120}>120 DPI</option>
                      <option value={150}>150 DPI</option>
                      <option value={200}>200 DPI</option>
                      <option value={300}>300 DPI</option>
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.maxChunkChars")}
                    </label>
                    <Input
                      type="number"
                      min={300}
                      max={4000}
                      value={draft.parser.max_text_chunk_chars}
                      onChange={(e) => {
                        setDraft({
                          ...draft,
                          parser: {
                            ...draft.parser,
                            max_text_chunk_chars: Number(e.target.value) || 1400,
                          },
                        });
                        setIsDirty(true);
                      }}
                    />
                  </div>
                </div>

                <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.parser.enable_page_skip}
                    onChange={(e) => {
                      setDraft({
                        ...draft,
                        parser: { ...draft.parser, enable_page_skip: e.target.checked },
                      });
                      setIsDirty(true);
                    }}
                    className="h-3.5 w-3.5 rounded accent-fg"
                  />
                  {t("settings.pageSkip")}
                </label>
              </section>

              <section className="pt-6 space-y-4">
                <div>
                  <h2 className="text-sm font-semibold text-fg">
                    {t("settings.retrievalTitle")}
                  </h2>
                  <p className="text-xs text-fg-muted">{t("settings.retrievalSub")}</p>
                </div>

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.fusionMode")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      value={draft.engine.default_fusion_mode}
                      onChange={(e) => {
                        setDraft({
                          ...draft,
                          engine: {
                            ...draft.engine,
                            default_fusion_mode: e.target.value as "potas" | "rrf",
                          },
                        });
                        setIsDirty(true);
                      }}
                    >
                      <option value="potas">{t("settings.fusionPotas")}</option>
                      <option value="rrf">{t("settings.fusionRrf")}</option>
                    </select>
                  </div>

                  <div className="flex items-end pb-1.5">
                    <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={draft.engine.default_tree_boost}
                        onChange={(e) => {
                          setDraft({
                            ...draft,
                            engine: { ...draft.engine, default_tree_boost: e.target.checked },
                          });
                          setIsDirty(true);
                        }}
                        className="h-3.5 w-3.5 rounded accent-fg"
                      />
                      {t("settings.treeBoost")}
                    </label>
                  </div>

                  <div className="flex items-end pb-1.5">
                    <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={draft.engine.default_async_embed}
                        onChange={(e) => {
                          setDraft({
                            ...draft,
                            engine: { ...draft.engine, default_async_embed: e.target.checked },
                          });
                          setIsDirty(true);
                        }}
                        className="h-3.5 w-3.5 rounded accent-fg"
                      />
                      {t("settings.asyncEmbed")}
                    </label>
                  </div>
                </div>
              </section>

              <section className="flex flex-wrap items-center justify-between gap-4 pt-6">
                <div className="flex items-center gap-2.5 text-xs text-fg-secondary">
                  <Database className="h-4 w-4 text-fg-muted" />
                  <span>
                    {t("settings.storageInfo", {
                      backend: health?.storage_backend ?? "sqlite",
                      count: health?.cas_blob_count ?? 0,
                      size: formatBytes(health?.cas_total_bytes ?? 0),
                    })}
                  </span>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={compactMutation.isPending}
                  onClick={() => compactMutation.mutate()}
                >
                  <RefreshCw
                    className={cn("h-3.5 w-3.5", compactMutation.isPending && "animate-spin")}
                  />
                  {t("settings.compactBtn", { collection: activeCollection })}
                </Button>
              </section>

              {/* Enterprise Pluggable Infrastructure Readiness (PostgreSQL / RustFS / Qdrant / Redis) */}
              <section className="pt-6 space-y-3">
                <div>
                  <h2 className="text-sm font-semibold text-fg">{t("infra.title")}</h2>
                  <p className="mt-0.5 text-xs text-fg-muted">{t("infra.subtitle")}</p>
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {infraItems.map((item) => (
                    <div
                      key={item.id}
                      className="rounded-xl border border-hairline bg-sidebar/25 p-3.5 space-y-1.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[13px] font-medium text-fg">{item.name}</span>
                        <Badge
                          className={cn(
                            "text-[10px]",
                            item.active
                              ? "border-delta-reused/35 bg-delta-reused/12 text-delta-reused"
                              : "text-fg-muted",
                          )}
                        >
                          {item.active ? t("infra.active") : t("infra.ready")}
                        </Badge>
                      </div>
                      <div className="text-[11px] text-fg-muted">{item.mode}</div>
                      <div className="truncate font-mono text-[10.5px] text-fg-secondary">
                        {item.endpoint}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          )}
        </TabsContent>

        {/* ==================== TAB 3: MCP (EXTERNAL + BUILT-IN HARNESSES) ==================== */}
        <TabsContent value="mcp" className="divide-y divide-hairline space-y-6">
          {/* Section A: External MCP Servers */}
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-fg">{t("mcp.externalTitle")}</h2>
                <p className="mt-0.5 text-xs text-fg-muted">{t("mcp.externalSub")}</p>
              </div>
              <Button
                variant={addMcpOpen ? "ghost" : "primary"}
                size="sm"
                onClick={() => setAddMcpOpen((v) => !v)}
              >
                <Plus
                  className={cn(
                    "h-3.5 w-3.5 transition-transform duration-200",
                    addMcpOpen && "rotate-45",
                  )}
                />
                {addMcpOpen ? t("shell.cancel") : t("mcp.addExternal")}
              </Button>
            </div>

            {/* Smooth Collapsible Add External MCP Form */}
            <Collapsible open={addMcpOpen}>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!mcpName.trim()) return;
                  createMcpMutation.mutate();
                }}
                className="rounded-xl border border-hairline bg-sidebar/40 p-4 space-y-3.5 mb-2"
              >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("mcp.extName")}
                    </label>
                    <Input
                      required
                      value={mcpName}
                      onChange={(e) => setMcpName(e.target.value)}
                      placeholder="e.g. GitHub / Notion / Context7"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("mcp.extTransport")}
                    </label>
                    <select
                      className={SELECT_CLS}
                      value={mcpTransport}
                      onChange={(e) => setMcpTransport(e.target.value as "http" | "stdio")}
                    >
                      <option value="http">Streamable HTTP / SSE</option>
                      <option value="stdio">Local Stdio Process</option>
                    </select>
                  </div>
                </div>

                {mcpTransport === "http" ? (
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label className="text-[11px] font-medium text-fg-secondary">
                        {t("mcp.extUrl")}
                      </label>
                      <Input
                        required
                        className="font-mono text-xs"
                        value={mcpUrl}
                        onChange={(e) => setMcpUrl(e.target.value)}
                        placeholder="https://mcp.example.com/mcp"
                      />
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-[11px] font-medium text-fg-secondary">
                        {t("mcp.extToken")}
                      </label>
                      <Input
                        type="password"
                        className="font-mono text-xs"
                        value={mcpToken}
                        onChange={(e) => setMcpToken(e.target.value)}
                        placeholder={t("settings.apiKeyOptional")}
                      />
                    </div>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <label className="text-[11px] font-medium text-fg-secondary">
                        {t("mcp.extCommand")}
                      </label>
                      <Input
                        required
                        className="font-mono text-xs"
                        value={mcpCommand}
                        onChange={(e) => setMcpCommand(e.target.value)}
                        placeholder="npx or uvx"
                      />
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-[11px] font-medium text-fg-secondary">
                        {t("mcp.extArgs")}
                      </label>
                      <Input
                        className="font-mono text-xs"
                        value={mcpArgsText}
                        onChange={(e) => setMcpArgsText(e.target.value)}
                        placeholder="-y @modelcontextprotocol/server-filesystem /tmp"
                      />
                    </div>
                  </div>
                )}

                <div className="flex justify-end gap-2">
                  <Button type="button" variant="ghost" size="sm" onClick={() => setAddMcpOpen(false)}>
                    {t("shell.cancel")}
                  </Button>
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    disabled={createMcpMutation.isPending}
                  >
                    {createMcpMutation.isPending && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    )}
                    {t("mcp.extSaveConnect")}
                  </Button>
                </div>
              </form>
            </Collapsible>

            {/* List of External MCP Servers */}
            {externalMcps.length === 0 ? (
              <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
                {t("mcp.externalEmpty")}
              </div>
            ) : (
              <div className="space-y-2">
                {externalMcps.map((srv) => {
                  const open = Boolean(expandedMcpIds[srv.id]);
                  const probing = testingMcpId === srv.id;
                  return (
                    <div
                      key={srv.id}
                      className="rounded-xl border border-hairline bg-sidebar/25 overflow-hidden"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <span
                            className={cn(
                              "h-2 w-2 shrink-0 rounded-full",
                              srv.status === "connected"
                                ? "bg-delta-reused"
                                : srv.status === "error"
                                  ? "bg-delta-danger"
                                  : "bg-fg-muted/50",
                            )}
                          />
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <span className="text-[13px] font-medium text-fg truncate">
                                {srv.name}
                              </span>
                              <Badge className="font-mono text-[10px] uppercase">
                                {srv.transport}
                              </Badge>
                              <span className="text-[11px] text-fg-muted">
                                {t("mcp.extToolCount", { count: srv.tools.length })}
                              </span>
                            </div>
                            <div className="truncate font-mono text-[11px] text-fg-muted">
                              {srv.transport === "http"
                                ? srv.url
                                : `${srv.command} ${srv.args.join(" ")}`.trim()}
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-1.5">
                          <label className="inline-flex items-center gap-1.5 px-2 text-xs text-fg-secondary cursor-pointer select-none">
                            <input
                              type="checkbox"
                              checked={srv.enabled}
                              onChange={(e) =>
                                toggleMcpMutation.mutate({
                                  id: srv.id,
                                  enabled: e.target.checked,
                                })
                              }
                              className="h-3.5 w-3.5 rounded accent-fg"
                            />
                            <span>{srv.enabled ? t("common.enabled") : t("common.disabled")}</span>
                          </label>

                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={probing}
                            onClick={() => handleTestExternalMcp(srv)}
                          >
                            {probing ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <Zap className="h-3 w-3" />
                            )}
                            {t("mcp.extProbe")}
                          </Button>

                          {srv.tools.length > 0 && (
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedMcpIds((prev) => ({ ...prev, [srv.id]: !prev[srv.id] }))
                              }
                              className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                            >
                              <ChevronDown
                                className={cn(
                                  "h-3.5 w-3.5 transition-transform duration-200",
                                  !open && "-rotate-90",
                                )}
                              />
                            </button>
                          )}

                          <button
                            type="button"
                            onClick={() => deleteMcpMutation.mutate(srv.id)}
                            className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>

                      {srv.last_error && (
                        <div className="border-t border-hairline bg-delta-danger/8 px-3.5 py-1.5 text-[11px] text-delta-danger">
                          {srv.last_error}
                        </div>
                      )}

                      <Collapsible open={open && srv.tools.length > 0}>
                        <div className="border-t border-hairline bg-canvas/60 px-3.5 py-2.5 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                          {srv.tools.map((tool) => (
                            <div
                              key={tool.name}
                              className="rounded-md bg-sidebar/50 px-2.5 py-1.5 text-[11px]"
                            >
                              <div className="font-mono font-medium text-fg">{tool.name}</div>
                              {tool.description && (
                                <p className="line-clamp-2 text-fg-muted mt-0.5">
                                  {tool.description}
                                </p>
                              )}
                            </div>
                          ))}
                        </div>
                      </Collapsible>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Section B: Expose DeltaRAG to External AI Clients */}
          {mcpCfg?.harnesses && mcpCfg.harnesses.length > 0 && (
            <section className="pt-6 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-fg">{t("mcp.quickInstall")}</h2>
                  <p className="mt-0.5 text-xs text-fg-muted">{t("mcp.quickInstallHint")}</p>
                </div>
                {mcpCfg.shared_db_credentials && (
                  <Badge className="border-delta-reused/30 bg-delta-reused/10 text-[10px] text-delta-reused">
                    <CheckCircle2 className="h-3 w-3" />
                    {t("settings.mcpSharedNote")}
                  </Badge>
                )}
              </div>

              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                {mcpCfg.harnesses.map((h) => (
                  <div
                    key={h.id}
                    className="flex flex-col justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 p-3.5 hover:border-hairline-strong transition-colors"
                  >
                    <div className="flex items-center gap-2.5">
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-canvas text-fg">
                        <HarnessLogo id={h.id} className="h-4.5 w-4.5" />
                      </div>
                      <div className="min-w-0">
                        <div className="text-[13px] font-medium text-fg">{h.name}</div>
                        <div className="truncate font-mono text-[10px] text-fg-muted">
                          {h.config_path
                            ? h.config_path.replace(/^\/Users\/[^/]+/, "~")
                            : h.kind === "cli"
                              ? "CLI"
                              : "Deep Link"}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-1.5">
                      {h.deeplink && (
                        <a
                          href={h.deeplink}
                          className="inline-flex h-7 flex-1 items-center justify-center gap-1.5 rounded-md bg-accent px-2.5 text-xs font-medium text-accent-fg hover:opacity-90 transition-opacity"
                        >
                          <ExternalLink className="h-3 w-3" />
                          {t("mcp.openApp")}
                        </a>
                      )}
                      {h.can_local_install && (
                        <Button
                          variant={h.deeplink ? "secondary" : "primary"}
                          size="sm"
                          className="flex-1"
                          disabled={installingHarness === h.id}
                          onClick={() => handleLocalHarnessInstall(h)}
                        >
                          {installingHarness === h.id ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <FolderCheck className="h-3 w-3" />
                          )}
                          {t("mcp.writeConfig")}
                        </Button>
                      )}
                      {h.cli_command && (
                        <Button
                          variant="secondary"
                          size="sm"
                          className="flex-1"
                          onClick={() => handleCopyCli(h)}
                        >
                          <Terminal className="h-3 w-3" />
                          {t("mcp.copyCli")}
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Section C: Collapsible Manual JSON & Built-in Tools Reference */}
          <section className="pt-6 space-y-3">
            <button
              type="button"
              onClick={() => setManualMcpOpen((v) => !v)}
              className="flex w-full items-center justify-between text-left cursor-pointer group"
            >
              <div>
                <h2 className="text-sm font-semibold text-fg">{t("mcp.manualConfig")}</h2>
                <p className="text-xs text-fg-muted">{t("settings.mcpSub")}</p>
              </div>
              <ChevronDown
                className={cn(
                  "h-4 w-4 text-fg-muted transition-transform duration-200 group-hover:text-fg",
                  !manualMcpOpen && "-rotate-90",
                )}
              />
            </button>

            <Collapsible open={manualMcpOpen}>
              <div className="space-y-4 pt-2">
                <Tabs defaultValue="stdio">
                  <TabsList>
                    <TabsTrigger value="stdio">
                      <Terminal className="h-3.5 w-3.5" /> {t("settings.mcpStdio")}
                    </TabsTrigger>
                    <TabsTrigger value="http">{t("settings.mcpHttp")}</TabsTrigger>
                  </TabsList>

                  <TabsContent value="stdio" className="mt-3">
                    <div className="relative">
                      <pre className="overflow-x-auto rounded-lg border border-hairline bg-sidebar/30 p-3.5 font-mono text-xs leading-relaxed text-fg-secondary">
                        {JSON.stringify(mcpCfg?.stdio ?? {}, null, 2)}
                      </pre>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="absolute right-2.5 top-2.5"
                        onClick={() => copyJson("stdio", mcpCfg?.stdio)}
                      >
                        {copiedKey === "stdio" ? (
                          <Check className="h-3.5 w-3.5 text-delta-reused" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                        {copiedKey === "stdio" ? t("settings.copied") : t("settings.copy")}
                      </Button>
                    </div>
                  </TabsContent>

                  <TabsContent value="http" className="mt-3 space-y-2">
                    <div className="rounded-md border border-hairline bg-sidebar/40 px-3 py-2 font-mono text-[11px] text-fg-secondary">
                      uv run deltarag-mcp --transport streamable-http --port 8001
                    </div>
                    <div className="relative">
                      <pre className="overflow-x-auto rounded-lg border border-hairline bg-sidebar/30 p-3.5 font-mono text-xs leading-relaxed text-fg-secondary">
                        {JSON.stringify(mcpCfg?.streamable_http ?? {}, null, 2)}
                      </pre>
                      <Button
                        variant="secondary"
                        size="sm"
                        className="absolute right-2.5 top-2.5"
                        onClick={() => copyJson("http", mcpCfg?.streamable_http)}
                      >
                        {copiedKey === "http" ? (
                          <Check className="h-3.5 w-3.5 text-delta-reused" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                        {copiedKey === "http" ? t("settings.copied") : t("settings.copy")}
                      </Button>
                    </div>
                  </TabsContent>
                </Tabs>

                <div className="pt-1">
                  <div className="mb-2.5 text-[11px] font-medium uppercase tracking-wider text-fg-muted">
                    {t("settings.mcpTools", { count: mcpCfg?.tools.length ?? 6 })}
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {(mcpCfg?.tools ?? []).map((tool) => (
                      <div
                        key={tool.name}
                        className="rounded-lg border border-hairline bg-sidebar/20 p-3 space-y-1.5"
                      >
                        <div className="font-mono text-xs font-semibold text-fg">{tool.name}</div>
                        <p className="text-[11.5px] leading-relaxed text-fg-muted">
                          {tool.description}
                        </p>
                        <div className="flex flex-wrap gap-1 pt-0.5">
                          {tool.params.map((pm) => (
                            <Badge key={pm} className="font-mono text-[10px]">
                              {pm}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </Collapsible>
          </section>
        </TabsContent>

        {/* ==================== TAB 4: SKILLS ==================== */}
        <TabsContent value="skills" className="divide-y divide-hairline space-y-6">
          {/* Custom Skills (Upload + Manual Create) */}
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-fg">{t("skills.customTitle")}</h2>
                <p className="mt-0.5 text-xs text-fg-muted">{t("skills.customSub")}</p>
              </div>
              <div className="flex items-center gap-2">
                <input
                  ref={skillFileRef}
                  type="file"
                  accept=".md,.markdown,.txt,.json"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) uploadSkillMutation.mutate(f);
                    e.target.value = "";
                  }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={uploadSkillMutation.isPending}
                  onClick={() => skillFileRef.current?.click()}
                >
                  {uploadSkillMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Upload className="h-3.5 w-3.5" />
                  )}
                  {t("skills.uploadBtn")}
                </Button>
                <Button
                  variant={addSkillOpen ? "ghost" : "primary"}
                  size="sm"
                  onClick={() => setAddSkillOpen((v) => !v)}
                >
                  <Plus
                    className={cn(
                      "h-3.5 w-3.5 transition-transform duration-200",
                      addSkillOpen && "rotate-45",
                    )}
                  />
                  {addSkillOpen ? t("shell.cancel") : t("skills.createBtn")}
                </Button>
              </div>
            </div>

            <Collapsible open={addSkillOpen}>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!skillName.trim() || !skillPrompt.trim()) return;
                  createSkillMutation.mutate();
                }}
                className="rounded-xl border border-hairline bg-sidebar/40 p-4 space-y-3 mb-2"
              >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("skills.nameLabel")}
                    </label>
                    <Input
                      required
                      value={skillName}
                      onChange={(e) => setSkillName(e.target.value)}
                      placeholder={t("skills.namePlaceholder")}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("skills.descLabel")}
                    </label>
                    <Input
                      value={skillDesc}
                      onChange={(e) => setSkillDesc(e.target.value)}
                      placeholder={t("skills.descPlaceholder")}
                    />
                  </div>
                </div>
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">
                    {t("skills.promptLabel")}
                  </label>
                  <Textarea
                    required
                    rows={4}
                    value={skillPrompt}
                    onChange={(e) => setSkillPrompt(e.target.value)}
                    placeholder={t("skills.promptPlaceholder")}
                    className="font-mono text-xs"
                  />
                </div>
                <div className="flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => setAddSkillOpen(false)}
                  >
                    {t("shell.cancel")}
                  </Button>
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    disabled={createSkillMutation.isPending}
                  >
                    {createSkillMutation.isPending && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    )}
                    {t("skills.saveBtn")}
                  </Button>
                </div>
              </form>
            </Collapsible>

            {(skillsData?.custom ?? []).length === 0 ? (
              <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
                {t("skills.customEmpty")}
              </div>
            ) : (
              <div className="space-y-2">
                {(skillsData?.custom ?? []).map((sk) => {
                  const open = Boolean(expandedSkillIds[sk.id]);
                  return (
                    <div
                      key={sk.id}
                      className="rounded-xl border border-hairline bg-sidebar/25 overflow-hidden"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                          }
                          className="flex items-center gap-2.5 text-left min-w-0 flex-1 cursor-pointer"
                        >
                          <FileCode2 className="h-4 w-4 shrink-0 text-fg-muted" />
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <span className="text-[13px] font-medium text-fg truncate">
                                {sk.name}
                              </span>
                              {sk.source_filename && (
                                <Badge className="font-mono text-[10px]">
                                  {sk.source_filename}
                                </Badge>
                              )}
                            </div>
                            {sk.description && (
                              <div className="truncate text-[11.5px] text-fg-muted">
                                {sk.description}
                              </div>
                            )}
                          </div>
                        </button>

                        <div className="flex items-center gap-1.5">
                          <label className="inline-flex items-center gap-1.5 px-2 text-xs text-fg-secondary cursor-pointer select-none">
                            <input
                              type="checkbox"
                              checked={sk.enabled}
                              onChange={(e) =>
                                toggleSkillMutation.mutate({
                                  id: sk.id,
                                  enabled: e.target.checked,
                                })
                              }
                              className="h-3.5 w-3.5 rounded accent-fg"
                            />
                            <span>{sk.enabled ? t("common.enabled") : t("common.disabled")}</span>
                          </label>

                          <button
                            type="button"
                            onClick={() =>
                              setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                            }
                            className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                          >
                            <ChevronDown
                              className={cn(
                                "h-3.5 w-3.5 transition-transform duration-200",
                                !open && "-rotate-90",
                              )}
                            />
                          </button>

                          <button
                            type="button"
                            onClick={() => deleteSkillMutation.mutate(sk.id)}
                            className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>

                      <Collapsible open={open}>
                        <pre className="border-t border-hairline bg-canvas/70 px-3.5 py-2.5 text-[11.5px] leading-relaxed text-fg-secondary whitespace-pre-wrap font-mono max-h-56 overflow-y-auto">
                          {sk.prompt}
                        </pre>
                      </Collapsible>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Built-in Skills */}
          <section className="pt-6 space-y-3">
            <div>
              <h2 className="text-sm font-semibold text-fg">{t("skills.builtinTitle")}</h2>
              <p className="mt-0.5 text-xs text-fg-muted">{t("skills.builtinSub")}</p>
            </div>
            <div className="space-y-2">
              {(skillsData?.builtin ?? []).map((sk) => {
                const open = Boolean(expandedSkillIds[sk.id]);
                return (
                  <div
                    key={sk.id}
                    className="rounded-xl border border-hairline bg-sidebar/20 overflow-hidden"
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedSkillIds((prev) => ({ ...prev, [sk.id]: !prev[sk.id] }))
                      }
                      className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left hover:bg-muted/40 transition-colors cursor-pointer"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-[13px] font-medium text-fg">
                            {locale === "zh" ? sk.name_zh : sk.name_en}
                          </span>
                          <Badge className="text-[10px]">{t("skills.builtinBadge")}</Badge>
                        </div>
                        <div className="text-[11.5px] text-fg-muted mt-0.5">
                          {locale === "zh" ? sk.desc_zh : sk.desc_en}
                        </div>
                      </div>
                      <ChevronDown
                        className={cn(
                          "h-3.5 w-3.5 shrink-0 text-fg-muted transition-transform duration-200",
                          !open && "-rotate-90",
                        )}
                      />
                    </button>
                    <Collapsible open={open}>
                      <pre className="border-t border-hairline bg-canvas/70 px-3.5 py-2.5 text-[11.5px] leading-relaxed text-fg-secondary whitespace-pre-wrap font-mono">
                        {sk.prompt}
                      </pre>
                    </Collapsible>
                  </div>
                );
              })}
            </div>
          </section>
        </TabsContent>

        {/* ==================== TAB 5: MULTI-TENANT & RBAC ==================== */}
        <TabsContent value="rbac" className="divide-y divide-hairline space-y-6">
          {/* Role Matrix Summary */}
          <section className="space-y-3">
            <div>
              <h2 className="text-sm font-semibold text-fg">{t("rbac.title")}</h2>
              <p className="mt-0.5 text-xs text-fg-muted">{t("rbac.subtitle")}</p>
            </div>
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              {[
                { role: "Admin", desc: t("rbac.roleAdminDesc"), cls: "text-delta-reused" },
                { role: "Member", desc: t("rbac.roleMemberDesc"), cls: "text-delta-shifted" },
                { role: "Viewer", desc: t("rbac.roleViewerDesc"), cls: "text-fg-secondary" },
                { role: "Pending", desc: t("rbac.rolePendingDesc"), cls: "text-delta-inserted" },
              ].map((r) => (
                <div
                  key={r.role}
                  className="rounded-xl border border-hairline bg-sidebar/25 p-3 space-y-1"
                >
                  <div className={cn("font-mono text-xs font-semibold", r.cls)}>{r.role}</div>
                  <p className="text-[11px] leading-relaxed text-fg-muted">{r.desc}</p>
                </div>
              ))}
            </div>
          </section>

          {/* Login & Signup Security Policy (Admin control) */}
          <section className="pt-6 space-y-4">
            <h2 className="text-sm font-semibold text-fg">{t("rbac.policyTitle")}</h2>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
              <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowOpenSignup}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) =>
                    updatePolicyMutation.mutate({ allow_open_signup: e.target.checked })
                  }
                  className="h-3.5 w-3.5 rounded accent-fg"
                />
                {t("rbac.allowOpenSignup")}
              </label>

              <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowWorkspaceCreation}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) =>
                    updatePolicyMutation.mutate({ allow_workspace_creation: e.target.checked })
                  }
                  className="h-3.5 w-3.5 rounded accent-fg"
                />
                {t("rbac.allowWorkspaceCreation")}
              </label>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="space-y-1">
                <label className="text-xs text-fg-secondary">{t("rbac.defaultRole")}</label>
                <select
                  className="h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-xs text-fg"
                  value={defaultSignupRole}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) =>
                    updatePolicyMutation.mutate({ default_signup_role: e.target.value })
                  }
                >
                  <option value="member">member</option>
                  <option value="viewer">viewer</option>
                  <option value="pending">pending (approval)</option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="text-xs text-fg-secondary">{t("rbac.minPasswordLen")}</label>
                <select
                  className="h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-xs text-fg"
                  value={minPasswordLength}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) =>
                    updatePolicyMutation.mutate({ min_password_length: Number(e.target.value) })
                  }
                >
                  <option value={6}>6</option>
                  <option value={8}>8</option>
                  <option value={10}>10</option>
                  <option value={12}>12</option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="text-xs text-fg-secondary">{t("rbac.sessionTtl")}</label>
                <select
                  className="h-8 w-full rounded-md border border-hairline bg-canvas px-2.5 text-xs text-fg"
                  value={sessionTtlHours}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) =>
                    updatePolicyMutation.mutate({ session_ttl_hours: Number(e.target.value) })
                  }
                >
                  <option value={24}>24h (1d)</option>
                  <option value={72}>72h (3d)</option>
                  <option value={168}>168h (7d)</option>
                  <option value={720}>720h (30d)</option>
                </select>
              </div>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                const domains = domainsDraft
                  .split(",")
                  .map((d) => d.trim().toLowerCase().replace(/^@/, ""))
                  .filter(Boolean);
                updatePolicyMutation.mutate({ allowed_email_domains: domains });
              }}
              className="space-y-1.5"
            >
              <label className="text-xs text-fg-secondary">{t("rbac.allowedDomains")}</label>
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  value={domainsDraft}
                  disabled={rbacInitialized && currentUser?.role !== "admin"}
                  onChange={(e) => setDomainsDraft(e.target.value)}
                  placeholder={t("rbac.allowedDomainsPlaceholder")}
                  className="max-w-md"
                />
                <Button
                  type="submit"
                  variant="secondary"
                  size="sm"
                  disabled={
                    (rbacInitialized && currentUser?.role !== "admin") ||
                    updatePolicyMutation.isPending
                  }
                >
                  {t("rbac.saveDomains")}
                </Button>
              </div>
            </form>
          </section>

          {/* Tenant Workspaces */}
          <section className="pt-6 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
                  <Building2 className="h-4 w-4 text-fg-muted" />
                  {t("rbac.workspaces")} ({tenants.length})
                </h2>
                <p className="mt-0.5 text-xs text-fg-muted">{t("rbac.workspacesSub")}</p>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {tenants.map((tn) => (
                <div
                  key={tn.tenant_id}
                  className="flex items-center justify-between rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-medium text-fg">{tn.name}</div>
                    <div className="truncate font-mono text-[10.5px] text-fg-muted">
                      {tn.slug}
                    </div>
                  </div>
                  <Badge className="font-mono text-[10px] uppercase">{tn.plan}</Badge>
                </div>
              ))}
            </div>

            {(!rbacInitialized || currentUser?.role === "admin") && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (newTenantName.trim()) createTenantMutation.mutate();
                }}
                className="flex flex-wrap items-center gap-2 pt-1"
              >
                <Input
                  value={newTenantName}
                  onChange={(e) => setNewTenantName(e.target.value)}
                  placeholder={t("rbac.newTenantPlaceholder")}
                  className="max-w-xs"
                />
                <select
                  className="h-8 rounded-md border border-hairline bg-canvas px-2.5 text-xs text-fg"
                  value={newTenantPlan}
                  onChange={(e) =>
                    setNewTenantPlan(e.target.value as "personal" | "team" | "enterprise")
                  }
                >
                  <option value="personal">personal</option>
                  <option value="team">team</option>
                  <option value="enterprise">enterprise</option>
                </select>
                <Button
                  type="submit"
                  variant="secondary"
                  size="sm"
                  disabled={!newTenantName.trim() || createTenantMutation.isPending}
                >
                  <Plus className="h-3.5 w-3.5" />
                  {t("rbac.createTenant")}
                </Button>
              </form>
            )}
          </section>

          {/* Users & Role Management */}
          <section className="pt-6 space-y-3">
            <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
              <Users className="h-4 w-4 text-fg-muted" />
              {t("rbac.usersTitle")} ({adminUsers.length})
            </h2>

            {adminUsers.length === 0 ? (
              <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
                {t("rbac.usersEmpty")}
              </div>
            ) : (
              <div className="space-y-2">
                {adminUsers.map((u) => (
                  <div
                    key={u.user_id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                        style={{ backgroundColor: u.avatar_color }}
                      >
                        {u.username.slice(0, 2).toUpperCase()}
                      </div>
                      <div className="min-w-0">
                        <div className="text-[13px] font-medium text-fg truncate">
                          {u.username}
                        </div>
                        <div className="text-[11px] text-fg-muted truncate">{u.email}</div>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <select
                        value={u.role}
                        disabled={rbacInitialized && currentUser?.role !== "admin"}
                        onChange={(e) =>
                          updateUserMutation.mutate({
                            userId: u.user_id,
                            role: e.target.value as UserRole,
                          })
                        }
                        className="h-7 rounded-md border border-hairline bg-canvas px-2 font-mono text-xs text-fg"
                      >
                        <option value="admin">admin</option>
                        <option value="member">member</option>
                        <option value="viewer">viewer</option>
                        <option value="pending">pending</option>
                      </select>

                      <label className="inline-flex items-center gap-1.5 text-xs text-fg-secondary cursor-pointer">
                        <input
                          type="checkbox"
                          checked={u.is_active}
                          disabled={rbacInitialized && currentUser?.role !== "admin"}
                          onChange={(e) =>
                            updateUserMutation.mutate({
                              userId: u.user_id,
                              is_active: e.target.checked,
                            })
                          }
                          className="h-3.5 w-3.5 rounded accent-fg"
                        />
                        <span>{u.is_active ? t("common.enabled") : t("common.disabled")}</span>
                      </label>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </TabsContent>
      </Tabs>
    </div>
  );
}

/* ---------------- Per-Role Provider Section (Flat Single-Plane) ---------------- */

interface RoleConfigSectionProps {
  role: RoleKey;
  title: string;
  subtitle: string;
  draft: RoleDraft;
  serverView: SystemSettingsResponse[RoleKey];
  resolvedApiKey?: string;
  adminToken?: string;
  providers: { value: string; label: string }[];
  hideKeyInput: boolean;
  showKey: boolean;
  onToggleShowKey: () => void;
  onChange: (patch: Partial<RoleDraft>) => void;
  onTest: () => void;
  testing: boolean;
  testResult?: TestConnectionResponse;
}

function RoleConfigSection({
  role,
  title,
  subtitle,
  draft,
  serverView,
  resolvedApiKey,
  adminToken,
  providers,
  hideKeyInput,
  showKey,
  onToggleShowKey,
  onChange,
  onTest,
  testing,
  testResult,
}: RoleConfigSectionProps) {
  const { t } = useI18n();
  const isDisabled = draft.provider === "none";
  const isMock = draft.provider === "mock";
  const needsEndpoint = !isDisabled && !isMock;

  return (
    <section className="pt-6 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-fg">{title}</h2>
            {serverView.has_api_key && needsEndpoint && !draft.clear_api_key && (
              <Badge className="border-delta-reused/30 bg-delta-reused/10 font-mono text-[10px] text-delta-reused">
                {serverView.api_key_source === "ui"
                  ? `${t("settings.savedBadge")}: ${serverView.api_key_masked}`
                  : `${t("settings.envBadge")}: ${serverView.api_key_masked}`}
              </Badge>
            )}
            {draft.clear_api_key && (
              <Badge className="border-delta-danger/30 bg-delta-danger/10 text-[10px] text-delta-danger">
                {t("settings.willClear")}
              </Badge>
            )}
          </div>
          <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>
        </div>

        <Button variant="secondary" size="sm" disabled={testing} onClick={onTest}>
          {testing ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Zap className="h-3.5 w-3.5" />
          )}
          {testing ? t("settings.testing") : t("settings.test")}
        </Button>
      </div>

      {testResult && (
        <div
          className={cn(
            "flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs",
            testResult.ok
              ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
              : "border-delta-danger/30 bg-delta-danger/10 text-delta-danger",
          )}
        >
          <span className="flex items-center gap-1.5 font-medium">
            {testResult.ok ? (
              <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
            ) : (
              <XCircle className="h-3.5 w-3.5 shrink-0" />
            )}
            <span className="break-all">{testResult.detail}</span>
          </span>
          <span className="shrink-0 font-mono text-[11px]">
            {formatMs(testResult.latency_ms)}
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">
            {t("settings.provider")}
          </label>
          <select
            className={SELECT_CLS}
            value={draft.provider}
            onChange={(e) => {
              const p = e.target.value;
              const patch: Partial<RoleDraft> = { provider: p };
              if (p === "dashscope") {
                patch.base_url = "https://dashscope.aliyuncs.com/api/v1";
                patch.model = role === "embedding" ? "qwen3-vl-embedding" : "qwen3-vl-rerank";
                patch.supports_vision = true;
              } else if (p === "vllm") {
                patch.base_url =
                  role === "embedding" ? "http://127.0.0.1:8001/v1" : "http://127.0.0.1:8002/v1";
                patch.supports_vision = role !== "llm";
              } else if (p === "mock") {
                patch.base_url = "local://mock";
                patch.supports_vision = true;
              } else if (p === "openai_compat") {
                patch.supports_vision = false;
              }
              onChange(patch);
            }}
          >
            {providers.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">
            {t("settings.model")}
          </label>
          <ModelCombobox
            role={role}
            provider={draft.provider}
            baseUrl={draft.base_url}
            apiKey={resolvedApiKey}
            adminToken={adminToken}
            value={draft.model}
            disabled={isDisabled}
            fallbackModels={FALLBACK_MODELS[role]}
            onChange={(model) => onChange({ model })}
          />
        </div>

        {role === "embedding" && (
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.dimensions")}
            </label>
            <select
              className={SELECT_CLS}
              value={draft.dimensions}
              onChange={(e) => onChange({ dimensions: Number(e.target.value) })}
            >
              <option value={1024}>{t("settings.dimRec")}</option>
              <option value={512}>512</option>
              <option value={768}>768</option>
              <option value={1536}>1536</option>
              <option value={2048}>2048</option>
            </select>
          </div>
        )}

        {role === "reranker" && (
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.topN")}
            </label>
            <Input
              type="number"
              min={2}
              max={50}
              disabled={isDisabled}
              value={draft.top_n_candidates}
              onChange={(e) => onChange({ top_n_candidates: Number(e.target.value) || 12 })}
            />
          </div>
        )}

        {role === "llm" && (
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.defaultUtilityModel")}
            </label>
            <ModelCombobox
              role="llm"
              provider={draft.provider}
              baseUrl={draft.base_url}
              apiKey={resolvedApiKey}
              adminToken={adminToken}
              value={draft.default_model}
              disabled={isDisabled}
              fallbackModels={FALLBACK_MODELS.llm}
              placeholder={t("settings.defaultUtilityPlaceholder")}
              onChange={(default_model) => onChange({ default_model })}
            />
          </div>
        )}
      </div>

      {role === "llm" && !isDisabled && (
        <p className="text-[11px] text-fg-muted -mt-1.5">
          {t("settings.defaultUtilityHint")}
        </p>
      )}

      <Collapsible open={needsEndpoint}>
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 pt-0.5">
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.baseUrl")}
            </label>
            <Input
              className="font-mono text-xs"
              value={draft.base_url}
              onChange={(e) => onChange({ base_url: e.target.value })}
              placeholder="https://dashscope.aliyuncs.com/api/v1"
            />
          </div>

          {!hideKeyInput && (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("settings.apiKey")}
                </label>
                {serverView.api_key_source === "ui" && !draft.clear_api_key && (
                  <button
                    type="button"
                    onClick={() => onChange({ api_key: "", clear_api_key: true })}
                    className="inline-flex items-center gap-1 text-[11px] text-delta-danger hover:underline cursor-pointer"
                  >
                    <Trash2 className="h-3 w-3" /> {t("settings.clearKey")}
                  </button>
                )}
              </div>
              <div className="relative">
                <Input
                  type={showKey ? "text" : "password"}
                  autoComplete="off"
                  spellCheck={false}
                  className="pr-9 font-mono text-xs"
                  value={draft.api_key}
                  onChange={(e) => onChange({ api_key: e.target.value, clear_api_key: false })}
                  placeholder={
                    serverView.has_api_key && !draft.clear_api_key
                      ? t("settings.apiKeySavedPlaceholder", { mask: serverView.api_key_masked })
                      : draft.provider === "vllm"
                        ? t("settings.apiKeyOptional")
                        : t("settings.apiKeyPlaceholder")
                  }
                />
                <button
                  type="button"
                  onClick={onToggleShowKey}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg cursor-pointer"
                >
                  {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                </button>
              </div>
            </div>
          )}
        </div>
      </Collapsible>

      {role !== "llm" && !isDisabled && (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-xs">
          <label className="flex items-center gap-2 text-fg-secondary cursor-pointer select-none">
            <input
              type="checkbox"
              checked={draft.supports_vision}
              disabled={draft.provider === "openai_compat"}
              onChange={(e) => onChange({ supports_vision: e.target.checked })}
              className="h-3.5 w-3.5 rounded accent-fg"
            />
            {t("settings.enableVision")}
          </label>
          {draft.provider === "openai_compat" && (
            <span className="text-[11px] text-fg-muted">{t("settings.visionUnsupported")}</span>
          )}
        </div>
      )}
    </section>
  );
}
