import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { TenantView, WorkspaceSsoOptions, WorkspaceSsoSettings } from "@/api/types";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button, Input } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";
import { SettingsQueryState } from "./SettingsQueryState";

function draftOptions(settings: WorkspaceSsoSettings): Required<WorkspaceSsoOptions> {
  const options = settings.options ?? {};
  return {
    display_name: options.display_name ?? "",
    scopes: options.scopes ?? "openid email",
    auth_method: options.auth_method ?? "auto",
    prompt: options.prompt ?? "",
    email_claim: options.email_claim ?? "email",
    username_claim: options.username_claim ?? "",
    allowed_domains: options.allowed_domains ?? [],
    require_email_verified: options.require_email_verified ?? true,
    force_sso: options.force_sso ?? false,
    admins_keep_password: options.admins_keep_password ?? true,
  };
}

function ConfigForm({ tenantId, settings }: { tenantId: string; settings: WorkspaceSsoSettings }) {
  const { t } = useI18n();
  const client = useQueryClient();
  const saved = draftOptions(settings);
  const [issuer, setIssuer] = useState(settings.issuer);
  const [clientId, setClientId] = useState(settings.client_id);
  const [secret, setSecret] = useState("");
  const [displayName, setDisplayName] = useState(saved.display_name);
  const [scopes, setScopes] = useState(saved.scopes);
  const [authMethod, setAuthMethod] = useState(saved.auth_method);
  const [prompt, setPrompt] = useState(saved.prompt);
  const [emailClaim, setEmailClaim] = useState(saved.email_claim);
  const [usernameClaim, setUsernameClaim] = useState(saved.username_claim);
  const [domains, setDomains] = useState(saved.allowed_domains.join(", "));
  const [requireVerified, setRequireVerified] = useState(saved.require_email_verified);
  const [forceSso, setForceSso] = useState(saved.force_sso);
  const [adminsKeepPassword, setAdminsKeepPassword] = useState(saved.admins_keep_password);
  const options: Required<WorkspaceSsoOptions> = {
    display_name: displayName.trim(),
    scopes: scopes.trim(),
    auth_method: authMethod,
    prompt,
    email_claim: emailClaim.trim(),
    username_claim: usernameClaim.trim(),
    allowed_domains: domains.split(",").map((item) => item.trim()).filter(Boolean),
    require_email_verified: requireVerified,
    force_sso: forceSso,
    admins_keep_password: adminsKeepPassword,
  };
  const optionsChanged = JSON.stringify(options) !== JSON.stringify({
    ...saved,
    display_name: saved.display_name.trim(),
    scopes: saved.scopes.trim(),
    email_claim: saved.email_claim.trim(),
    username_claim: saved.username_claim.trim(),
  });
  const changed = issuer !== settings.issuer || clientId !== settings.client_id || optionsChanged;
  const busyOrigin = !settings.callback_url;
  const save = useMutation({
    mutationFn: () => api.saveWorkspaceSso(tenantId, {
      revision: settings.revision, issuer: issuer.trim(), client_id: clientId.trim(), client_secret: secret,
      options,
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
        <div className="grid gap-3 md:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.displayName")}</span>
            <Input maxLength={40} value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.scopes")}</span>
            <Input value={scopes} onChange={(event) => setScopes(event.target.value)} />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.authMethod")}</span>
            <OptionSelect
              size="sm"
              ariaLabel={t("sso.authMethod")}
              value={authMethod}
              onValueChange={(value) => setAuthMethod(value as Required<WorkspaceSsoOptions>["auth_method"])}
              options={[
                { value: "auto", label: "auto" },
                { value: "client_secret_basic", label: "client_secret_basic" },
                { value: "client_secret_post", label: "client_secret_post" },
              ]}
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.prompt")}</span>
            <OptionSelect
              size="sm"
              ariaLabel={t("sso.prompt")}
              value={prompt}
              onValueChange={(value) => setPrompt(value as Required<WorkspaceSsoOptions>["prompt"])}
              options={[
                { value: "", label: t("sso.promptNone") },
                { value: "login", label: "login" },
                { value: "select_account", label: "select_account" },
                { value: "consent", label: "consent" },
              ]}
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.emailClaim")}</span>
            <Input value={emailClaim} onChange={(event) => setEmailClaim(event.target.value)} />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium text-fg-secondary">{t("sso.usernameClaim")}</span>
            <Input value={usernameClaim} onChange={(event) => setUsernameClaim(event.target.value)} placeholder="email" />
          </label>
          <label className="space-y-1 text-xs md:col-span-2">
            <span className="font-medium text-fg-secondary">{t("sso.allowedDomains")}</span>
            <Input value={domains} onChange={(event) => setDomains(event.target.value)} placeholder="example.com" />
            <span className="block text-fg-muted">{t("sso.domainsHint")}</span>
          </label>
        </div>
        <div className="divide-y divide-hairline rounded-xl border border-hairline">
          <label className="flex items-center justify-between gap-4 px-3 py-2.5 text-xs text-fg-secondary">
            <span>{t("sso.requireVerified")}</span>
            <Switch checked={requireVerified} onChange={(event) => setRequireVerified(event.target.checked)} />
          </label>
          <label className="flex items-center justify-between gap-4 px-3 py-2.5 text-xs text-fg-secondary">
            <span>{t("sso.force")}</span>
            <Switch checked={forceSso} onChange={(event) => setForceSso(event.target.checked)} />
          </label>
          <label className="flex items-center justify-between gap-4 px-3 py-2.5 text-xs text-fg-secondary">
            <span>{t("sso.adminsKeepPassword")}</span>
            <Switch checked={adminsKeepPassword} onChange={(event) => setAdminsKeepPassword(event.target.checked)} />
          </label>
        </div>
        <p className="text-xs text-fg-muted">{t("sso.optionsHint")}</p>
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
      <p className="text-xs text-fg-muted">
        {settings?.options?.force_sso ? t("sso.force") : t("sso.optional")}
      </p>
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
