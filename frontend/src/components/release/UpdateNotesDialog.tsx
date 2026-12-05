import { ArrowUpRight, Sparkles } from "lucide-react";
import { useMemo } from "react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { parseReleaseBody } from "@/lib/releaseNotes";
import { useUpdateStore } from "@/stores/updateStore";

function formatPublished(value: string, locale: "zh" | "en"): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 10);
  return date.toLocaleDateString(locale === "zh" ? "zh-CN" : "en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/**
 * Shows the release notes pulled from GitHub when a newer version is found.
 * Same layout as the What's New dialog, without the confetti burst.
 */
export function UpdateNotesDialog() {
  const { locale, t } = useI18n();
  const result = useUpdateStore((state) => state.result);
  const open = useUpdateStore((state) => state.dialogOpen);
  const setOpen = useUpdateStore((state) => state.setDialogOpen);
  const dismissVersion = useUpdateStore((state) => state.dismissVersion);

  const blocks = useMemo(() => parseReleaseBody(result?.release_body ?? ""), [result?.release_body]);

  if (!result || result.status !== "ok" || !result.has_update) return null;

  const version = `v${result.latest_version}`;
  const close = () => {
    dismissVersion(result.latest_version);
    setOpen(false);
  };

  return (
    <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : close())}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="size-4 text-delta-shifted" />
            {t("update.availableTitle", { version })}
          </DialogTitle>
          <DialogDescription>
            {result.published_at
              ? t("update.availableSub", {
                  date: formatPublished(result.published_at, locale),
                  current: `v${result.current_version}`,
                })
              : t("update.availableSubNoDate", { current: `v${result.current_version}` })}
          </DialogDescription>
        </DialogHeader>

        <div className="mb-4 max-h-[55vh] space-y-3 overflow-y-auto pr-1">
          {blocks.length === 0 ? (
            <p className="text-[13px] leading-relaxed text-fg-muted">{t("update.noNotes")}</p>
          ) : (
            blocks.map((block, index) =>
              block.kind === "heading" ? (
                <h4 key={`${index}-${block.text}`} className="pt-1 text-[12px] font-semibold uppercase tracking-wide text-fg-muted">
                  {block.text}
                </h4>
              ) : block.kind === "item" ? (
                <div key={`${index}-${block.text}`} className="flex gap-2.5 text-[13px] leading-relaxed text-fg-secondary">
                  <span className="mt-[0.45rem] h-1.5 w-1.5 shrink-0 rounded-full bg-fg" />
                  <span>{block.text}</span>
                </div>
              ) : (
                <p key={`${index}-${block.text}`} className="text-[13px] leading-relaxed text-fg-secondary">
                  {block.text}
                </p>
              ),
            )
          )}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => window.open(result.release_url, "_blank", "noreferrer")}
          >
            <ArrowUpRight className="size-3.5" />
            {t("update.viewDetails")}
          </Button>
          <Button type="button" variant="primary" size="sm" onClick={close}>
            {t("update.gotIt")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
