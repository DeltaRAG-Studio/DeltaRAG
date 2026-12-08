import { useState } from "react";
import type { TenantView } from "@/api/types";
import { Badge } from "@/components/ui/primitives";
import { accessStatusKey, type AccessStatus } from "@/components/access/accessBlock";
import { useI18n } from "@/i18n";
import { AccessStatusDialog } from "./AccessStatusDialog";
import { useAccessModeration } from "./useAccessModeration";

function statusOf(tenant: TenantView): AccessStatus {
  return tenant.access_status === "disabled" || tenant.access_status === "banned"
    ? tenant.access_status
    : "active";
}

export function WorkspaceAccessControl({ tenant }: { tenant: TenantView }) {
  const { t } = useI18n();
  const { workspaceAccess } = useAccessModeration();
  const current = statusOf(tenant);
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<AccessStatus>(current);
  const [reason, setReason] = useState(tenant.access_reason || "");

  return (
    <>
      <Badge className="font-mono text-[9.5px] uppercase" data-testid="workspace-access-status">
        {t(accessStatusKey(current))}
      </Badge>
      <button
        type="button"
        className="rounded-md p-1.5 text-[11px] text-fg-muted hover:bg-muted hover:text-fg"
        aria-label={t("access.changeFor", { name: tenant.name })}
        onClick={() => {
          setStatus(current);
          setReason(tenant.access_reason || "");
          setOpen(true);
        }}
      >
        {t("access.statusAction")}
      </button>
      <AccessStatusDialog
        open={open}
        title={t("access.dialogWorkspace")}
        description={tenant.name}
        status={status}
        reason={reason}
        pending={workspaceAccess.isPending}
        onOpenChange={setOpen}
        onStatus={setStatus}
        onReason={setReason}
        onConfirm={() => {
          workspaceAccess.mutate(
            { tenantId: tenant.tenant_id, status, reason: status === "active" ? "" : reason.trim() },
            { onSuccess: () => setOpen(false) },
          );
        }}
      />
    </>
  );
}
