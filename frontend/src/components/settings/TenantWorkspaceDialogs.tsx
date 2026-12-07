import {
  Button,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n } from "@/i18n";
import { TENANT_PLANS, type TenantPlan } from "./tenantDirectory";
import type { TenantDirectory } from "./useTenantDirectory";

const PLAN_OPTIONS = TENANT_PLANS.map((value) => ({ value, label: value }));

export function TenantWorkspaceDialogs({ directory }: { directory: TenantDirectory }) {
  const { t } = useI18n();
  const {
    editTenant,
    setEditTenant,
    editTenantName,
    setEditTenantName,
    editTenantPlan,
    setEditTenantPlan,
    updatePending,
    submitUpdate,
    deleteTenantTarget,
    setDeleteTenantTarget,
    deletePending,
    confirmDelete,
  } = directory;

  return (
    <>
      <Dialog open={Boolean(editTenant)} onOpenChange={(open) => { if (!open) setEditTenant(null); }}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("rbac.editTenantTitle")}</DialogTitle>
            <DialogDescription>{t("rbac.editTenantDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              submitUpdate();
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">{t("shell.workspaceNameLabel")}</label>
              <Input required minLength={2} value={editTenantName} onChange={(e) => setEditTenantName(e.target.value)} />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">{t("shell.workspacePlanLabel")}</label>
              <OptionSelect
                value={editTenantPlan}
                onValueChange={(next) => setEditTenantPlan(next as TenantPlan)}
                options={PLAN_OPTIONS}
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setEditTenant(null)}>
                {t("shell.cancel")}
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={!editTenantName.trim() || updatePending}>
                {t("settings.save")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(deleteTenantTarget)}
        onOpenChange={(open) => { if (!open) setDeleteTenantTarget(null); }}
        title={t("rbac.confirmDeleteTenantTitle", { name: deleteTenantTarget?.name ?? "" })}
        description={t("rbac.confirmDeleteTenantDesc")}
        preview={deleteTenantTarget ? `${deleteTenantTarget.slug} · ${deleteTenantTarget.plan}` : undefined}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deletePending}
        onConfirm={confirmDelete}
      />
    </>
  );
}
