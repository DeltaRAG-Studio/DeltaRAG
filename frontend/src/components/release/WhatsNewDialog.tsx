import { useEffect, useState } from "react";
import { APP_VERSION, releaseNotesFor } from "@/components/settings/aboutContent";
import { DialogMarkdown } from "@/components/ui/DialogMarkdown";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { hasSeenRelease, markReleaseSeen } from "@/lib/releaseSeen";
import { ConfettiBurst } from "./ConfettiBurst";

export function WhatsNewDialog() {
  const { locale, t } = useI18n();
  const [open, setOpen] = useState(false);
  const note = releaseNotesFor(locale).find(
    (entry) => entry.version === `v${APP_VERSION}`,
  );

  useEffect(() => {
    if (!note || hasSeenRelease(APP_VERSION)) return;
    const timer = window.setTimeout(() => setOpen(true), 400);
    return () => window.clearTimeout(timer);
  }, [note]);

  const dismiss = () => {
    markReleaseSeen(APP_VERSION);
    setOpen(false);
  };

  if (!note) return null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) dismiss();
      }}
    >
      {open && <ConfettiBurst />}
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t("release.whatsNew", { version: APP_VERSION })}</DialogTitle>
          <DialogDescription>
            {note.date}
          </DialogDescription>
        </DialogHeader>
        <ul className="mb-4 space-y-2.5">
          {note.items.map((item) => (
            <li key={item} className="flex gap-2.5 text-[13px] leading-relaxed text-fg-secondary">
              <span className="mt-[0.45rem] h-1.5 w-1.5 shrink-0 rounded-full bg-fg" />
              <DialogMarkdown text={item} className="min-w-0" />
            </li>
          ))}
        </ul>
        <div className="flex justify-end">
          <Button type="button" variant="primary" size="sm" onClick={dismiss}>
            {t("release.gotIt")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
