import { canShareModelKey } from "@/components/settings/jina";
import { detectDashScopeRegion } from "@/components/settings/dashscope";
import { ProviderKeysPanel } from "@/components/settings/ProviderKeysPanel";
import { ScopedResourcesPanel } from "@/components/settings/ScopedResourcesPanel";
import { PurposeModelSettings } from "@/components/settings/PurposeModelSettings";
import { WebFetchSection } from "@/components/settings/WebFetchSection";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  FlaskConical,
  Info,
  KeyRound,
  Loader2,
  Mail,
  MessagesSquare,
  Plug,
  RefreshCw,
  RotateCcw,
  Save,
  Shield,
  Sliders,
  Trash2,
  User,
  XCircle,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type {
  SystemSettingsUpdateRequest,
  TestConnectionResponse,
} from "@/api/types";
import { ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { SettingsSaveBar } from "@/components/settings/SettingsSaveBar";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { AboutTab } from "@/components/settings/AboutTab";
import { ApiTab } from "@/components/settings/ApiTab";
import { EngineTab } from "@/components/settings/EngineTab";
import { ImTab } from "@/components/settings/ImTab";
import { LabTab } from "@/components/settings/LabTab";
import { McpTab } from "@/components/settings/McpTab";
import { ModelPoolSection } from "@/components/settings/ModelPoolSection";
import { OthersTab } from "@/components/settings/OthersTab";
import { ProfileTab } from "@/components/settings/ProfileTab";
import { RbacTab } from "@/components/settings/RbacTab";
import { RoleConfigSection } from "@/components/settings/RoleConfigSection";
import { ScopedSkillsTab } from "@/components/settings/ScopedSkillsTab";
import {
  buildDraftFromServer,
  PRESETS,
  type PresetDef,
  type RoleDraft,
  type RoleKey,
  type SettingsDraft,
  type TestRoleKey,
  type WebSearchDraft,
  type WebFetchDraft,
} from "@/components/settings/types";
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
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";
import { ErrorPage } from "@/pages/ErrorPage";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { useAuthStore } from "@/stores/authStore";

const VALID_SETTINGS_TABS = [
  "profile",
  "models",
  "engine",
  "mcp",
  "skills",
  "teams",
  "im",
  "api",
  "others",
  "lab",
  "about",
] as const;
type SettingsTabSlug = (typeof VALID_SETTINGS_TABS)[number];

function isValidSettingsTab(value: string | undefined): value is SettingsTabSlug {
  return Boolean(value && (VALID_SETTINGS_TABS as readonly string[]).includes(value));
}

export function SettingsMcpPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { tab } = useParams<{ tab?: string }>();
  const { t } = useI18n();
  const { initialized: rbacInitialized, demoMode, currentUser, activeTenant } = useAuthStore();

  const effectiveRole = currentUser?.effective_role ?? currentUser?.role;
  const isAdmin = !rbacInitialized || currentUser?.role === "admin";
  const isWorkspaceAdmin = isAdmin || effectiveRole === "admin";

  const allowedTabs = useMemo<SettingsTabSlug[]>(() => {
    if (demoMode && !isAdmin) {
      return ["profile", "mcp", "about"];
    }
    if (isAdmin) {
      return [
        "profile",
        "models",
        "engine",
        "mcp",
        "skills",
        "teams",
        "im",
        "api",
        "others",
        "lab",
        "about",
      ];
    }
    if (isWorkspaceAdmin) return ["profile", "models", "mcp", "skills", "teams", "im", "api", "about"];
    if (effectiveRole === "member") return ["profile", "models", "mcp", "skills", "im", "about"];
    return ["profile", "mcp", "im", "about"];
  }, [demoMode, isAdmin, isWorkspaceAdmin, effectiveRole]);

  const fallbackTab: SettingsTabSlug = isAdmin ? "models" : "profile";
  const tabIsKnown = isValidSettingsTab(tab);
  const tabIsForbidden = Boolean(tab && tabIsKnown && !allowedTabs.includes(tab));
  const tabIsNotFound = Boolean(tab && !tabIsKnown);
  const activeTab: SettingsTabSlug =
    tabIsKnown && allowedTabs.includes(tab) ? tab : fallbackTab;

  useEffect(() => {
    if (!tab) {
      navigate(`/settings/${fallbackTab}`, { replace: true });
    }
  }, [tab, fallbackTab, navigate]);

  const handleTabChange = (nextTab: string) => {
    if (isValidSettingsTab(nextTab) && allowedTabs.includes(nextTab)) {
      navigate(`/settings/${nextTab}`);
    }
  };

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

  const settingsQueryKey = ["system-settings", currentUser?.user_id, adminToken, activeTenant?.tenant_id];

  const {
    data: settings,
    isLoading: loadingSettings,
    error: settingsError,
    refetch: refetchSettings,
  } = useQuery({
    queryKey: settingsQueryKey,
    queryFn: () => api.getSettings(adminToken || undefined),
    enabled: isAdmin,
    retry: false,
  });

  const { data: health } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
  });

  useEffect(() => {
    if (settings && !isDirty) {
      setDraft(buildDraftFromServer(settings));
      setShareApiKey(
        settings.embedding.provider === "jina" || settings.embedding.provider === "dashscope" ||
          settings.embedding.provider === "openai_compat",
      );
    }
  }, [settings, isDirty]);

  // Warn before closing tab if there are unsaved provider/engine changes
  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [isDirty]);

  const saveMutation = useMutation({
    mutationFn: (payload: SystemSettingsUpdateRequest) =>
      api.updateSettings(payload, adminToken || undefined),
    onSuccess: (updated) => {
      setDraft(buildDraftFromServer(updated));
      setSharedKeyInput("");
      setIsDirty(false);
      setTestResults({});
      queryClient.invalidateQueries({ queryKey: ["system-settings"] });
      queryClient.invalidateQueries({ queryKey: ["system-health"] });
      queryClient.invalidateQueries({ queryKey: ["collections"] });
      queryClient.invalidateQueries({ queryKey: ["mcp-config"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateDraft = (updater: (prev: SettingsDraft) => SettingsDraft) => {
    setDraft((prev) => (prev ? updater(prev) : prev));
    setIsDirty(true);
  };

  const updateRole = (role: RoleKey, patch: Partial<RoleDraft>) => {
    if (role === "embedding" && (patch.provider ?? draft?.embedding.provider) === "jina" &&
        (patch.provider !== undefined || patch.base_url !== undefined)) setSharedKeyInput("");
    if (role === "embedding" && draft?.embedding.provider === "jina" && patch.provider !== undefined) {
      setSharedKeyInput("");
    }
    updateDraft((prev) => ({
      ...prev,
      [role]: { ...prev[role], ...patch },
    }));
  };

  const updateWebSearch = (patch: Partial<WebSearchDraft>) => {
    updateDraft((prev) => ({
      ...prev,
      web_search: { ...prev.web_search, ...patch },
    }));
  };

  const updateProfiles = (profiles: SettingsDraft["model_profiles"]) => {
    updateDraft((prev) => ({ ...prev, model_profiles: profiles }));
  };

  const makeProfileDefault = (profile: SettingsDraft["model_profiles"][number]) => {
    if (profile.role === "embedding") setSharedKeyInput("");
    updateDraft((prev) => {
      const patch = {
        provider: profile.provider,
        model: profile.model,
        base_url: profile.base_url,
        supports_vision: profile.supports_vision,
        dimensions:
          profile.role === "embedding" ? profile.dimensions : prev[profile.role].dimensions,
        api_key: profile.api_key,
        clear_api_key: profile.clear_api_key,
      };
      return { ...prev, [profile.role]: { ...prev[profile.role], ...patch } };
    });
    toast.success(t("settings.poolDefaultSet", { model: profile.model }));
  };

  const deleteProfile = (id: string) => {
    updateDraft((prev) => ({
      ...prev,
      model_profiles: prev.model_profiles.filter((p) => p.id !== id),
      deleted_profile_ids: prev.deleted_profile_ids.includes(id)
        ? prev.deleted_profile_ids
        : [...prev.deleted_profile_ids, id],
    }));
  };

  const applyPreset = (preset: PresetDef) => {
    setSharedKeyInput("");
    updateDraft((prev) => ({
      ...prev,
      embedding: { ...prev.embedding, ...preset.embedding, clear_api_key: false },
      reranker: { ...prev.reranker, ...preset.reranker, clear_api_key: false },
      llm: { ...prev.llm, ...preset.llm, clear_api_key: false },
    }));
    setShareApiKey(preset.sharedKeyDefault);
    setTestResults({});
    toast(t("settings.presetApplied", { name: t(preset.titleKey) }));
  };

  const sharesKeyWith = (role: RoleKey) =>
    Boolean(draft && shareApiKey && canShareModelKey(draft.embedding, draft[role]));

  const resolveKeyForRole = (role: RoleKey): string | undefined => {
    if (!draft || draft[role].provider === "ollama") return undefined;
    if (sharesKeyWith(role) && sharedKeyInput.trim()) {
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

  const handleTestWebTool = async (role: "web_search" | "web_fetch", testUrl?: string) => {
    if (!draft) return;
    const ws = draft[role];
    setTestingRole(role);
    try {
      const res = await api.testConnection(
        {
          role,
          provider: ws.provider,
          model: ws.provider,
          base_url: role === "web_search" ? draft.web_search.base_url : "",
          test_url: testUrl?.trim() || undefined,
          ...(role === "web_fetch" && {
            fallback_to_builtin: draft.web_fetch.fallback_to_builtin,
            clear_api_key: draft.web_fetch.clear_api_key,
          }),
          api_key: ws.api_key.trim() || undefined,
          timeout_seconds: Math.min(25, ws.timeout_seconds),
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
        purposes: draft.purposes,
        extra_models: draft.llm.extra_models,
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
      web_fetch: {
        ...draft.web_fetch,
        api_key: draft.web_fetch.api_key.trim() || undefined,
      },
      parser: draft.parser,
      engine: draft.engine,
      model_profiles: draft.model_profiles.map((p) => ({
        id: p.id,
        label: p.label,
        role: p.role,
        provider: p.provider,
        model: p.model,
        base_url: p.base_url,
        api_key: p.api_key.trim() || undefined,
        clear_api_key: p.clear_api_key,
        dimensions: p.role === "embedding" ? p.dimensions : null,
        supports_vision: p.supports_vision,
        supports_thinking: p.supports_thinking,
        context_window: p.context_window,
        batch_size: p.batch_size,
        top_n_candidates: p.top_n_candidates,
        timeout_seconds: p.timeout_seconds,
        source: p.source,
      })),
      deleted_profile_ids: draft.deleted_profile_ids,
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

  const activePresetId = draft
    ? draft.embedding.provider === "dashscope"
      ? detectDashScopeRegion(draft.embedding.base_url) === "intl"
        ? "dashscope_intl"
        : "dashscope"
      : draft.embedding.provider === "vllm"
        ? "vllm"
        : draft.embedding.provider === "openai_compat"
          ? "openai_compat"
          : draft.embedding.provider === "mock" ? "mock" : null
    : null;

  if (tabIsForbidden) {
    return (
      <ErrorPage
        status={403}
        compact
        detail={t("error.adminRequiredDetail")}
      />
    );
  }

  if (tabIsNotFound) {
    return <ErrorPage status={404} compact />;
  }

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
          <Button variant="primary" className="w-full" onClick={() => void refetchSettings()}>
            {t("settings.adminUnlock")}
          </Button>
        </Card>
      </div>
    );
  }

  const showDraftActions = Boolean(
    isAdmin && draft && (activeTab === "models" || activeTab === "engine"),
  );
  const settingsUnavailable = settingsError ? (
    <Card className="p-6 text-center space-y-3">
      <div className="text-sm font-medium text-delta-danger">
        {t("settings.loadErrorTitle")}
      </div>
      <p className="text-xs text-fg-muted">{settingsError.message}</p>
      <Button variant="secondary" size="sm" onClick={() => void refetchSettings()}>
        <RefreshCw className="h-3.5 w-3.5" />
        {t("common.retry")}
      </Button>
    </Card>
  ) : (
    <SettingsSkeleton sections={3} />
  );

  const draftActions = showDraftActions && (
    <SettingsSaveBar
      label={t("settings.modelEngineDraft")}
      pending={saveMutation.isPending}
      disabled={!isDirty || !settings || Boolean(settingsError)}
      onSave={handleSaveAll}
      action={isDirty && (
        <Button variant="ghost" size="sm" disabled={saveMutation.isPending} onClick={handleDiscard}>
          <RotateCcw className="h-3.5 w-3.5" />
          {t("settings.discard")}
        </Button>
      )}
    />
  );

  return (
    <div className="mx-auto w-full max-w-5xl space-y-5 sm:space-y-6 px-3.5 py-4 sm:px-6 sm:py-6">
      {/* Header with inline Save / Reset */}
      <div className="flex flex-wrap items-center justify-between gap-3 sm:gap-4">
        <div>
          <h1 className="text-lg sm:text-xl font-semibold tracking-tight text-fg">{t("settings.title")}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{t("settings.subtitle")}</p>
        </div>

        {showDraftActions && (
          <div className="flex items-center gap-2">
            {isDirty && (
              <Button variant="ghost" size="sm" disabled={saveMutation.isPending} onClick={handleDiscard}>
                <RotateCcw className="h-3.5 w-3.5" />
                {t("settings.discard")}
              </Button>
            )}
            <Button
              variant="primary"
              size="sm"
              disabled={!isDirty || !settings || Boolean(settingsError) || saveMutation.isPending}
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

      <Tabs value={activeTab} onValueChange={handleTabChange} className="space-y-5 sm:space-y-6">
        <TabsList className="flex w-full overflow-x-auto no-scrollbar sm:inline-flex sm:w-auto sm:flex-wrap">
          <TabsTrigger value="profile">
            <User className="h-3.5 w-3.5" /> {t("settings.tabProfile")}
          </TabsTrigger>
          {allowedTabs.includes("models") && (
            <TabsTrigger value="models">
              <Cpu className="h-3.5 w-3.5" /> {t("settings.tabModels")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("engine") && (
            <TabsTrigger value="engine">
              <Sliders className="h-3.5 w-3.5" /> {t("settings.tabEngine")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("mcp") && (
            <TabsTrigger value="mcp">
              <Plug className="h-3.5 w-3.5" /> {t("settings.tabMcp")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("skills") && (
            <TabsTrigger value="skills">
              <BookOpen className="h-3.5 w-3.5" /> {t("settings.tabSkills")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("teams") && (
            <TabsTrigger value="teams">
              <Shield className="h-3.5 w-3.5" /> {t("settings.tabRbac")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("im") && (
            <TabsTrigger value="im">
              <MessagesSquare className="h-3.5 w-3.5" /> {t("settings.tabIm")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("api") && (
            <TabsTrigger value="api">
              <KeyRound className="h-3.5 w-3.5" /> {t("settings.tabApi")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("others") && (
            <TabsTrigger value="others">
              <Mail className="h-3.5 w-3.5" /> {t("settings.tabOthers")}
            </TabsTrigger>
          )}
          {allowedTabs.includes("lab") && (
            <TabsTrigger value="lab">
              <FlaskConical className="h-3.5 w-3.5" /> {t("settings.tabLab")}
            </TabsTrigger>
          )}
          <TabsTrigger value="about">
            <Info className="h-3.5 w-3.5" /> {t("settings.tabAbout")}
          </TabsTrigger>
        </TabsList>
        {draftActions}

        {/* TAB 0: PERSONAL PROFILE */}
        <TabsContent value="profile">
          <ProfileTab />
        </TabsContent>

        {/* TAB 1: MODELS & WEB SEARCH */}
        <TabsContent value="models" className="space-y-6">
          {isAdmin && (settingsError || loadingSettings || !draft || !settings ? (
            settingsUnavailable
          ) : (
            <div className="flex flex-col gap-6 divide-y divide-hairline">
              {/* Presets */}
              <section className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <span className="text-xs font-medium text-fg-secondary">
                    {t("settings.presetsTitle")}
                  </span>
                  <span className="text-[11px] text-fg-muted">{t("settings.presetHint")}</span>
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                  {PRESETS.map((preset) => {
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
                          <ProviderBrandIcon
                            provider={preset.id.startsWith("dashscope") ? "dashscope" : preset.id}
                            size={18}
                            className={cn(
                              active ? "text-fg" : "text-fg-muted group-hover:text-fg-secondary",
                            )}
                          />
                          <Badge
                            className={cn(
                              "text-[10px]",
                              active && "border-accent/30 bg-accent text-accent-fg",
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

                {/* Shared API Key */}
                {draft.embedding.provider !== "mock" && (
                  <div className="pt-2 space-y-2.5">
                    <label className="flex items-center gap-2 text-xs font-medium text-fg cursor-pointer select-none">
                      <Switch
                        checked={shareApiKey}
                        onChange={(e) => {
                          setShareApiKey(e.target.checked);
                          if (!e.target.checked) setSharedKeyInput("");
                        }}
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
                          aria-label={showKey.shared ? "Hide API key" : "Show API key"}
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

              <RoleConfigSection
                renderAdditionalModels={(sharedModels) => (
                  <ModelPoolSection
                    role="embedding"
                    profiles={draft.model_profiles}
                    savedProfiles={settings.model_profiles}
                    adminToken={adminToken || undefined}
                    onChange={updateProfiles}
                    onDelete={deleteProfile}
                    onMakeDefault={makeProfileDefault}
                  >
                    {sharedModels}
                  </ModelPoolSection>
                )}
                role="embedding"
                title={t("settings.roleEmbedding")}
                subtitle={t("settings.roleEmbeddingSub")}
                draft={draft.embedding}
                serverView={settings.embedding}
                resolvedApiKey={resolveKeyForRole("embedding")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
                  { value: "jina", label: "Jina AI" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "ollama", label: t("settings.ollamaProvider") },
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "mock", label: "Local Demo (Mock)" },
                ]}
                hideKeyInput={sharesKeyWith("embedding")}
                showKey={Boolean(showKey.embedding)}
                onToggleShowKey={() =>
                  setShowKey((s) => ({ ...s, embedding: !s.embedding }))
                }
                onChange={(patch) => updateRole("embedding", patch)}
                onTest={() => void handleTestRole("embedding")}
                testing={testingRole === "embedding"}
                testResult={testResults.embedding}
              />

              <RoleConfigSection
                renderAdditionalModels={(sharedModels) => (
                  <ModelPoolSection
                    role="reranker"
                    profiles={draft.model_profiles}
                    savedProfiles={settings.model_profiles}
                    adminToken={adminToken || undefined}
                    onChange={updateProfiles}
                    onDelete={deleteProfile}
                    onMakeDefault={makeProfileDefault}
                  >
                    {sharedModels}
                  </ModelPoolSection>
                )}
                role="reranker"
                title={t("settings.roleReranker")}
                subtitle={t("settings.roleRerankerSub")}
                draft={draft.reranker}
                serverView={settings.reranker}
                resolvedApiKey={resolveKeyForRole("reranker")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
                  { value: "jina", label: "Jina AI" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "mock", label: "Local Demo (Mock)" },
                  { value: "none", label: "Disabled" },
                ]}
                hideKeyInput={sharesKeyWith("reranker")}
                showKey={Boolean(showKey.reranker)}
                onToggleShowKey={() =>
                  setShowKey((s) => ({ ...s, reranker: !s.reranker }))
                }
                onChange={(patch) => updateRole("reranker", patch)}
                onTest={() => void handleTestRole("reranker")}
                testing={testingRole === "reranker"}
                testResult={testResults.reranker}
              />

              <RoleConfigSection
                renderAdditionalModels={(sharedModels) => (
                  <ModelPoolSection
                    role="llm"
                    sharedModelIds={[draft.llm.model, draft.llm.default_model, ...draft.llm.extra_models]}
                    profiles={draft.model_profiles}
                    savedProfiles={settings.model_profiles}
                    adminToken={adminToken || undefined}
                    onChange={updateProfiles}
                    onDelete={deleteProfile}
                    onMakeDefault={makeProfileDefault}
                  >
                    {sharedModels}
                  </ModelPoolSection>
                )}
                independentModels={draft.model_profiles.filter((profile) => profile.role === "llm").map((profile) => profile.model)}
                role="llm"
                title={t("settings.roleLlm")}
                subtitle={t("settings.roleLlmSub")}
                draft={draft.llm}
                serverView={settings.llm}
                resolvedApiKey={resolveKeyForRole("llm")}
                adminToken={adminToken || undefined}
                providers={[
                  { value: "openai_compat", label: "OpenAI-Compatible" },
                  { value: "deepseek", label: "DeepSeek" },
                  { value: "vllm", label: "Local vLLM" },
                  { value: "ollama", label: t("settings.ollamaProvider") },
                  { value: "none", label: "Disabled" },
                ]}
                hideKeyInput={sharesKeyWith("llm")}
                showKey={Boolean(showKey.llm)}
                onToggleShowKey={() => setShowKey((s) => ({ ...s, llm: !s.llm }))}
                onChange={(patch) => updateRole("llm", patch)}
                onTest={() => void handleTestRole("llm")}
                testing={testingRole === "llm"}
                testResult={testResults.llm}
              />

              {/* Web Search */}
              <section className="pt-6 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <ProviderBrandIcon
                        provider={draft.web_search.provider}
                        size={16}
                        className="shrink-0 text-fg-muted"
                      />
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
                    onClick={() => void handleTestWebTool("web_search")}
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
                    <OptionSelect
                      value={draft.web_search.provider}
                      onValueChange={(next) => {
                        const p = next as WebSearchDraft["provider"];
                        updateWebSearch({
                          provider: p,
                          base_url:
                            p === "exa_free" ? "https://mcp.exa.ai/mcp" :
                            p === "exa" ? "https://api.exa.ai" :
                            p === "deepseek" ? "https://api.deepseek.com" :
                            p === "tavily" ? "https://api.tavily.com" : "",
                          api_key: "",
                          clear_api_key: false,
                        });
                      }}
                      options={[
                        { value: "none", label: t("settings.webSearchNone"), icon: <ProviderBrandIcon provider="none" size={14} /> },
                        { value: "tavily", label: "Tavily Search", icon: <ProviderBrandIcon provider="tavily" size={14} /> },
                        { value: "exa_free", label: t("settings.exaFree"), description: t("settings.exaFreeHint"), icon: <ProviderBrandIcon provider="exa" size={14} /> },
                        { value: "exa", label: "Exa Search (API Key)", icon: <ProviderBrandIcon provider="exa" size={14} /> },
                        { value: "deepseek", label: "DeepSeek Search", description: t("settings.deepseekHint"), icon: <ProviderBrandIcon provider="deepseek" size={14} /> },
                      ]}
                    />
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
                      onChange={(e) => {
                        const n = Number.parseInt(e.target.value, 10);
                        updateWebSearch({ max_results: Number.isNaN(n) ? 0 : n });
                      }}
                      onBlur={() => {
                        const cur = draft.web_search.max_results;
                        if (cur < 1 || cur > 15) {
                          updateWebSearch({ max_results: Math.min(15, Math.max(1, cur || 5)) });
                        }
                      }}
                    />
                  </div>

                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">
                      {t("settings.webSearchDepth")}
                    </label>
                    <OptionSelect
                      disabled={draft.web_search.provider !== "tavily"}
                      value={draft.web_search.search_depth}
                      onValueChange={(next) =>
                        updateWebSearch({
                          search_depth: next as "basic" | "advanced",
                        })
                      }
                      options={[
                        { value: "basic", label: "Basic", description: "Fast" },
                        { value: "advanced", label: "Advanced", description: "Deep" },
                      ]}
                    />
                  </div>
                </div>

                {draft.web_search.provider === "exa_free" && (
                  <p className="text-xs text-fg-muted">{t("settings.exaFreeHint")}</p>
                )}
                {draft.web_search.provider === "deepseek" && (
                  <p className="text-xs text-fg-muted">{t("settings.deepseekHint")}</p>
                )}
                <Collapsible open={["tavily", "exa", "deepseek"].includes(draft.web_search.provider)}>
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
                            : draft.web_search.provider === "deepseek"
                              ? "https://api.deepseek.com"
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
                                : draft.web_search.provider === "deepseek"
                                  ? "sk-..."
                                  : "tvly-..."
                          }
                        />
                        <button
                          type="button"
                          aria-label={showKey.web_search ? "Hide API key" : "Show API key"}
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
              <PurposeModelSettings
                value={draft.purposes}
                models={[
                  draft.llm.model,
                  ...draft.llm.extra_models,
                  ...draft.model_profiles.filter((profile) => profile.role === "llm").map((profile) => profile.model),
                ]}
                onChange={(purposes) => updateDraft((prev) => ({ ...prev, purposes }))}
              />
              <WebFetchSection
                draft={draft.web_fetch}
                saved={settings.web_fetch}
                onChange={(patch: Partial<WebFetchDraft>) => updateDraft((prev) => ({
                  ...prev,
                  web_fetch: { ...prev.web_fetch, ...patch },
                }))}
                onTest={(url) => void handleTestWebTool("web_fetch", url)}
                testing={testingRole === "web_fetch"}
                testResult={testResults.web_fetch}
              />
            </div>
          ))}
          {isAdmin && <ProviderKeysPanel adminToken={adminToken || undefined} />}
          <ScopedResourcesPanel kind="models" borderedTop={isAdmin} />
        </TabsContent>

        {/* TAB 2: ENGINE & PARSER */}
        <TabsContent value="engine" className="space-y-6">
          {isAdmin && (settingsError || loadingSettings || !draft ? settingsUnavailable : (
            <EngineTab
              draft={draft}
              health={health}
              onUpdateDraft={updateDraft}
              adminToken={adminToken || undefined}
              canInspect={currentUser?.role === "admin" || Boolean(adminToken)}
            />
          ))}
        </TabsContent>

        {/* TAB 3: MCP */}
        <TabsContent value="mcp" className="space-y-6">
          <McpTab adminToken={adminToken || undefined} canManage={isAdmin} />
          <ScopedResourcesPanel kind="mcp" borderedTop />
        </TabsContent>

        {/* TAB 4: SKILLS */}
        <TabsContent value="skills">
          <ScopedSkillsTab adminToken={adminToken || undefined} />
        </TabsContent>

        {/* TAB 5: MULTI-TENANT & RBAC */}
        {allowedTabs.includes("teams") && (
          <TabsContent value="teams">
            <RbacTab />
          </TabsContent>
        )}

        <TabsContent value="im">
          <ImTab />
        </TabsContent>

        {allowedTabs.includes("api") && (
          <TabsContent value="api">
            <ApiTab />
          </TabsContent>
        )}

        {allowedTabs.includes("others") && (
          <TabsContent value="others">
            <OthersTab />
          </TabsContent>
        )}

        {/* TAB: LAB */}
        <TabsContent value="lab">
          <LabTab adminToken={adminToken || undefined} settingsQueryKey={settingsQueryKey} />
        </TabsContent>

        {/* TAB 6: ABOUT */}
        <TabsContent value="about">
          <AboutTab />
        </TabsContent>
      </Tabs>
    </div>
  );
}
