import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Lock, Mail, Plus, Save, Trash2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CustomOauthProvider, IdentityConfig } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { ConnectorSettings } from "@/components/connectors/ConnectorSettings";
import { SettingsSaveBar } from "@/components/settings/SettingsSaveBar";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Badge, Button, Input } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";

type Draft = {
  public_base_url: string;
  github_enabled: boolean;
  github_client_id: string;
  github_secret: string;
  google_enabled: boolean;
  google_client_id: string;
  google_secret: string;
  smtp_enabled: boolean;
  host: string;
  port: number;
  username: string;
  password: string;
  from_address: string;
  from_name: string;
  security: "starttls" | "ssl" | "none";
  require_verification: boolean;
  allow_password_reset: boolean;
  custom: CustomDraft[];
  test_to: string;
};

type CustomDraft = {
  id: string;
  name: string;
  enabled: boolean;
  client_id: string;
  client_secret: string;
  authorize_url: string;
  token_url: string;
  userinfo_url: string;
  issuer: string;
  jwks_url: string;
  token_auth_method: CustomOauthProvider["token_auth_method"];
  configuration_error: string;
  scopes: string;
  icon_url: string;
};

function fromServer(config: IdentityConfig): Draft {
  return {
    public_base_url: config.public_base_url,
    github_enabled: config.oauth.github.enabled,
    github_client_id: config.oauth.github.client_id,
    github_secret: "",
    google_enabled: config.oauth.google.enabled,
    google_client_id: config.oauth.google.client_id,
    google_secret: "",
    smtp_enabled: config.smtp.enabled,
    host: config.smtp.host,
    port: config.smtp.port,
    username: config.smtp.username,
    password: "",
    from_address: config.smtp.from_address,
    from_name: config.smtp.from_name,
    security: config.smtp.security,
    require_verification: config.smtp.require_verification,
    allow_password_reset: config.smtp.allow_password_reset,
    custom: (config.oauth.custom ?? []).map((item) => ({
      id: item.id,
      name: item.name,
      enabled: item.enabled,
      client_id: item.client_id,
      client_secret: "",
      authorize_url: item.authorize_url,
      token_url: item.token_url,
      userinfo_url: item.userinfo_url,
      issuer: item.issuer,
      jwks_url: item.jwks_url,
      token_auth_method: item.token_auth_method,
      configuration_error: item.configuration_error,
      scopes: item.scopes || "openid email profile",
      icon_url: item.icon_url,
    })),
    test_to: "",
  };
}

export function OthersTab() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["identity-config"],
    queryFn: api.getIdentityConfig,
  });
  const [draft, setDraft] = useState<Draft | null>(null);

  useEffect(() => {
    if (data) setDraft(fromServer(data));
  }, [data]);

  const save = useMutation({
    mutationFn: () => {
      if (!draft) throw new Error("Settings are still loading.");
      return api.updateIdentityConfig({
        public_base_url: draft.public_base_url,
        oauth: {
          github: {
            enabled: draft.github_enabled,
            client_id: draft.github_client_id,
            client_secret: draft.github_secret || undefined,
          },
          google: {
            enabled: draft.google_enabled,
            client_id: draft.google_client_id,
            client_secret: draft.google_secret || undefined,
          },
          custom: draft.custom.map((item) => ({
            id: item.id || undefined,
            name: item.name,
            enabled: item.enabled,
            client_id: item.client_id,
            client_secret: item.client_secret || undefined,
            authorize_url: item.authorize_url,
            token_url: item.token_url,
            userinfo_url: item.userinfo_url,
            issuer: item.scopes.split(/\s+/).includes("openid") ? item.issuer : "",
            jwks_url: item.scopes.split(/\s+/).includes("openid") ? item.jwks_url : "",
            token_auth_method: item.token_auth_method,
            scopes: item.scopes,
            icon_url: item.icon_url,
          })),
        },
        smtp: {
          enabled: draft.smtp_enabled,
          host: draft.host,
          port: draft.port,
          username: draft.username,
          ...(draft.password ? { password: draft.password } : {}),
          from_address: draft.from_address,
          from_name: draft.from_name,
          security: draft.security,
          require_verification: draft.smtp_enabled && draft.require_verification,
          allow_password_reset: draft.smtp_enabled && draft.allow_password_reset,
        },
      });
    },
    onSuccess: async (updated) => {
      setDraft(fromServer(updated));
      await qc.invalidateQueries({ queryKey: ["identity-config"] });
      await qc.invalidateQueries({ queryKey: ["auth-providers"] });
      toast.success(t("others.saved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const test = useMutation({
    mutationFn: () => {
      if (!draft) throw new Error("Settings are still loading.");
      return api.testSmtp(draft.test_to.trim() || "", {
        enabled: true,
        host: draft.host.trim(),
        port: draft.port,
        username: draft.username.trim(),
        ...(draft.password ? { password: draft.password } : {}),
        from_address: draft.from_address.trim(),
        from_name: draft.from_name.trim(),
        security: draft.security,
      });
    },
    onSuccess: (res) => toast.success(t("others.testSent", { email: res.to })),
    onError: (err: Error) => toast.error(err.message),
  });

  if (isLoading || !draft || !data) {
    return <SettingsSkeleton sections={3} />;
  }

  const set = (patch: Partial<Draft>) => setDraft((prev) => (prev ? { ...prev, ...patch } : prev));
  const updateCustom = (index: number, patch: Partial<CustomDraft>) =>
    setDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        custom: prev.custom.map((item, i) => (i === index ? { ...item, ...patch } : item)),
      };
    });

  const othersDirty = JSON.stringify({ ...draft, test_to: "" }) !== JSON.stringify(fromServer(data));

  return (
    <div className="space-y-4">
      <SettingsSaveBar
        label={t("others.title")}
        pending={save.isPending}
        disabled={!othersDirty}
        onSave={() => save.mutate()}
      />
      <div className="flex flex-col gap-6 divide-y divide-hairline">
      <section className="space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("others.title")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("others.subtitle")}</p>
        </div>
        <label className="block max-w-xl space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-fg-secondary">{t("others.publicBase")}</span>
            {(() => {
              const effectiveUrl = (draft.public_base_url.trim() || data.resolved_base_url || "").trim();
              const isHttps = effectiveUrl.toLowerCase().startsWith("https://");
              if (!effectiveUrl) return null;
              return (
                <Badge
                  className={
                    isHttps
                      ? "inline-flex items-center gap-1 border-delta-reused/35 bg-delta-reused/10 font-mono text-[10px] text-delta-reused"
                      : "font-mono text-[10px] text-fg-muted"
                  }
                >
                  {isHttps && <Lock className="h-2.5 w-2.5" />}
                  {isHttps ? "HTTPS / SSL" : "HTTP"}
                </Badge>
              );
            })()}
          </div>
          <Input
            value={draft.public_base_url}
            placeholder={
              data.resolved_base_url ||
              (typeof window !== "undefined" ? window.location.origin : "https://deltarag.example")
            }
            onChange={(e) => set({ public_base_url: e.target.value })}
          />
          <span className="block text-[11px] text-fg-muted">{t("others.publicBaseHint")}</span>
        </label>
      </section>

      <section className="space-y-4 pt-6">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("others.oauthTitle")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("others.oauthSub")}</p>
        </div>
        <ProviderFields
          mark="github"
          title="GitHub"
          enabled={draft.github_enabled}
          clientId={draft.github_client_id}
          secret={draft.github_secret}
          hasSecret={data.oauth.github.has_secret}
          callback={data.oauth.github.callback_url}
          onEnabled={(github_enabled) => set({ github_enabled })}
          onClientId={(github_client_id) => set({ github_client_id })}
          onSecret={(github_secret) => set({ github_secret })}
        />
        <ProviderFields
          mark="google"
          title="Google"
          enabled={draft.google_enabled}
          clientId={draft.google_client_id}
          secret={draft.google_secret}
          hasSecret={data.oauth.google.has_secret}
          callback={data.oauth.google.callback_url}
          onEnabled={(google_enabled) => set({ google_enabled })}
          onClientId={(google_client_id) => set({ google_client_id })}
          onSecret={(google_secret) => set({ google_secret })}
        />
      </section>

      <section className="space-y-4 pt-6">
        <div className="flex items-center gap-2">
          <Mail className="h-4 w-4 text-fg-muted" />
          <h2 className="text-sm font-semibold text-fg">{t("others.smtpTitle")}</h2>
        </div>
        <p className="text-xs text-fg-muted">{t("others.smtpSub")}</p>
        <label className="inline-flex items-center gap-2 text-xs text-fg-secondary">
          <Switch
            checked={draft.smtp_enabled}
            onChange={(e) => set({ smtp_enabled: e.target.checked })}
          />
          {t("others.smtpEnabled")}
        </label>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label={t("others.smtpHost")}>
            <Input value={draft.host} onChange={(e) => set({ host: e.target.value })} placeholder="smtp.example.com" />
          </Field>
          <Field label={t("others.smtpPort")}>
            <Input
              type="number"
              value={draft.port}
              onChange={(e) => set({ port: Number(e.target.value) || 587 })}
            />
          </Field>
          <Field label={t("others.smtpSecurity")}>
            <OptionSelect
              value={draft.security}
              onValueChange={(next) => set({ security: next as Draft["security"] })}
              options={[
                { value: "starttls", label: "STARTTLS", description: "587" },
                { value: "ssl", label: "SSL", description: "465" },
                { value: "none", label: t("others.smtpNone") },
              ]}
            />
          </Field>
          <Field label={t("others.smtpUser")}>
            <Input value={draft.username} onChange={(e) => set({ username: e.target.value })} />
          </Field>
          <Field label={t("others.smtpPassword")}>
            <Input
              type="password"
              value={draft.password}
              placeholder={data.smtp.has_password ? t("others.secretKept") : ""}
              onChange={(e) => set({ password: e.target.value })}
            />
          </Field>
          <Field label={t("others.smtpFrom")}>
            <Input
              value={draft.from_address}
              placeholder="noreply@example.com"
              onChange={(e) => set({ from_address: e.target.value })}
            />
          </Field>
          <Field label={t("others.smtpFromName")}>
            <Input value={draft.from_name} onChange={(e) => set({ from_name: e.target.value })} />
          </Field>
        </div>
        <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
          <label className="inline-flex items-start gap-2 text-xs text-fg-secondary">
            <Switch
              checked={draft.smtp_enabled && draft.require_verification}
              disabled={!draft.smtp_enabled}
              onChange={(e) => set({ require_verification: e.target.checked })}
            />
            <span>
              {t("others.requireVerify")}
              <span className="mt-0.5 block text-[11px] text-fg-muted">{t("others.requireVerifyHint")}</span>
            </span>
          </label>
          <label className="inline-flex items-start gap-2 text-xs text-fg-secondary">
            <Switch
              checked={draft.smtp_enabled && draft.allow_password_reset}
              disabled={!draft.smtp_enabled}
              onChange={(e) => set({ allow_password_reset: e.target.checked })}
            />
            <span>
              {t("others.allowReset")}
              <span className="mt-0.5 block text-[11px] text-fg-muted">{t("others.allowResetHint")}</span>
            </span>
          </label>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <Field label={t("others.testTo")}>
            <Input
              className="w-64"
              type="email"
              value={draft.test_to}
              placeholder="you@example.com"
              onChange={(e) => set({ test_to: e.target.value })}
            />
          </Field>
          <Button type="button" variant="secondary" size="sm" disabled={test.isPending} onClick={() => test.mutate()}>
            {test.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {t("others.testEmail")}
          </Button>
        </div>
      </section>

      <section className="space-y-3 rounded-xl border border-hairline bg-card p-4">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("others.customTitle")}</h2>
          <p className="text-xs text-fg-muted">{t("others.customSub")}</p>
        </div>
        {draft.custom.map((item, index) => (
          <div key={item.id || index} className="space-y-2 rounded-lg border border-hairline p-3">
            <div className="flex items-center justify-between gap-2">
              <label className="inline-flex items-center gap-2 text-xs text-fg-secondary">
                <Switch
                  checked={item.enabled}
                  onChange={(e) => updateCustom(index, { enabled: e.target.checked })}
                />
                {t("others.enabled")}
              </label>
              <button
                type="button"
                className="inline-flex items-center gap-1 text-xs text-delta-danger"
                onClick={() => set({ custom: draft.custom.filter((_, i) => i !== index) })}
              >
                <Trash2 className="h-3.5 w-3.5" />
                {t("others.remove")}
              </button>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              <Field label={t("others.providerName")}>
                <Input value={item.name} onChange={(e) => updateCustom(index, { name: e.target.value })} />
              </Field>
              <Field label={t("others.clientId")}>
                <Input value={item.client_id} onChange={(e) => updateCustom(index, { client_id: e.target.value })} />
              </Field>
              <Field label={t("others.clientSecret")}>
                <Input
                  type="password"
                  value={item.client_secret}
                  placeholder={t("others.secretKept")}
                  onChange={(e) => updateCustom(index, { client_secret: e.target.value })}
                />
              </Field>
              <Field label={t("others.scopes")}>
                <Input value={item.scopes} onChange={(e) => updateCustom(index, { scopes: e.target.value })} />
              </Field>
              <Field label={t("others.authorizeUrl")}>
                <Input value={item.authorize_url} onChange={(e) => updateCustom(index, { authorize_url: e.target.value })} />
              </Field>
              <Field label={t("others.tokenUrl")}>
                <Input value={item.token_url} onChange={(e) => updateCustom(index, { token_url: e.target.value })} />
              </Field>
              <Field label={t("others.userinfoUrl")}>
                <Input value={item.userinfo_url} onChange={(e) => updateCustom(index, { userinfo_url: e.target.value })} />
              </Field>
              {item.scopes.split(/\s+/).includes("openid") && (
                <>
                  <Field label={t("others.oidcIssuer")}>
                    <Input value={item.issuer} onChange={(e) => updateCustom(index, { issuer: e.target.value })} />
                  </Field>
                  <Field label={t("others.oidcJwksUrl")}>
                    <Input value={item.jwks_url} onChange={(e) => updateCustom(index, { jwks_url: e.target.value })} />
                  </Field>
                </>
              )}
              <Field label={t("others.tokenAuthMethod")}>
                <OptionSelect
                  value={item.token_auth_method}
                  onValueChange={(token_auth_method) => updateCustom(index, {
                    token_auth_method: token_auth_method as CustomOauthProvider["token_auth_method"],
                  })}
                  options={[
                    { value: "client_secret_post", label: "client_secret_post" },
                    { value: "client_secret_basic", label: "client_secret_basic" },
                  ]}
                />
              </Field>
              <Field label={t("others.iconUrl")}>
                <Input value={item.icon_url} onChange={(e) => updateCustom(index, { icon_url: e.target.value })} />
              </Field>
            </div>
            <label className="inline-flex items-center gap-2 text-xs text-fg-secondary">
              {item.icon_url && (item.icon_url.startsWith("http") || item.id) ? (
                <img
                  src={item.icon_url.startsWith("http") ? item.icon_url : `/api/v1/auth/oauth/${item.id}/icon`}
                  alt=""
                  className="h-5 w-5 rounded-sm object-cover"
                />
              ) : null}
              <span>{t("others.icon")}</span>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                className="text-xs"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  void api
                    .uploadOauthIcon(file)
                    .then((res) => updateCustom(index, { icon_url: res.icon_url }))
                    .catch((err: Error) => toast.error(err.message));
                }}
              />
            </label>
            {item.configuration_error && (
              <p role="status" className="text-xs text-fg-secondary">{item.configuration_error}</p>
            )}
            {item.id && (
              <p className="break-all font-mono text-[11px] text-fg-muted">
                {t("others.callback")}: {data?.oauth.custom.find((row) => row.id === item.id)?.callback_url}
              </p>
            )}
          </div>
        ))}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() =>
            set({
              custom: [
                ...draft.custom,
                {
                  id: "",
                  name: "",
                  enabled: false,
                  client_id: "",
                  client_secret: "",
                  authorize_url: "",
                  token_url: "",
                  userinfo_url: "",
                  issuer: "",
                  jwks_url: "",
                  token_auth_method: "client_secret_post",
                  configuration_error: "",
                  scopes: "openid email profile",
                  icon_url: "",
                },
              ],
            })
          }
        >
          <Plus className="h-3.5 w-3.5" />
          {t("others.addProvider")}
        </Button>
      </section>

      <div className="pt-4">
        <Button type="button" variant="primary" size="sm" disabled={!othersDirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
          {t("settings.save")}
        </Button>
      </div>
      <div className="pt-6">
        <ConnectorSettings scope="platform" />
      </div>
      </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-[11px] font-medium text-fg-secondary">{label}</span>
      {children}
    </label>
  );
}

function ProviderFields({
  mark,
  title,
  enabled,
  clientId,
  secret,
  hasSecret,
  callback,
  onEnabled,
  onClientId,
  onSecret,
}: {
  mark: "github" | "google";
  title: string;
  enabled: boolean;
  clientId: string;
  secret: string;
  hasSecret: boolean;
  callback: string;
  onEnabled: (value: boolean) => void;
  onClientId: (value: string) => void;
  onSecret: (value: string) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="space-y-3 rounded-xl border border-hairline bg-sidebar/30 p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-sm font-medium text-fg">
          <OfficialMark name={mark} className="h-5 w-5" />
          {title}
        </div>
        <label className="inline-flex items-center gap-2 text-xs text-fg-secondary">
          <Switch
            checked={enabled}
            onChange={(e) => onEnabled(e.target.checked)}
          />
          {t("others.enabled")}
        </label>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field label="Client ID">
          <Input value={clientId} onChange={(e) => onClientId(e.target.value)} className="font-mono text-xs" />
        </Field>
        <Field label="Client secret">
          <Input
            type="password"
            value={secret}
            placeholder={hasSecret ? t("others.secretKept") : ""}
            onChange={(e) => onSecret(e.target.value)}
            className="font-mono text-xs"
          />
        </Field>
      </div>
      {callback && (
        <p className="break-all font-mono text-[11px] text-fg-muted">
          {t("others.callback")}: {callback}
        </p>
      )}
    </div>
  );
}
