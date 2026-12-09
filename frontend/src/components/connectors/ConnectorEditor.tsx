import { useEffect, useRef, useState } from "react";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { buildConnectorBody, missingConnectorField } from "./contract";
import type { ConnectorText } from "./copy";
import { ConnectorFields } from "./ConnectorFields";
import { ProviderIcon } from "./ProviderIcon";
import { draftFrom, emptyDraft, fieldsFor, withCredentialMode, withProvider, type ConnectorDraft } from "./draft";
import type { ConnectorCreate, ConnectorPatch, ConnectorProvider, ConnectorRecord } from "./types";

const PROVIDER_SITES: Record<string, string> = {
  github: "https://github.com/settings/personal-access-tokens",
  google_drive: "https://console.cloud.google.com/apis/credentials",
  microsoft_graph: "https://portal.azure.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
  notion: "https://www.notion.so/profile/integrations",
  feishu: "https://open.feishu.cn/app",
  confluence: "https://id.atlassian.com/manage-profile/security/api-tokens",
};

function providerSite(provider: ConnectorProvider | undefined, region: string): string {
  if (!provider) return "";
  if (provider.id === "feishu" && region === "lark") return "https://open.larksuite.com/app";
  return provider.siteUrl || PROVIDER_SITES[provider.id] || "";
}

export function ConnectorEditor({
  open, record, providers, providersReady, demoMode, pending, text, onClose, onSave,
}: {
  open: boolean;
  record: ConnectorRecord | null;
  providers: ConnectorProvider[];
  providersReady: boolean;
  demoMode: boolean;
  pending: boolean;
  text: ConnectorText;
  onClose: () => void;
  onSave: (id: string | null, version: number, body: ConnectorCreate | ConnectorPatch) => void;
}) {
  const [draft, setDraft] = useState<ConnectorDraft>(emptyDraft);
  const token = record?.id ?? "new";
  const readyKey = useRef("");
  useEffect(() => {
    if (!open) {
      readyKey.current = "";
      return;
    }
    if (!providersReady || readyKey.current === token) return;
    readyKey.current = token;
    setDraft(record ? draftFrom(record, fieldsFor(providers, record.provider)) : emptyDraft());
  }, [open, providersReady, token, record, providers]);

  const fields = fieldsFor(providers, draft.provider);
  const missing = missingConnectorField({
    name: draft.name, provider: draft.provider, fields, config: draft.config,
    credentialMode: draft.credentialMode, credentialValues: draft.credentialValues, hasCredentials: draft.hasCredentials,
  });
  const locked = demoMode || pending;
  const selected = providers.find((item) => item.id === draft.provider);
  const site = providerSite(selected, String(draft.config.region ?? ""));
  const bodyInput = {
    id: draft.id, name: draft.name, provider: draft.provider, enabled: draft.enabled, fields,
    config: draft.config, credentialMode: draft.credentialMode, credentialValues: draft.credentialValues,
    hasCredentials: draft.hasCredentials,
  };

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next && !pending) onClose(); }}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{record ? text("edit") : text("add")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {providersReady && providers.length === 0 ? <p className="text-xs text-fg-muted">{text("noProviders")}</p> : null}
          <label className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">{text("name")}</span>
            <Input value={draft.name} disabled={locked || !providersReady} onChange={(event) => setDraft((prev) => ({ ...prev, name: event.target.value }))} />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">{text("provider")}</span>
            <OptionSelect
              value={draft.provider}
              disabled={locked || Boolean(draft.id)}
              onValueChange={(value) => setDraft((prev) => withProvider(prev, value))}
              options={providers.map((item) => ({
                value: item.id,
                label: item.maturity === "beta" ? `${item.label} (${text("beta")})` : item.label,
                icon: <ProviderIcon id={item.id} />,
              }))}
              placeholder={text("provider")}
            />
          </label>
          {selected && site ? (
            <a href={site} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-[11px] text-fg-secondary underline-offset-2 hover:text-fg hover:underline">
              <ProviderIcon id={selected.id} />
              {text("openSite", { provider: selected.label })}
            </a>
          ) : null}
          {selected ? (
            <p className="text-[11px] leading-relaxed text-fg-muted">{text("direction", { provider: selected.label })}</p>
          ) : null}
          {selected?.maturity === "beta" ? (
            <p className="text-[11px] leading-relaxed text-fg-muted">{text("betaLimits")}</p>
          ) : null}
          <ConnectorFields
            fields={fields}
            config={draft.config}
            credentialMode={draft.credentialMode}
            credentialValues={draft.credentialValues}
            hasCredentials={draft.hasCredentials}
            disabled={locked}
            text={text}
            onConfig={(key, value) => setDraft((prev) => ({ ...prev, config: { ...prev.config, [key]: value } }))}
            onCredential={(key, value) => setDraft((prev) => ({ ...prev, credentialValues: { ...prev.credentialValues, [key]: value } }))}
            onCredentialMode={(mode) => setDraft((prev) => withCredentialMode(prev, mode))}
          />
          <label className="flex items-center gap-2 text-xs text-fg-secondary">
            <Switch checked={draft.enabled} disabled={locked} onChange={(event) => setDraft((prev) => ({ ...prev, enabled: event.target.checked }))} />
            {text("enabled")}
          </label>
          {demoMode ? <p className="text-xs text-fg-muted">{text("demoLocked")}</p> : null}
          {missing ? <p className="text-xs text-fg-muted">{text(missing === "credentials" ? "secretMissing" : "required")}</p> : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" disabled={pending} onClick={onClose}>{text("cancel")}</Button>
            <Button
              type="button"
              variant="primary"
              disabled={locked || Boolean(missing) || !providersReady}
              onClick={() => onSave(draft.id ?? null, draft.version, buildConnectorBody(bodyInput))}
            >
              {text("save")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
