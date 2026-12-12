import { ArrowLeft, Loader2, Save, Send } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function EditorHeader({
  title, collection, externalId, version, characters, dirty, editable, submitting, needsConfirmation,
  onBack, onSaveDraft, onSubmit,
}: {
  title: string;
  collection: string;
  externalId: string;
  version: number;
  characters: number;
  dirty: boolean;
  editable: boolean;
  submitting: boolean;
  needsConfirmation: boolean;
  onBack: () => void;
  onSaveDraft: () => void;
  onSubmit: () => void;
}) {
  const { t } = useI18n();
  return (
      <div className="mb-3.5 flex shrink-0 flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Button type="button" variant="ghost" size="sm" onClick={onBack}>
            <ArrowLeft className="h-4 w-4" />
            {t("editor.back")}
          </Button>
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold tracking-tight">{title}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-fg-muted">
              <Badge className="font-mono">{t("editor.version", { version })}</Badge>
              <span className="font-mono">{collection}</span>
              <span className="font-mono">/{externalId}</span>
              {dirty && <span className="text-delta-shifted">{t("editor.unsaved")}</span>}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-fg-muted">{t("editor.chars", { count: characters })}</span>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={!editable}
            onClick={onSaveDraft}
          >
            <Save className="h-3.5 w-3.5" />
            {t("editor.saveDraft")}
          </Button>
          <Button
            type="button"
            variant="primary"
            size="sm"
            disabled={!editable || !dirty || submitting || needsConfirmation}
            onClick={onSubmit}
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Send className="h-3.5 w-3.5" />
            )}
            {t("editor.submit")}
          </Button>
        </div>
      </div>
  );
}
