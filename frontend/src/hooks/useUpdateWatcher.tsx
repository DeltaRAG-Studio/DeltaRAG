import { ArrowUpRight, Sparkles } from "lucide-react";
import { useEffect } from "react";
import { toast } from "sonner";
import { useI18n } from "@/i18n";
import { UPDATE_CHECK_INTERVAL_MS, useUpdateStore } from "@/stores/updateStore";

/** Polls GitHub once an hour while the Studio stays open and surfaces new releases as a toast. */
export function useUpdateWatcher() {
  const { t } = useI18n();
  const autoCheck = useUpdateStore((state) => state.autoCheck);

  useEffect(() => {
    if (!autoCheck) return;
    let cancelled = false;

    const run = async () => {
      const result = await useUpdateStore.getState().checkNow();
      if (cancelled || !result) return;
      const state = useUpdateStore.getState();
      if (!state.shouldNotify(result)) return;
      state.markNotified(result.latest_version);
      const version = `v${result.latest_version}`;
      const openNotes = () => useUpdateStore.getState().setDialogOpen(true);

      toast.custom(
        (id) => (
          <div
            role="button"
            tabIndex={0}
            aria-label={t("update.toastAction", { version })}
            onClick={() => {
              toast.dismiss(id);
              openNotes();
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                toast.dismiss(id);
                openNotes();
              }
            }}
            className="pointer-events-auto w-[336px] cursor-pointer rounded-xl border border-hairline bg-card p-3.5 text-left shadow-xl transition-colors hover:border-hairline-strong"
          >
            <div className="flex items-start gap-2.5">
              <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-delta-shifted/10 text-delta-shifted">
                <Sparkles className="size-3.5" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-[13px] font-semibold text-fg">
                  {t("update.toastTitle", { version })}
                </p>
                <p className="mt-0.5 line-clamp-2 text-[11.5px] leading-relaxed text-fg-muted">
                  {t("update.toastBody")}
                </p>
              </div>
            </div>
            <div className="mt-2.5 flex items-center justify-end gap-3">
              <button
                type="button"
                className="text-[11.5px] text-fg-muted transition-colors hover:text-fg"
                onClick={(event) => {
                  event.stopPropagation();
                  toast.dismiss(id);
                }}
              >
                {t("update.later")}
              </button>
              <span className="inline-flex items-center gap-1 text-[11.5px] font-medium text-fg">
                {t("update.viewNotes")}
                <ArrowUpRight className="size-3" />
              </span>
            </div>
          </div>
        ),
        { unstyled: true, duration: 15000, position: "bottom-right" },
      );
    };

    void run();
    const timer = window.setInterval(() => {
      void run();
    }, UPDATE_CHECK_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [autoCheck, t]);
}
