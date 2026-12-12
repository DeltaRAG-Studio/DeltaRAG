import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { TenantView, WorkspaceSsoSettings } from "@/api/types";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { SettingsQueryState } from "./SettingsQueryState";

function ConfigForm({ tenantId, settings }: { tenantId: string; settings: WorkspaceSsoSettings }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const [issuer, setIssuer] = useState(settings.issuer);
  const [clientId, setClientId] = useState(settings.client_id);
  const [secret, setSecret] = useState("");
  const changed = issuer !== settings.issuer || clientId !== settings.client_id;
  const busyOrigin = !settings.callback_url;
  const save = useMutation({
    mutationFn: () => api.saveWorkspaceSso(tenantId, {
      revision: settings.revision, issuer: issuer.trim(), client_id: clientId.trim(), client_secret: secret,
    }),
    onSuccess: (value) => {
      setSecret("");
      client.setQueryData(["workspace-sso", tenantId], value);
      toast.success(t("sso.saved"));
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const enable = useMutation({
    mutationFn: () => api.setWorkspaceSsoEnabled(tenantId, settings.revision, !settings.enabled),
    onSuccess: (value) => client.setQueryData(["workspace-sso", tenantId], value),
    onError: (error: Error) => toast.error(error.message),
  });
  const test = useMutation({
    mutationFn: () => api.beginWorkspaceSso(tenantId, "test"),
    onSuccess: (value) => window.location.assign(value.authorization_url),
    onError: (error: Error) => toast.error(error.message),
  });
  const busy = save.isPending || enable.isPending || test.isPending;
  return (
    <div className="space-y-3">
      {busyOrigin ? (
        <p className="rounded-md border border-hairline px-3 py-2 text-xs text-fg-muted">
          {t("sso.needOrigin")}
        </p>
      ) : (
        <label className="block space-y-1 text-xs">
          <span className="font-medium text-fg-secondary">{t("sso.callback")}</span>
          <Input readOnly value={settings.callback_url} className="font-mono text-xs" />
        </label>
      )}
      <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
        <div className="grid gap-3 md:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">Issuer URL</span>
            <Input type="url" required value={issuer} onChange={(event) => setIssuer(event.target.value)} />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">Client ID</span>
            <Input required value={clientId} onChange={(event) => setClientId(event.target.value)} />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">Client Secret</span>
            <Input
              type="password" autoComplete="new-password"
              required={!settings.has_secret || changed}
              placeholder={settings.has_secret && !changed ? t("sso.keepSecret") : undefined}
              value={secret} onChange={(event) => setSecret(event.target.value)}
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" type="submit" disabled={busyOrigin || busy || !(changed || secret)}>
            {t("sso.saveDraft")}
          </Button>
          <Button
            size="sm" type="button" variant="secondary"
            disabled={busyOrigin || busy || !settings.has_secret || changed || !!secret}
            onClick={() => test.mutate()}
          >
            {t("sso.test")}
          </Button>
          <Button
            size="sm" type="button" variant="secondary"
            disabled={busyOrigin || busy || (!settings.enabled && !settings.tested_at) || changed || !!secret}
            onClick={() => enable.mutate()}
          >
            {t(settings.enabled ? "sso.disable" : "sso.enable")}
          </Button>
          {settings.tested_at && <span className="text-xs text-fg-muted">{t("sso.tested")}</span>}
        </div>
      </form>
    </div>
  );
}

export function WorkspaceSsoPanel({ tenant }: { tenant: TenantView }) {
  const { t } = useI18n();
  const tenantId = tenant.tenant_id;
  const query = useQuery({
    queryKey: ["workspace-sso", tenantId],
    queryFn: () => api.getWorkspaceSso(tenantId),
    retry: false,
  });
  const bind = useMutation({
    mutationFn: () => api.beginWorkspaceSso(tenantId, "bind"),
    onSuccess: (value) => window.location.assign(value.authorization_url),
    onError: (error: Error) => toast.error(error.message),
  });
  const settings = query.data;
  if (settings && !settings.can_manage && !settings.enabled) return null;
  return (
    <section className="space-y-3 border-t border-hairline pt-6" data-testid="workspace-sso">
      <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
        <KeyRound className="h-4 w-4 text-fg-muted" />
        {t("sso.title", { workspace: tenant.name })}
      </h2>
      <p className="text-xs text-fg-muted">{t("sso.optional")}</p>
      <SettingsQueryState loading={query.isPending} error={query.error?.message ?? null} onRetry={() => void query.refetch()}>
        {settings?.can_manage && <ConfigForm key={settings.revision} tenantId={tenantId} settings={settings} />}
        {settings?.enabled && settings.login_url && (
          <>
            <label className="block space-y-1 text-xs">
              <span className="font-medium text-fg-secondary">{t("sso.loginLink")}</span>
              <Input readOnly value={settings.login_url} className="font-mono text-xs" />
            </label>
            {settings.linked ? (
              <p className="text-xs text-fg-muted">{t("sso.linked")}</p>
            ) : (
              <Button type="button" size="sm" variant="secondary" disabled={bind.isPending} onClick={() => bind.mutate()}>
                {t("sso.bind")}
              </Button>
            )}
          </>
        )}
      </SettingsQueryState>
    </section>
  );
}
