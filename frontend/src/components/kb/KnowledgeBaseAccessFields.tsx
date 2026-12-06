import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionAccessMember, CollectionInfo } from "@/api/types";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { KnowledgeBaseAvatar } from "./KnowledgeBaseAvatar";

type Mode = "inherit" | "custom";
type Level = CollectionAccessMember["access"];

export function KnowledgeBaseAccessFields({ collection, tenantId, saving, setSaving }: {
  collection: CollectionInfo;
  tenantId?: string;
  saving: boolean;
  setSaving: (saving: boolean) => void;
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [draftMode, setDraftMode] = useState<Mode | null>(null);
  const [grants, setGrants] = useState<Record<string, Level>>({});
  const queryKey = ["collection-access", tenantId, collection.collection_id, collection.name];
  const query = useQuery({ queryKey, queryFn: () => api.getCollectionAccess(collection.name) });
  const mode = draftMode ?? query.data?.mode ?? "inherit";
  const mutation = useMutation({
    mutationFn: () => api.setCollectionAccess(collection.name, {
      mode,
      grants: mode === "inherit" ? {} : Object.fromEntries((query.data?.members ?? [])
        .filter((member) => !member.locked)
        .map((member) => [member.user_id, grants[member.user_id] ?? member.access])
        .filter(([, level]) => level !== "none")),
    }),
    onMutate: () => setSaving(true),
    onSettled: () => setSaving(false),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey });
      void qc.invalidateQueries({ queryKey: ["collections"] });
      setDraftMode(null);
      setGrants({});
      toast.success(t("kb.accessSaved"));
    },
  });

  if (query.isPending) return <p className="text-sm text-fg-muted">{t("common.loading")}</p>;
  if (query.isError) return <p role="alert" className="text-sm text-delta-danger">{query.error.message}</p>;

  return (
    <div className="space-y-3">
      <fieldset className="space-y-2" disabled={saving}>
        {(["inherit", "custom"] as const).map((value) => (
          <label key={value} className="flex items-center gap-2 text-xs text-fg-secondary">
            <input type="radio" name="kb-access-mode" checked={mode === value} onChange={() => setDraftMode(value)} />
            {t(value === "inherit" ? "kb.inherit" : "kb.custom")}
          </label>
        ))}
      </fieldset>
      {mode === "custom" && (
        <ul className="space-y-2">
          {query.data.members.map((member) => (
            <li key={member.user_id} className="flex items-center justify-between gap-2">
              <span className="flex min-w-0 items-center gap-2 text-xs text-fg">
                <KnowledgeBaseAvatar name={member.username} url={member.avatar_url} color={member.avatar_color} />
                <span className="truncate">{member.username}</span>
              </span>
              <OptionSelect
                className="w-28 shrink-0"
                size="sm"
                ariaLabel={member.username}
                disabled={member.locked || saving}
                value={grants[member.user_id] ?? member.access}
                onValueChange={(next) => setGrants((previous) => ({ ...previous, [member.user_id]: next as Level }))}
                options={[
                  { value: "none", label: t("kb.none") },
                  { value: "read", label: t("kb.read") },
                  { value: "write", label: t("kb.write") },
                ]}
              />
            </li>
          ))}
        </ul>
      )}
      {mutation.error && <p role="alert" className="text-xs text-delta-danger">{mutation.error.message}</p>}
      <div className="flex justify-end">
        <Button type="button" variant="primary" size="sm" disabled={saving} onClick={() => mutation.mutate()}>
          {t("settings.save")}
        </Button>
      </div>
    </div>
  );
}
