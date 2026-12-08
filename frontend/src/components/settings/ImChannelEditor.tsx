import { Loader2, Plus } from "lucide-react";
import type { ImChannelUpsert } from "@/api/types";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { CredentialFields } from "./ImChannelFields";

export function ImChannelEditor({ draft, editing, collections, busy, onChange, onSubmit, onLink, onClose }: {
  draft: ImChannelUpsert;
  editing: boolean;
  collections: { name: string }[];
  busy: boolean;
  onChange: (draft: ImChannelUpsert) => void;
  onSubmit: () => void;
  onLink: () => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  return (
    <form
      className="space-y-3 rounded-xl border border-hairline p-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <div className="flex items-center gap-2 text-sm font-medium text-fg">
        <Plus className="h-3.5 w-3.5" />
        {editing ? t("im.edit") : t("im.add")}
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="space-y-1.5">
          <span className="text-[11px] font-medium text-fg-secondary">{t("im.name")}</span>
          <Input value={draft.name} onChange={(e) => onChange({ ...draft, name: e.target.value })} />
        </label>
        <label className="space-y-1.5">
          <span className="text-[11px] font-medium text-fg-secondary">{t("im.collection")}</span>
          <OptionSelect
            value={draft.collection_name}
            onValueChange={(next) => onChange({ ...draft, collection_name: next })}
            options={[
              { value: "", label: t("im.noCollection") },
              ...collections.map((col) => ({ value: col.name, label: col.name })),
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
            onValueChange={(next) => onChange({ ...draft, locale: next })}
            options={[
              { value: "en", label: "English" },
              { value: "zh", label: "中文" },
            ]}
          />
        </label>
      </div>
      {draft.platform !== "wechat" && <CredentialFields
        platform={draft.platform}
        values={draft.credentials}
        onChange={(credentials) => onChange({ ...draft, credentials })}
      />}
      <p className="text-[11px] leading-relaxed text-fg-muted">{t(`im.hint.${draft.platform}`)}</p>
      <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-fg-secondary">
        <Switch
          checked={draft.enabled}
          onChange={(e) => onChange({ ...draft, enabled: e.target.checked })}
        />
        {t("im.enabled")}
      </label>
      <div className="flex items-center gap-2 pt-1">
        <Button type="submit" variant="primary" size="sm" disabled={busy}>
          {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {t(draft.platform === "wechat" && !editing ? "im.wechat.scan" : "settings.save")}
        </Button>
        {draft.platform === "wechat" && editing && (
          <Button type="button" variant="secondary" size="sm" disabled={busy}
            onClick={onLink}>{t("im.wechat.scan")}</Button>
        )}
        <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={onClose}>
          {t("shell.cancel")}
        </Button>
      </div>
    </form>
  );
}
