import { ArrowUpRight, Sparkles } from "lucide-react";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { ReleaseNoteBody } from "./ReleaseNoteBody";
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
  const result = useUpdateStore((state) => state.availableRelease);
  const open = useUpdateStore((state) => state.dialogOpen);
  const setOpen = useUpdateStore((state) => state.setDialogOpen);
  const dismissVersion = useUpdateStore((state) => state.dismissVersion);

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
          <ReleaseNoteBody body={result.release_body} />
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
