import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ImChannelUpsert } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { useI18n } from "@/i18n";
import { ImChannelEditor } from "./ImChannelEditor";
import { ChannelRow } from "./ImChannelFields";
import { WechatLinkDialog } from "./WechatLinkDialog";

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
  const [link, setLink] = useState<Awaited<ReturnType<typeof api.startWeChatLink>> | null>(null);
  const onWechatConnected = useCallback(() => {
    setLink(null);
    setDraft(null);
    setEditing(null);
    void qc.invalidateQueries({ queryKey: ["im-channels"] });
    toast.success(t("im.wechat.connected"));
  }, [qc, t]);
  const bindWechat = useMutation({
    mutationFn: () => {
      if (!draft) throw new Error("Nothing to link");
      const { name, locale, collection_name, enabled } = draft;
      return api.startWeChatLink({ name, locale, collection_name, enabled, channel_id: editing ?? undefined });
    },
    onSuccess: setLink,
    onError: (err: Error) => toast.error(err.message),
  });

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
        <ImChannelEditor draft={draft} editing={Boolean(editing)} collections={collections.data ?? []}
          busy={save.isPending || bindWechat.isPending} onChange={setDraft} onClose={closeEditor}
          onSubmit={() => draft.platform === "wechat" && !editing ? bindWechat.mutate() : save.mutate()}
          onLink={() => bindWechat.mutate()} />
      )}
      {link && <WechatLinkDialog key={link.link_id} link={link} onConnected={onWechatConnected} onClose={() => setLink(null)} />}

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
