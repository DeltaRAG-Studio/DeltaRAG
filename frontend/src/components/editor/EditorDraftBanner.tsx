import { Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import type { EditorDraft } from "@/lib/editorDraft";
import { formatDateTime } from "@/lib/utils";

export function EditorDraftBanner({ draft, version, onRestore, onDiscard }: {
  draft: EditorDraft;
  version: number;
  onRestore: () => void;
  onDiscard: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-delta-shifted/30 bg-delta-shifted/8 px-3.5 py-2.5 text-xs text-fg-secondary">
      <span>
        {t("editor.draftAvailable")} · {formatDateTime(draft.savedAt, "full")}
        {draft.version !== version && ` · ${t("editor.draftStale")} v${draft.version}`}
      </span>
      <div className="flex gap-2">
        <Button type="button" variant="secondary" size="sm" onClick={onRestore}>{t("editor.restoreDraft")}</Button>
        <Button type="button" variant="ghost" size="sm" onClick={onDiscard}>{t("editor.discardDraft")}</Button>
      </div>
    </div>
  );
}
