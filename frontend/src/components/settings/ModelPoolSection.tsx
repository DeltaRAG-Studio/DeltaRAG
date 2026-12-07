import { useMutation } from "@tanstack/react-query";
import {
  Brain,
  CheckCircle2,
  Eye,
  EyeOff,
  Images,
  Loader2,
  Pencil,
  Plus,
  Ruler,
  Star,
  Trash2,
  Wand2,
  XCircle,
  Zap,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { TestConnectionResponse } from "@/api/types";
import { ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { ModelCatalogPanel } from "@/components/settings/ModelCatalogPanel";
import {
  DEFAULT_RERANK_CANDIDATES,
  type ModelProfileDraft,
  type RoleKey,
} from "@/components/settings/types";
import { JINA_BASE_URL, jinaModels, jinaSupportsVision } from "./jina";
import {
  dashscopeBaseUrl,
  detectDashScopeRegion,
  isDashScopeEndpoint,
  type DashScopeRegion,
} from "./dashscope";
import { Switch } from "@/components/ui/Switch";
import { ModelCombobox } from "@/components/ui/ModelCombobox";
import { OptionSelect } from "@/components/ui/OptionSelect";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";

const PROVIDERS: Record<RoleKey, { value: string; label: string }[]> = {
  embedding: [
    { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
    { value: "jina", label: "Jina AI" },
    { value: "vllm", label: "Local vLLM" },
    { value: "ollama", label: "Ollama" },
    { value: "openai_compat", label: "OpenAI-compatible" },
    { value: "mock", label: "Local demo (Mock)" },
  ],
  reranker: [
    { value: "dashscope", label: "Alibaba Bailian (DashScope)" },
    { value: "jina", label: "Jina AI" },
    { value: "vllm", label: "Local vLLM" },
    { value: "openai_compat", label: "OpenAI-compatible" },
    { value: "mock", label: "Local demo (Mock)" },
    { value: "none", label: "Disabled" },
  ],
  llm: [
    { value: "openai_compat", label: "OpenAI-compatible" },
    { value: "dashscope", label: "Alibaba Bailian (compatible)" },
    { value: "deepseek", label: "DeepSeek" },
    { value: "vllm", label: "Local vLLM" },
    { value: "ollama", label: "Ollama" },
    { value: "none", label: "Disabled" },
  ],
};

const ROLE_LABEL: Record<RoleKey, MessageKey> = {
  embedding: "settings.poolRoleEmbedding",
  reranker: "settings.poolRoleReranker",
  llm: "settings.poolRoleLlm",
};

const DEFAULT_BASE_URL: Record<string, string> = {
  dashscope: "https://dashscope.aliyuncs.com/api/v1",
  jina: JINA_BASE_URL,
  deepseek: "https://api.deepseek.com",
  ollama: "http://127.0.0.1:11434",
  mock: "local://mock",
  none: "local://none",
};

function baseUrlFor(provider: string, role: RoleKey): string {
  if (provider === "vllm") {
    return role === "embedding"
      ? "http://127.0.0.1:8001/v1"
      : role === "reranker"
        ? "http://127.0.0.1:8002/v1"
        : "http://127.0.0.1:8003/v1";
  }
  return DEFAULT_BASE_URL[provider] ?? "";
}

function newProfile(role: RoleKey): ModelProfileDraft {
  const provider: string =
    role === "llm" ? "openai_compat" : role === "embedding" ? "dashscope" : "dashscope";
  return {
    id: `mp_${Math.random().toString(36).slice(2, 10)}`,
    label: "",
    role,
    provider,
    model: "",
    base_url: baseUrlFor(provider, role),
    api_key: "",
    clear_api_key: false,
    dimensions: 1024,
    supports_vision: provider === "dashscope" || provider === "mock",
    supports_thinking: false,
    context_window: null,
    batch_size: 8,
    top_n_candidates: DEFAULT_RERANK_CANDIDATES,
    timeout_seconds: 60,
    source: "manual",
  };
}

interface ModelPoolSectionProps {
  role: RoleKey;
  children?: ReactNode;
  sharedModelIds?: string[];
  profiles: ModelProfileDraft[];
  savedProfiles?: { id: string; has_api_key: boolean; api_key_masked: string; api_key_source: string }[];
  adminToken?: string;
  onChange: (profiles: ModelProfileDraft[]) => void;
  onDelete: (id: string) => void;
  onMakeDefault?: (profile: ModelProfileDraft) => void;
}

export function ModelPoolSection({
  role,
  children,
  sharedModelIds = [],
  profiles,
  savedProfiles = [],
  adminToken,
  onChange,
  onDelete,
  onMakeDefault,
}: ModelPoolSectionProps) {
  const { t } = useI18n();
  const [editing, setEditing] = useState<ModelProfileDraft | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const group = profiles.filter((profile) => profile.role === role);
  const [showKey, setShowKey] = useState(false);
  const [testResults, setTestResults] = useState<Record<string, TestConnectionResponse>>({});
  const [testingId, setTestingId] = useState<string | null>(null);

  const savedById = new Map(savedProfiles.map((p) => [p.id, p]));

  const testMutation = useMutation({
    mutationFn: (profile: ModelProfileDraft) =>
      api.testConnection(
        {
          role: profile.role,
          provider: profile.provider,
          model: profile.model,
          base_url: profile.base_url,
          profile_id: isNew ? undefined : profile.id,
          api_key: profile.api_key.trim() || undefined,
          dimensions: profile.role === "embedding" ? profile.dimensions : 1024,
          supports_vision: profile.supports_vision,
          timeout_seconds: Math.min(25, profile.timeout_seconds),
        },
        adminToken,
      ),
    onMutate: (profile) => setTestingId(profile.id),
    onSuccess: (res, profile) => {
      setTestResults((prev) => ({ ...prev, [profile.id]: res }));
      if (res.ok) toast.success(t("settings.testOk", { ms: formatMs(res.latency_ms) }));
      else toast.error(t("settings.testFail", { msg: res.detail }));
    },
    onError: (err: Error) => toast.error(err.message),
    onSettled: () => setTestingId(null),
  });

  const openNew = (role: RoleKey) => {
    setEditing(newProfile(role));
    setIsNew(true);
    setShowKey(false);
  };

  const openEdit = (profile: ModelProfileDraft) => {
    setEditing({ ...profile });
    setIsNew(false);
    setShowKey(false);
  };

  const hasConflict = (profile: ModelProfileDraft) => {
    const model = profile.model.trim();
    return (profile.role === "llm" && sharedModelIds.includes(model)) ||
      profiles.some((item) => item.id !== profile.id && item.role === profile.role &&
        item.model.trim() === model && (profile.role === "llm" || (
          item.provider === profile.provider && item.base_url === profile.base_url
        )));
  };

  const commitEdit = () => {
    if (!editing) return;
    if (!editing.model.trim()) {
      toast.error(t("settings.poolModelRequired"));
      return;
    }
    if (hasConflict(editing) && (isNew || profiles.find((p) => p.id === editing.id)?.model !== editing.model)) {
      toast.error(t("settings.poolDuplicate"));
      return;
    }
    const next = isNew
      ? [...profiles, editing]
      : profiles.map((p) => (p.id === editing.id ? editing : p));
    onChange(next);
    setEditing(null);
  };

  const addFromCatalog = (draft: ModelProfileDraft) => {
    if (hasConflict(draft)) {
      toast.error(t("settings.poolDuplicate"));
      return;
    }
    onChange([...profiles, draft]);
    toast.success(t("settings.poolAdded", { model: draft.model }));
  };

  return (
    <div className="space-y-3 border-y border-hairline py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-fg">{t("settings.poolTitle")}</h3>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={() => setCatalogOpen(true)}>
            <Wand2 className="h-3.5 w-3.5" />
            {t("settings.catalogBrowse")}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => openNew(role)}>
            <Plus className="h-3.5 w-3.5" />
            {t("settings.poolAdd")}
          </Button>
        </div>
      </div>
      {children}
      {group.length > 0 && (
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {group.map((profile) => {
            const saved = savedById.get(profile.id);
            const result = testResults[profile.id];
            return (
              <div
                key={profile.id}
                className="flex flex-col gap-2 rounded-xl border border-hairline bg-sidebar/25 p-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-start gap-2">
                    <ProviderBrandIcon provider={profile.provider} size={16} className="mt-0.5 shrink-0" />
                    <div className="min-w-0">
                      <div className="truncate text-[13px] font-medium text-fg">
                        {profile.label || profile.model}
                      </div>
                      <div className="truncate font-mono text-[10.5px] text-fg-muted">
                        {profile.provider} · {profile.model}
                      </div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      className="rounded p-1 text-fg-muted hover:bg-muted hover:text-fg"
                      title={t("settings.poolEdit")}
                      onClick={() => openEdit(profile)}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-fg-muted hover:bg-muted hover:text-delta-danger"
                      title={t("settings.poolRemove")}
                      onClick={() => onDelete(profile.id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {profile.role === "embedding" && (
                    <Badge className="font-mono text-[10px]">
                      <Ruler className="mr-1 h-2.5 w-2.5" />
                      {profile.dimensions}d
                    </Badge>
                  )}
                  {profile.supports_vision && (
                    <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
                      <Images className="mr-1 h-2.5 w-2.5" />
                      {t("settings.poolVision")}
                    </Badge>
                  )}
                  {profile.supports_thinking && (
                    <Badge className="text-[10px]">
                      <Brain className="mr-1 h-2.5 w-2.5" />
                      {t("settings.poolThinking")}
                    </Badge>
                  )}
                  {profile.context_window ? (
                    <Badge className="font-mono text-[10px]">
                      {Math.round(profile.context_window / 1000)}K ctx
                    </Badge>
                  ) : null}
                  {saved?.has_api_key && (
                    <Badge className="border-delta-reused/30 bg-delta-reused/10 font-mono text-[10px] text-delta-reused">
                      {saved.api_key_source === "ui" ? t("settings.savedBadge") : t("settings.envBadge")}
                    </Badge>
                  )}
                </div>

                {result && (
                  <div
                    className={cn(
                      "flex items-center gap-1.5 rounded-md border px-2 py-1 text-[10.5px]",
                      result.ok
                        ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
                        : "border-delta-danger/30 bg-delta-danger/10 text-delta-danger",
                    )}
                  >
                    {result.ok ? (
                      <CheckCircle2 className="h-3 w-3 shrink-0" />
                    ) : (
                      <XCircle className="h-3 w-3 shrink-0" />
                    )}
                    <span className="truncate">{result.detail}</span>
                  </div>
                )}

                <div className="flex items-center justify-between pt-0.5">
                  <span className="text-[10.5px] text-fg-muted">{t(ROLE_LABEL[profile.role])}</span>
                  <div className="flex items-center gap-1">
                    {onMakeDefault && (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={!profile.model}
                        onClick={() => onMakeDefault(profile)}
                      >
                        <Star className="h-3 w-3" />
                        {t("settings.poolMakeDefault")}
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={testingId === profile.id || !profile.model}
                      onClick={() => testMutation.mutate(profile)}
                    >
                      {testingId === profile.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Zap className="h-3 w-3" />
                      )}
                      {t("settings.test")}
                    </Button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <Dialog open={Boolean(editing)} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="max-h-[86vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>{isNew ? t("settings.poolAddTitle") : t("settings.poolEditTitle")}</DialogTitle>
            <DialogDescription>{t("settings.poolDialogSub")}</DialogDescription>
          </DialogHeader>
          {editing && (
            <div className="space-y-3.5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.provider")}</label>
                  <OptionSelect
                    value={editing.provider}
                    onValueChange={(provider) =>
                      setEditing({
                        ...editing, provider, base_url: baseUrlFor(provider, editing.role),
                        ...(provider === "jina" && { model: jinaModels(editing.role)[0], supports_vision: true, dimensions: 1024 }),
                        ...((editing.provider === "jina" || provider === "jina") && { api_key: "" }),
                      })
                    }
                    options={PROVIDERS[editing.role].map((p) => ({
                      value: p.value,
                      label: p.label,
                      icon: <ProviderBrandIcon provider={p.value} size={14} />,
                    }))}
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.model")}</label>
                  <ModelCombobox
                    role={editing.role}
                    provider={editing.provider}
                    baseUrl={editing.base_url}
                    apiKey={editing.api_key.trim() || undefined}
                    adminToken={adminToken}
                    value={editing.model}
                    fallbackModels={editing.provider === "jina" ? jinaModels(editing.role) : []}
                    placeholder={t("settings.poolModelPlaceholder")}
                    onChange={(model) => setEditing({ ...editing, model, supports_vision: editing.provider === "jina" ? jinaSupportsVision(editing.role, model) : editing.supports_vision })}
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.poolLabel")}</label>
                  <Input
                    value={editing.label}
                    onChange={(e) => setEditing({ ...editing, label: e.target.value })}
                    placeholder={t("settings.poolLabelPlaceholder")}
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="text-[11px] font-medium text-fg-secondary">{t("settings.baseUrl")}</label>
                    {isDashScopeEndpoint(editing.provider, editing.base_url) && (
                      <div
                        role="group"
                        aria-label={t("settings.dashscopeRegionLabel")}
                        className="inline-flex rounded-md border border-hairline bg-sidebar p-0.5 text-[10.5px]"
                      >
                        {(["cn", "intl"] as DashScopeRegion[]).map((region) => {
                          const active = detectDashScopeRegion(editing.base_url) === region;
                          return (
                            <button
                              key={region}
                              type="button"
                              onClick={() =>
                                setEditing({
                                  ...editing,
                                  base_url: dashscopeBaseUrl(editing.role, region),
                                })
                              }
                              className={cn(
                                "cursor-pointer rounded-[4px] px-2 py-0.5 font-medium transition-colors",
                                active
                                  ? "bg-card text-fg shadow-2xs"
                                  : "text-fg-muted hover:text-fg",
                              )}
                            >
                              {region === "cn"
                                ? t("settings.dashscopeRegionCn")
                                : t("settings.dashscopeRegionIntl")}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                  <Input
                    className="font-mono text-xs"
                    value={editing.base_url}
                    onChange={(e) => setEditing({ ...editing, base_url: e.target.value })}
                    placeholder={
                      isDashScopeEndpoint(editing.provider, editing.base_url)
                        ? dashscopeBaseUrl(editing.role, detectDashScopeRegion(editing.base_url))
                        : "https://api.example.com/v1"
                    }
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.apiKey")}</label>
                  <div className="relative">
                    <Input
                      type={showKey ? "text" : "password"}
                      autoComplete="off"
                      spellCheck={false}
                      className="pr-9 font-mono text-xs"
                      value={editing.api_key}
                      onChange={(e) =>
                        setEditing({ ...editing, api_key: e.target.value, clear_api_key: false })
                      }
                      placeholder={
                        savedById.get(editing.id)?.has_api_key && !editing.clear_api_key
                          ? savedById.get(editing.id)?.api_key_masked
                          : t("settings.apiKeyOptional")
                      }
                    />
                    <button
                      type="button"
                      onClick={() => setShowKey((v) => !v)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg"
                    >
                      {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                    </button>
                  </div>
                  {savedById.get(editing.id)?.has_api_key && editing.api_key === "" && (
                    <button
                      type="button"
                      className="text-[11px] text-delta-danger hover:underline"
                      onClick={() => setEditing({ ...editing, clear_api_key: !editing.clear_api_key })}
                    >
                      {editing.clear_api_key ? t("settings.poolKeepKey") : t("settings.clearKey")}
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {editing.role === "embedding" && (
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">{t("settings.dimensions")}</label>
                    <Input
                      type="number"
                      min={16}
                      max={4096}
                      value={editing.dimensions}
                      onChange={(e) =>
                        setEditing({ ...editing, dimensions: Number.parseInt(e.target.value, 10) || 0 })
                      }
                    />
                  </div>
                )}
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.poolContext")}</label>
                  <Input
                    type="number"
                    min={0}
                    value={editing.context_window ?? ""}
                    placeholder="131072"
                    onChange={(e) => {
                      const n = Number.parseInt(e.target.value, 10);
                      setEditing({ ...editing, context_window: Number.isNaN(n) ? null : n });
                    }}
                  />
                </div>
                {editing.role === "reranker" && (
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-medium text-fg-secondary">{t("settings.topN")}</label>
                    <Input
                      type="number"
                      min={1}
                      max={100}
                      value={editing.top_n_candidates}
                      onChange={(e) =>
                        setEditing({
                          ...editing,
                          top_n_candidates:
                            Number.parseInt(e.target.value, 10) || DEFAULT_RERANK_CANDIDATES,
                        })
                      }
                    />
                  </div>
                )}
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">{t("settings.poolTimeout")}</label>
                  <Input
                    type="number"
                    min={3}
                    max={300}
                    value={editing.timeout_seconds}
                    onChange={(e) =>
                      setEditing({
                        ...editing,
                        timeout_seconds: Number.parseInt(e.target.value, 10) || 60,
                      })
                    }
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-4 text-xs text-fg-secondary">
                <label className="flex cursor-pointer select-none items-center gap-2">
                  <Switch
                    checked={editing.supports_vision}
                    disabled={editing.provider === "jina"}
                    onChange={(e) => setEditing({ ...editing, supports_vision: e.target.checked })}
                  />
                  <Images className="h-3.5 w-3.5" />
                  {t("settings.poolVision")}
                </label>
                {editing.role === "llm" && (
                  <label className="flex cursor-pointer select-none items-center gap-2">
                    <Switch
                      checked={editing.supports_thinking}
                      onChange={(e) => setEditing({ ...editing, supports_thinking: e.target.checked })}
                    />
                    <Brain className="h-3.5 w-3.5" />
                    {t("settings.poolThinking")}
                  </label>
                )}
                <button
                  type="button"
                  className="ml-auto inline-flex items-center gap-1 text-[11px] text-fg-muted hover:text-fg"
                  onClick={() => {
                    setCatalogOpen(true);
                  }}
                >
                  <Wand2 className="h-3 w-3" />
                  {t("settings.poolPickFromCatalog")}
                </button>
              </div>

              <div className="flex justify-end gap-2 pt-1">
                <Button variant="ghost" onClick={() => setEditing(null)}>
                  {t("shell.cancel")}
                </Button>
                <Button variant="primary" disabled={!editing.model.trim()} onClick={commitEdit}>
                  {t("settings.poolConfirm")}
                </Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      <ModelCatalogPanel
        open={catalogOpen}
        onOpenChange={setCatalogOpen}
        initialRole={role}
        adminToken={adminToken}
        onAdd={(draft) => {
          addFromCatalog(draft);
          setIsNew(false);
          setEditing(null);
        }}
      />
    </div>
  );
}
