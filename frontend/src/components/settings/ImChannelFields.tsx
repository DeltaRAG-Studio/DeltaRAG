import { Copy, Trash2, Zap } from "lucide-react";
import { toast } from "sonner";
import type { ImChannel } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function CredentialFields({
  platform,
  values,
  onChange,
}: {
  platform: ImChannel["platform"];
  values: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
}) {
  const fields: Record<ImChannel["platform"], { key: string; label: string; secret?: boolean }[]> = {
    wechat: [],
    feishu: [
      { key: "app_id", label: "App ID" },
      { key: "app_secret", label: "App secret", secret: true },
      { key: "verification_token", label: "Verification token", secret: true },
      { key: "encrypt_key", label: "Encrypt key", secret: true },
    ],
    qq: [
      { key: "app_id", label: "App ID" },
      { key: "client_secret", label: "Client secret", secret: true },
      { key: "gateway_url", label: "Gateway URL" },
    ],
    telegram: [
      { key: "bot_token", label: "Bot token", secret: true },
      { key: "secret_token", label: "Secret token", secret: true },
    ],
  };
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {fields[platform].map((field) => (
        <label key={field.key} className="space-y-1.5">
          <span className="text-[11px] font-medium text-fg-secondary">{field.label}</span>
          <Input
            type={field.secret ? "password" : "text"}
            value={values[field.key] || ""}
            placeholder={field.secret ? "••••••••" : ""}
            className="font-mono text-xs"
            onChange={(e) => onChange({ ...values, [field.key]: e.target.value })}
          />
        </label>
      ))}
    </div>
  );
}

export function ChannelRow({
  channel,
  onEdit,
  onDelete,
  onTest,
  testing,
}: {
  channel: ImChannel;
  onEdit: () => void;
  onDelete: () => void;
  onTest: () => void;
  testing: boolean;
}) {
  const { t } = useI18n();
  const mark = channel.platform;
  return (
    <li className="rounded-xl border border-hairline bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2 text-sm font-medium text-fg">
            <OfficialMark name={mark} className="h-5 w-5" />
            <span className="truncate">{channel.name}</span>
            <span className="font-mono text-[10px] uppercase text-fg-muted">{channel.mode}</span>
            {channel.platform === "wechat" ? (
              <span className="rounded-full border border-hairline px-1.5 py-0.5 text-[10px] font-medium text-fg-secondary">{t("im.wechatPreview")}</span>
            ) : null}
          </div>
          <p className="text-[11px] text-fg-muted">
            {channel.collection_name || t("im.noCollection")}
            {" · "}
            {channel.credentials_configured ? t("im.configured") : t("im.missingCredentials")}
            {channel.enabled ? "" : ` · ${t("im.disabled")}`}
          </p>
          {channel.callback_url && channel.mode === "webhook" && (
            <button
              type="button"
              className="flex max-w-full items-center gap-1 font-mono text-[11px] text-fg-secondary"
              onClick={() => {
                void navigator.clipboard.writeText(channel.callback_url);
                toast.success(t("im.copied"));
              }}
            >
              <Copy className="h-3 w-3 shrink-0" />
              <span className="truncate">{channel.callback_url}</span>
            </button>
          )}
          {channel.workspace_bound === false && (
            <p className="text-[11px] leading-relaxed text-fg-secondary">{t("im.unboundWorkspace")}</p>
          )}
          {channel.last_error && <p className="text-[11px] text-delta-danger">{channel.last_error}</p>}
        </div>
        <div className="flex items-center gap-1">
          <Button type="button" variant="secondary" size="sm" disabled={testing} onClick={onTest}>
            <Zap className="h-3.5 w-3.5" />
            {t("im.test")}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={onEdit}>
            {t("kb.rename")}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={onDelete}>
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>
    </li>
  );
}
