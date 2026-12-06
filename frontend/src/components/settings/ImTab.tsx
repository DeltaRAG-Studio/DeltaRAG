import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Loader2, Plus, Trash2, Zap } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ImChannel, ImChannelUpsert } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

const PLATFORMS = [
  { id: "wechat", mark: "wechat", label: "微信" },
  { id: "feishu", mark: "feishu", label: "飞书" },
  { id: "qq", mark: "qq", label: "QQ" },
  { id: "telegram", mark: "telegram", label: "Telegram" },
] as const;

type PlatformId = (typeof PLATFORMS)[number]["id"];

const EMPTY: ImChannelUpsert = {
  platform: "telegram",
  name: "",
  mode: "webhook",
  enabled: true,
  collection_name: "",
  locale: "en",
  credentials: {},
};

export function ImTab() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const channels = useQuery({ queryKey: ["im-channels"], queryFn: api.listImChannels });
  const collections = useQuery({ queryKey: ["collections"], queryFn: api.listCollections });
  const [draft, setDraft] = useState<ImChannelUpsert | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: () => {
      if (!draft) throw new Error("Nothing to save");
      return editing ? api.updateImChannel(editing, draft) : api.createImChannel(draft);
    },
    onSuccess: async () => {
      setDraft(null);
      setEditing(null);
      await qc.invalidateQueries({ queryKey: ["im-channels"] });
      toast.success(t("im.saved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteImChannel(id),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["im-channels"] });
      toast.success(t("im.deleted"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const test = useMutation({
    mutationFn: (id: string) => api.testImChannel(id),
    onSuccess: async (res) => {
      await qc.invalidateQueries({ queryKey: ["im-channels"] });
      toast.success(res.detail);
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const openNew = (platform: PlatformId) => {
    setEditing(null);
    setDraft({
      ...EMPTY,
      platform,
      name: PLATFORMS.find((item) => item.id === platform)?.label || platform,
      mode: platform === "wechat" ? "longpoll" : platform === "qq" ? "websocket" : "webhook",
    });
  };
  const closeEditor = () => {
    setDraft(null);
    setEditing(null);
  };

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h2 className="text-sm font-semibold text-fg">{t("im.title")}</h2>
        <p className="mt-0.5 max-w-2xl text-xs leading-relaxed text-fg-muted">{t("im.subtitle")}</p>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {PLATFORMS.map((platform) => (
          <button
            key={platform.id}
            type="button"
            onClick={() => openNew(platform.id)}
            className="flex items-center gap-2 rounded-xl border border-hairline bg-sidebar/30 px-3 py-3 text-left text-sm text-fg hover:border-hairline-strong"
          >
            <OfficialMark name={platform.mark} className="h-5 w-5" />
            <span className="font-medium">{platform.label}</span>
          </button>
        ))}
      </div>

      {draft && (
        <form
          className="space-y-3 rounded-xl border border-hairline p-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <div className="flex items-center gap-2 text-sm font-medium text-fg">
            <Plus className="h-3.5 w-3.5" />
            {editing ? t("im.edit") : t("im.add")}
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("im.name")}</span>
              <Input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </label>
            <label className="space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("im.collection")}</span>
              <OptionSelect
                value={draft.collection_name}
                onValueChange={(next) => setDraft({ ...draft, collection_name: next })}
                options={[
                  { value: "", label: t("im.noCollection") },
                  ...(collections.data ?? []).map((col) => ({ value: col.name, label: col.name })),
                ]}
              />
            </label>
            <label className="space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("im.mode")}</span>
              <Input value={draft.mode} readOnly className="font-mono text-xs" />
            </label>
            <label className="space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("im.locale")}</span>
              <OptionSelect
                value={draft.locale}
                onValueChange={(next) => setDraft({ ...draft, locale: next })}
                options={[
                  { value: "en", label: "English" },
                  { value: "zh", label: "中文" },
                ]}
              />
            </label>
          </div>
          <CredentialFields
            platform={draft.platform}
            values={draft.credentials}
            onChange={(credentials) => setDraft({ ...draft, credentials })}
          />
          <p className="text-[11px] leading-relaxed text-fg-muted">{t(`im.hint.${draft.platform}`)}</p>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-fg-secondary">
            <Switch
              checked={draft.enabled}
              onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
            />
            {t("im.enabled")}
          </label>
          <div className="flex items-center gap-2 pt-1">
            <Button type="submit" variant="primary" size="sm" disabled={save.isPending}>
              {save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t("settings.save")}
            </Button>
            <Button type="button" variant="ghost" size="sm" disabled={save.isPending} onClick={closeEditor}>
              {t("shell.cancel")}
            </Button>
          </div>
        </form>
      )}

      <ul className="space-y-2">
        {(channels.data ?? []).map((channel) => (
          <ChannelRow
            key={channel.channel_id}
            channel={channel}
            onEdit={() => {
              setEditing(channel.channel_id);
              setDraft({
                platform: channel.platform,
                name: channel.name,
                mode: channel.mode,
                enabled: channel.enabled,
                collection_name: channel.collection_name,
                locale: channel.locale,
                credentials: {},
              });
            }}
            onDelete={() => remove.mutate(channel.channel_id)}
            onTest={() => test.mutate(channel.channel_id)}
            testing={test.isPending}
          />
        ))}
        {channels.data && channels.data.length === 0 && (
          <li className="rounded-xl border border-dashed border-hairline px-4 py-8 text-center text-xs text-fg-muted">
            {t("im.empty")}
          </li>
        )}
      </ul>
    </div>
  );
}

function CredentialFields({
  platform,
  values,
  onChange,
}: {
  platform: PlatformId;
  values: Record<string, string>;
  onChange: (next: Record<string, string>) => void;
}) {
  const fields: Record<PlatformId, { key: string; label: string; secret?: boolean }[]> = {
    wechat: [
      { key: "bot_token", label: "Bot token", secret: true },
      { key: "ilink_bot_id", label: "iLink bot id" },
    ],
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

function ChannelRow({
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
  const mark = PLATFORMS.find((item) => item.id === channel.platform)?.mark || "telegram";
  return (
    <li className="rounded-xl border border-hairline bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2 text-sm font-medium text-fg">
            <OfficialMark name={mark} className="h-5 w-5" />
            <span className="truncate">{channel.name}</span>
            <span className="font-mono text-[10px] uppercase text-fg-muted">{channel.mode}</span>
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
