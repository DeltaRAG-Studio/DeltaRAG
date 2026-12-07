import { CheckCircle2, Eye, EyeOff, Loader2, Plus, Trash2, X, XCircle, Zap } from "lucide-react";
import { ollamaRoleDefaults } from "./ollama";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import type { SystemSettingsResponse, TestConnectionResponse } from "@/api/types";
import { AiModelIcon, ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { Switch } from "@/components/ui/Switch";
import { ModelCombobox } from "@/components/ui/ModelCombobox";
import { Badge, Button, Collapsible, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { DEFAULT_RERANK_CANDIDATES, FALLBACK_MODELS, type RoleDraft, type RoleKey } from "./types";
import {
  dashscopeBaseUrl,
  detectDashScopeRegion,
  isDashScopeEndpoint,
  type DashScopeRegion,
} from "./dashscope";
import { JINA_BASE_URL, jinaModels, jinaSupportsVision } from "./jina";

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
  independentModels?: string[];
  renderAdditionalModels?: (sharedModels?: ReactNode) => ReactNode;
}

export function RoleConfigSection({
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
  independentModels = [],
  renderAdditionalModels,
}: RoleConfigSectionProps) {
  const { t } = useI18n();
  const [newExtraModel, setNewExtraModel] = useState("");
  const isDisabled = draft.provider === "none";
  const isMock = draft.provider === "mock";
  const needsEndpoint = !isDisabled && !isMock;

  const handleAddExtraModel = (modelToAdd?: string) => {
    const clean = (modelToAdd ?? newExtraModel).trim();
    if (!clean) return;
    if (clean === draft.model || clean === draft.default_model || draft.extra_models.includes(clean) || independentModels.includes(clean)) {
      toast.error(t("settings.poolDuplicate"));
      return;
    }
    onChange({ extra_models: [...draft.extra_models, clean] });
    setNewExtraModel("");
  };

  return (
    <section className="pt-6 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <ProviderBrandIcon provider={draft.provider} size={16} className="shrink-0" />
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
          <p className="mt-0.5 text-xs text-fg-muted">
            {draft.provider === "ollama" ? t(role === "embedding" ? "settings.ollamaEmbedding" : "settings.ollamaChat") : subtitle}
          </p>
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
          <OptionSelect
            value={draft.provider}
            onValueChange={(p) => {
              const patch: Partial<RoleDraft> = { provider: p };
              if (p === "dashscope") {
                patch.base_url = "https://dashscope.aliyuncs.com/api/v1";
                patch.model = role === "embedding" ? "qwen3-vl-embedding" : "qwen3-vl-rerank";
                patch.supports_vision = true;
              } else if (p === "jina") {
                patch.base_url = JINA_BASE_URL;
                patch.model = jinaModels(role)[0];
                patch.supports_vision = true;
                if (role === "embedding") {
                  patch.dimensions = 1024;
                }
              } else if (p === "vllm") {
                patch.base_url =
                  role === "embedding"
                    ? "http://127.0.0.1:8001/v1"
                    : role === "reranker"
                      ? "http://127.0.0.1:8002/v1"
                      : "http://127.0.0.1:8003/v1";
                patch.supports_vision = role !== "llm";
              } else if (p === "deepseek") {
                Object.assign(patch, {
                  base_url: "https://api.deepseek.com",
                  model: "deepseek-flash",
                  default_model: "deepseek-flash",
                  extra_models: [],
                  api_key: "",
                  clear_api_key: false,
                  supports_vision: false,
                });
              } else if (p === "ollama") {
                Object.assign(patch, ollamaRoleDefaults(role));
              } else if (p === "mock") {
                patch.base_url = "local://mock";
                patch.supports_vision = true;
              } else if (p === "openai_compat") {
                patch.supports_vision = false;
              }
              if (draft.provider === "jina" || p === "jina") patch.api_key = "";
              onChange(patch);
            }}
            options={providers.map((p) => ({
              value: p.value,
              label: p.label,
              icon: <ProviderBrandIcon provider={p.value} size={14} />,
            }))}
          />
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
            fallbackModels={draft.provider === "jina" ? jinaModels(role) : draft.provider === "ollama" ? [] : FALLBACK_MODELS[role]}
            onChange={(model) => onChange(draft.provider === "jina" ? { model, supports_vision: jinaSupportsVision(role, model) } : { model })}
          />
        </div>

        {role === "embedding" && (
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.dimensions")}
            </label>
            <OptionSelect
              value={String(draft.dimensions)}
              onValueChange={(next) => onChange({ dimensions: Number(next) })}
              options={[
                { value: "1024", label: t("settings.dimRec") },
                { value: "512", label: "512" },
                { value: "768", label: "768" },
                { value: "1536", label: "1536" },
                { value: "2048", label: "2048" },
              ]}
            />
          </div>
        )}

        {role === "reranker" && (
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.topN")}
            </label>
            <Input
              type="number"
              min={1}
              max={100}
              disabled={isDisabled}
              value={draft.top_n_candidates}
              onChange={(e) => {
                const n = Number.parseInt(e.target.value, 10);
                onChange({ top_n_candidates: Number.isNaN(n) ? 0 : n });
              }}
              onBlur={() => {
                if (draft.top_n_candidates < 1 || draft.top_n_candidates > 100) {
                  onChange({
                    top_n_candidates: Math.min(
                      100,
                      Math.max(1, draft.top_n_candidates || DEFAULT_RERANK_CANDIDATES),
                    ),
                  });
                }
              }}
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
              fallbackModels={draft.provider === "ollama" ? [] : FALLBACK_MODELS.llm}
              placeholder={t("settings.defaultUtilityPlaceholder")}
              onChange={(default_model) => onChange({ default_model })}
            />
          </div>
        )}
      </div>

      {role === "llm" && !isDisabled && (
        <p className="text-[11px] text-fg-muted">{t("settings.defaultUtilityHint")}</p>
      )}

      <Collapsible open={needsEndpoint}>
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 pt-0.5">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="text-[11px] font-medium text-fg-secondary">
                {t("settings.baseUrl")}
              </label>
              {isDashScopeEndpoint(draft.provider, draft.base_url) && (
                <div
                  role="group"
                  aria-label={t("settings.dashscopeRegionLabel")}
                  className="inline-flex rounded-md border border-hairline bg-sidebar p-0.5 text-[10.5px]"
                >
                  {(["cn", "intl"] as DashScopeRegion[]).map((region) => {
                    const active = detectDashScopeRegion(draft.base_url) === region;
                    return (
                      <button
                        key={region}
                        type="button"
                        onClick={() => {
                          const nextUrl = dashscopeBaseUrl(role, region);
                          if (nextUrl !== draft.base_url) {
                            onChange({ base_url: nextUrl, api_key: "" });
                          }
                        }}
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
              value={draft.base_url}
              onChange={(e) => onChange({ base_url: e.target.value })}
              placeholder={
                isDashScopeEndpoint(draft.provider, draft.base_url)
                  ? dashscopeBaseUrl(role, detectDashScopeRegion(draft.base_url))
                  : "https://dashscope.aliyuncs.com/api/v1"
              }
            />
          </div>

          {!hideKeyInput && draft.provider !== "ollama" && (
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
                  aria-label={showKey ? "Hide API key" : "Show API key"}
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
            <Switch
              checked={draft.supports_vision}
              disabled={["openai_compat", "ollama", "jina"].includes(draft.provider)}
              onChange={(e) => onChange({ supports_vision: e.target.checked })}
            />
            {t("settings.enableVision")}
          </label>
          {draft.provider === "openai_compat" && (
            <span className="text-[11px] text-fg-muted">{t("settings.visionUnsupported")}</span>
          )}
        </div>
      )}
      {renderAdditionalModels?.(role === "llm" && draft.provider !== "none" ? (
        <div className="rounded-xl border border-hairline bg-sidebar/30 p-3.5 space-y-2.5">
          <div>
            <div className="text-xs font-medium text-fg">{t("settings.extraChatModelsTitle")}</div>
            <p className="mt-0.5 text-[11px] text-fg-muted">{t("settings.extraChatModelsHint")}</p>
          </div>

          {draft.extra_models.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {draft.extra_models.map((m) => (
                <span
                  key={m}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-hairline-strong bg-card px-2.5 py-1 font-mono text-[11.5px] text-fg"
                >
                  <AiModelIcon model={m} size={13} />
                  <span>{m}</span>
                  <button
                    type="button"
                    aria-label={`Remove ${m}`}
                    onClick={() =>
                      onChange({
                        extra_models: draft.extra_models.filter((item) => item !== m),
                      })
                    }
                    className="rounded p-0.5 text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
            <ModelCombobox
              role="llm"
              provider={draft.provider}
              baseUrl={draft.base_url}
              apiKey={resolvedApiKey}
              adminToken={adminToken}
              value={newExtraModel}
              fallbackModels={draft.provider === "ollama" ? [] : FALLBACK_MODELS.llm}
              placeholder={t("settings.addExtraModelPlaceholder")}
              onChange={(val) => setNewExtraModel(val)}
              onSelect={(val) => handleAddExtraModel(val)}
              className="flex-1 sm:max-w-md"
            />
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={!newExtraModel.trim()}
              onClick={() => handleAddExtraModel()}
            >
              <Plus className="h-3.5 w-3.5" />
              {t("settings.addExtraModelBtn")}
            </Button>
          </div>
        </div>
      ) : undefined)}
    </section>
  );
}
