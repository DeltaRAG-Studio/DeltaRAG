import { Loader2, Zap } from "lucide-react";
import { useState } from "react";
import { ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button } from "@/components/ui/primitives";
import type { TestConnectionResponse, WebFetchProvider, WebFetchSettingsView } from "@/api/types";
import { useI18n } from "@/i18n";
import { SELECT_CLS, type WebFetchDraft } from "./types";

interface Props {
  draft: WebFetchDraft;
  saved?: WebFetchSettingsView;
  onChange: (patch: Partial<WebFetchDraft>) => void;
  onTest: (url: string) => void;
  testing: boolean;
  testResult?: TestConnectionResponse;
}

export function WebFetchSection({ draft, saved, onChange, onTest, testing, testResult }: Props) {
  const { t } = useI18n();
  const [testUrl, setTestUrl] = useState("https://www.iana.org/domains/reserved");
  const options = {
    builtin: t("settings.webFetchBuiltin"),
    exa: "Exa",
    firecrawl: "Firecrawl",
    deepseek: "DeepSeek",
    jina: "Jina Reader",
    none: t("settings.webSearchNone"),
  };
  const keyOptional = draft.provider === "exa" || draft.provider === "jina";
  const showKey = keyOptional || draft.provider === "deepseek" || draft.provider === "firecrawl";
  const hasSavedKey = saved?.provider === draft.provider && saved.has_api_key && !draft.clear_api_key;
  return (
    <section className="space-y-4 pt-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold text-fg">
            <ProviderBrandIcon provider={draft.provider} className="shrink-0 text-fg-muted" />
            {t("settings.webFetchTitle")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("settings.webFetchSub")}</p>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={testing || draft.provider === "none" || !testUrl.trim()}
          onClick={() => onTest(testUrl)}
        >
          {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Zap className="h-3.5 w-3.5" />}
          {t(testing ? "settings.testing" : "settings.test")}
        </Button>
      </div>
      {testResult && testResult.provider === draft.provider && (
        <p role="status" className={testResult.ok ? "text-xs text-delta-reused" : "text-xs text-delta-danger"}>
          {testResult.detail}
        </p>
      )}
      <label className="flex items-start gap-2 text-xs text-fg-secondary">
        <Switch
          checked={draft.fallback_to_builtin}
          disabled={!showKey}
          onChange={(event) => onChange({ fallback_to_builtin: event.target.checked })}
        />
        <span>
          <span className="block font-medium text-fg">{t("settings.webFetchFallback")}</span>
          <span className="mt-0.5 block text-fg-muted">{t("settings.webFetchFallbackHint")}</span>
        </span>
      </label>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="space-y-1.5 text-[11px] font-medium text-fg-secondary">
          <span>{t("settings.provider")}</span>
          <OptionSelect
            value={draft.provider}
            onValueChange={(next) => onChange({
              provider: next as WebFetchProvider,
              api_key: "",
              clear_api_key: false,
            })}
            options={Object.entries(options).map(([value, label]) => ({
              value,
              label,
              icon: <ProviderBrandIcon provider={value} size={14} />,
            }))}
          />
        </label>
        <label className="space-y-1.5 text-[11px] font-medium text-fg-secondary">
          <span>{t("settings.webFetchTimeout")}</span>
          <input
            type="number" min={3} max={120} className={SELECT_CLS}
            disabled={draft.provider === "none"}
            value={draft.timeout_seconds || ""}
            onChange={(event) => onChange({ timeout_seconds: Number(event.target.value) })}
            onBlur={() => onChange({ timeout_seconds: Math.min(120, Math.max(3, draft.timeout_seconds || 20)) })}
          />
        </label>
        <label className="space-y-1.5 text-[11px] font-medium text-fg-secondary">
          <span>{t("settings.webFetchTestUrl")}</span>
          <input
            type="url" className={SELECT_CLS} value={testUrl}
            onChange={(event) => setTestUrl(event.target.value)}
            disabled={draft.provider === "none"}
          />
        </label>
        {showKey && (
          <div className="space-y-1.5 text-[11px] font-medium text-fg-secondary">
            <label className="block space-y-1.5">
              <span>{t(keyOptional ? "settings.webFetchOptionalKey" : "settings.webFetchRequiredKey")}</span>
              <input
                type="password" autoComplete="off" className={SELECT_CLS}
                value={draft.api_key} placeholder={hasSavedKey ? saved?.api_key_masked : undefined}
                onChange={(event) => onChange({ api_key: event.target.value, clear_api_key: false })}
              />
            </label>
            {hasSavedKey && saved?.api_key_source === "ui" && (
              <button
                type="button" className="text-delta-danger hover:underline"
                onClick={() => onChange({ api_key: "", clear_api_key: true })}
              >
                {t("settings.clearKey")}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
