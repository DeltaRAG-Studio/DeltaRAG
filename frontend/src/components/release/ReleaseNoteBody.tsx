import { DialogMarkdown } from "@/components/ui/DialogMarkdown";
import { useI18n } from "@/i18n";

export function ReleaseNoteBody({ body }: { body: string }) {
  const { t } = useI18n();
  const text = body.trim();

  if (!text) {
    return <p className="text-sm leading-relaxed text-fg-muted">{t("update.noNotes")}</p>;
  }

  return (
    <div className="max-w-full break-words text-sm leading-relaxed text-fg-secondary">
      <DialogMarkdown text={text} always />
    </div>
  );
}
