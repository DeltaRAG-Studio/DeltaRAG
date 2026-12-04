import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Cloud,
  Copy,
  Cpu,
  Database,
  ExternalLink,
  Eye,
  EyeOff,
  FolderCheck,
  KeyRound,
  Layers,
  Loader2,
  Plug,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Sliders,
  Sparkles,
  Terminal,
  Trash2,
  XCircle,
  Zap,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type {
  EngineDefaultsView,
  McpHarnessItem,
  ParserSettingsView,
  SystemSettingsResponse,
  SystemSettingsUpdateRequest,
  TestConnectionResponse,
} from "@/api/types";
import { HarnessLogo } from "@/components/mcp/HarnessLogos";
import {
  Badge,
  Button,
  Card,
  Input,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn, formatBytes, formatMs } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

type PresetId = "dashscope" | "vllm" | "openai_compat" | "mock";
type RoleKey = "embedding" | "reranker" | "llm";

interface RoleDraft {
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
  clear_api_key: boolean;
  dimensions: number;
  supports_vision: boolean;
  batch_size: number;
  top_n_candidates: number;
  timeout_seconds: number;
}

interface SettingsDraft {
  embedding: RoleDraft;
  reranker: RoleDraft;
  llm: RoleDraft;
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
      base_url: s.llm.base_url,
      api_key: "",
      clear_api_key: false,
      dimensions: 1024,
      supports_vision: false,
      batch_size: 8,
      top_n_candidates: 12,
      timeout_seconds: s.llm.timeout_seconds,
    },
    parser: { ...s.parser },
    engine: { ...s.engine },
  };
}

export function SettingsMcpPage() {
  const queryClient = useQueryClient();
  const { activeCollection } = useWorkspaceStore();
  const { t } = useI18n();

  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [adminToken, setAdminToken] = useState<string>("");
  const [draft, setDraft] = useState<SettingsDraft | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [shareApiKey, setShareApiKey] = useState(true);
  const [sharedKeyInput, setSharedKeyInput] = useState("");
  const [showKey, setShowKey] = useState<Record<string, boolean>>({});
  const [testResults, setTestResults] = useState<Partial<Record<RoleKey, TestConnectionResponse>>>(
    {},
  );
  const [testingRole, setTestingRole] = useState<RoleKey | null>(null);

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
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const compactMutation = useMutation({
    mutationFn: () => api.compactCollection(activeCollection),
    onSuccess: (res) => toast.success(t("overview.compacted", { ms: formatMs(res.elapsed_ms) })),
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
        base_url: draft.llm.base_url,
        api_key: resolveKeyForRole("llm"),
        clear_api_key: draft.llm.clear_api_key,
        timeout_seconds: draft.llm.timeout_seconds,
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
    <div className="mx-auto max-w-5xl space-y-6 p-6">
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
        <Card className="border-delta-inserted/40 bg-delta-inserted/8 p-3.5">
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
        </Card>
      )}

      <Tabs defaultValue="providers" className="space-y-5">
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
        </TabsList>

        {/* ==================== TAB 1: MODELS ==================== */}
        <TabsContent value="providers" className="space-y-5">
          {loadingSettings || !draft || !settings ? (
            <Card className="flex items-center justify-center gap-2 p-10 text-xs text-fg-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t("settings.loading")}
            </Card>
          ) : (
            <>
              {/* Presets */}
              <div className="space-y-2">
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
                          "group flex flex-col items-start gap-1.5 rounded-lg border p-3.5 text-left transition-all cursor-pointer",
                          active
                            ? "border-fg/40 bg-elevated ring-1 ring-fg/15"
                            : "border-hairline bg-card hover:border-hairline-strong hover:bg-elevated/60",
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
              </div>

              {/* Shared API Key */}
              {draft.embedding.provider !== "mock" && (
                <Card className="p-4 space-y-3">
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

                  {shareApiKey && (
                    <div className="relative max-w-lg">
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
                  )}
                </Card>
              )}

              {/* Role 1: Embedding */}
              <RoleConfigCard
                role="embedding"
                title={t("settings.roleEmbedding")}
                subtitle={t("settings.roleEmbeddingSub")}
                draft={draft.embedding}
                serverView={settings.embedding}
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
              <RoleConfigCard
                role="reranker"
                title={t("settings.roleReranker")}
                subtitle={t("settings.roleRerankerSub")}
                draft={draft.reranker}
                serverView={settings.reranker}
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

              {/* Role 3: Optional Chat Model */}
              <RoleConfigCard
                role="llm"
                title={t("settings.roleLlm")}
                subtitle={t("settings.roleLlmSub")}
                draft={draft.llm}
                serverView={settings.llm}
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
            </>
          )}
        </TabsContent>

        {/* ==================== TAB 2: ENGINE & PARSER ==================== */}
        <TabsContent value="engine" className="space-y-5">
          {draft && (
            <>
              <Card className="p-5 space-y-4">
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
              </Card>

              <Card className="p-5 space-y-4">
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
              </Card>

              <Card className="flex flex-wrap items-center justify-between gap-4 p-4">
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
              </Card>
            </>
          )}
        </TabsContent>

        {/* ==================== TAB 3: MCP ==================== */}
        <TabsContent value="mcp" className="space-y-5">
          {/* One-Click Client Setup Grid with Brand Logos */}
          {mcpCfg?.harnesses && mcpCfg.harnesses.length > 0 && (
            <Card className="p-5 space-y-4">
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
                    className="flex flex-col justify-between gap-3 rounded-lg border border-hairline bg-canvas p-3.5 hover:border-hairline-strong transition-colors"
                  >
                    <div className="flex items-center gap-2.5">
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-hairline bg-card text-fg">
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
            </Card>
          )}

          {/* Manual JSON Config + Tools Catalog */}
          <Card className="p-5 space-y-4">
            <div className="space-y-1">
              <h2 className="text-sm font-semibold text-fg">{t("mcp.manualConfig")}</h2>
              <p className="text-xs text-fg-muted">{t("settings.mcpSub")}</p>
            </div>

            <Tabs defaultValue="stdio">
              <TabsList>
                <TabsTrigger value="stdio">
                  <Terminal className="h-3.5 w-3.5" /> {t("settings.mcpStdio")}
                </TabsTrigger>
                <TabsTrigger value="http">{t("settings.mcpHttp")}</TabsTrigger>
              </TabsList>

              <TabsContent value="stdio" className="mt-3">
                <div className="relative">
                  <pre className="overflow-x-auto rounded-lg border border-hairline bg-canvas p-3.5 font-mono text-xs leading-relaxed text-fg-secondary">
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
                <div className="rounded-md border border-hairline bg-sidebar px-3 py-2 font-mono text-[11px] text-fg-secondary">
                  uv run deltarag-mcp --transport streamable-http --port 8001
                </div>
                <div className="relative">
                  <pre className="overflow-x-auto rounded-lg border border-hairline bg-canvas p-3.5 font-mono text-xs leading-relaxed text-fg-secondary">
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

            <div className="pt-2">
              <div className="mb-2.5 text-[11px] font-medium uppercase tracking-wider text-fg-muted">
                {t("settings.mcpTools", { count: mcpCfg?.tools.length ?? 6 })}
              </div>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {(mcpCfg?.tools ?? []).map((tool) => (
                  <div
                    key={tool.name}
                    className="rounded-md border border-hairline bg-canvas p-3 space-y-1.5"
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
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

/* ---------------- Per-Role Provider Card ---------------- */

interface RoleConfigCardProps {
  role: RoleKey;
  title: string;
  subtitle: string;
  draft: RoleDraft;
  serverView: SystemSettingsResponse[RoleKey];
  providers: { value: string; label: string }[];
  hideKeyInput: boolean;
  showKey: boolean;
  onToggleShowKey: () => void;
  onChange: (patch: Partial<RoleDraft>) => void;
  onTest: () => void;
  testing: boolean;
  testResult?: TestConnectionResponse;
}

function RoleConfigCard({
  role,
  title,
  subtitle,
  draft,
  serverView,
  providers,
  hideKeyInput,
  showKey,
  onToggleShowKey,
  onChange,
  onTest,
  testing,
  testResult,
}: RoleConfigCardProps) {
  const { t } = useI18n();
  const isDisabled = draft.provider === "none";
  const isMock = draft.provider === "mock";
  const needsEndpoint = !isDisabled && !isMock;

  return (
    <Card className="p-5 space-y-4">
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
          <Input
            disabled={isDisabled}
            className="font-mono text-xs"
            value={draft.model}
            onChange={(e) => onChange({ model: e.target.value })}
            placeholder="qwen3-vl-embedding"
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
              {t("settings.timeout")}
            </label>
            <Input
              type="number"
              min={5}
              max={180}
              disabled={isDisabled}
              value={draft.timeout_seconds}
              onChange={(e) => onChange({ timeout_seconds: Number(e.target.value) || 60 })}
            />
          </div>
        )}
      </div>

      {needsEndpoint && (
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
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
      )}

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
    </Card>
  );
}
