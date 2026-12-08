import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { accessStatusKey, type AccessStatus } from "@/components/access/accessBlock";

const STATUSES: AccessStatus[] = ["active", "disabled", "banned"];

export function AccessStatusDialog({
  open,
  title,
  description,
  status,
  reason,
  pending,
  onOpenChange,
  onStatus,
  onReason,
  onConfirm,
}: {
  open: boolean;
  title: string;
  description: string;
  status: AccessStatus;
  reason: string;
  pending: boolean;
  onOpenChange: (open: boolean) => void;
  onStatus: (status: AccessStatus) => void;
  onReason: (reason: string) => void;
  onConfirm: () => void;
}) {
  const { t } = useI18n();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md rounded-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            onConfirm();
          }}
        >
          <fieldset className="space-y-1.5">
            <legend className="text-xs font-medium text-fg-secondary">{t("access.dialogStatus")}</legend>
            {STATUSES.map((item) => (
              <label key={item} className="flex items-center gap-2 text-xs text-fg">
                <input
                  type="radio"
                  name="access-status"
                  value={item}
                  checked={status === item}
                  onChange={() => onStatus(item)}
                />
                {t(accessStatusKey(item))}
              </label>
            ))}
          </fieldset>
          <label className="block space-y-1.5 text-xs font-medium text-fg-secondary">
            <span>{t("access.reason")}</span>
            <textarea
              value={status === "active" ? "" : reason}
              disabled={status === "active" || pending}
              maxLength={280}
              rows={3}
              onChange={(event) => onReason(event.target.value)}
              placeholder={t("access.reasonPlaceholder")}
              className="w-full resize-none rounded-lg border border-hairline bg-canvas px-2.5 py-2 text-xs text-fg outline-none focus-visible:ring-2 focus-visible:ring-fg/20 disabled:opacity-50"
            />
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              {t("access.cancel")}
            </Button>
            <Button type="submit" variant={status === "active" ? "primary" : "danger"} size="sm" disabled={pending}>
              {t("access.save")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
