import { useState } from "react";
import { Badge } from "@/components/ui/primitives";
import type { UserView } from "@/api/types";
import { accessStatusKey, type AccessStatus } from "@/components/access/accessBlock";
import { useI18n } from "@/i18n";
import { AccessStatusDialog } from "./AccessStatusDialog";
import { useAccessModeration } from "./useAccessModeration";

function statusOf(user: UserView): AccessStatus {
  if (user.access_status === "disabled" || user.access_status === "banned") return user.access_status;
  return user.is_active ? "active" : "disabled";
}

export function UserAccessControl({ user, isSelf }: { user: UserView; isSelf: boolean }) {
  const { t } = useI18n();
  const { userAccess } = useAccessModeration();
  const current = statusOf(user);
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<AccessStatus>(current);
  const [reason, setReason] = useState(user.access_reason || "");

  return (
    <>
      <Badge className="font-mono text-[9.5px] uppercase">{t(accessStatusKey(current))}</Badge>
      <button
        type="button"
        className="rounded-md px-2 py-1 text-[11px] text-fg-secondary hover:bg-muted hover:text-fg disabled:cursor-not-allowed disabled:opacity-40"
        aria-label={t("access.changeFor", { name: user.username })}
        disabled={isSelf}
        title={isSelf ? t("access.selfLocked") : t("access.changeFor", { name: user.username })}
        onClick={() => {
          setStatus(current);
          setReason(user.access_reason || "");
          setOpen(true);
        }}
      >
        {t("access.statusAction")}
      </button>
      <AccessStatusDialog
        open={open}
        title={t("access.dialogUser")}
        description={user.email}
        status={status}
        reason={reason}
        pending={userAccess.isPending}
        onOpenChange={setOpen}
        onStatus={setStatus}
        onReason={setReason}
        onConfirm={() => {
          userAccess.mutate(
            { userId: user.user_id, status, reason: status === "active" ? "" : reason.trim() },
            { onSuccess: () => setOpen(false) },
          );
        }}
      />
    </>
  );
}
