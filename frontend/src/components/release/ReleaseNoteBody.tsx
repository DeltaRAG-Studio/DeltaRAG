import { useMemo } from "react";
import { useI18n } from "@/i18n";
import { parseReleaseBody } from "@/lib/releaseNotes";

export function ReleaseNoteBody({ body }: { body: string }) {
  const { t } = useI18n();
  const blocks = useMemo(() => parseReleaseBody(body), [body]);

  if (!blocks.length) {
    return <p className="text-sm leading-relaxed text-fg-muted">{t("update.noNotes")}</p>;
  }

  return (
    <div className="space-y-2.5 break-words text-sm leading-relaxed text-fg-secondary">
      {blocks.map((block, index) => {
        const key = `${index}-${block.text}`;
        if (block.kind === "heading") {
          return <h4 key={key} className="pt-1 text-xs font-semibold text-fg">{block.text}</h4>;
        }
        return block.kind === "item" ? (
          <p key={key} className="flex gap-2">
            <span aria-hidden="true">•</span><span className="min-w-0">{block.text}</span>
          </p>
        ) : <p key={key}>{block.text}</p>;
      })}
    </div>
  );
}
