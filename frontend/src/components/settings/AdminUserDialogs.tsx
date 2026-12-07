import type { ReactNode } from "react";
import type { UserRole } from "@/api/types";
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
import { cn } from "@/lib/utils";
import type { AdminUsersModel } from "./useAdminUsers";

export function AdminUserDialogs({ model }: { model: AdminUsersModel }) {
  const { t } = useI18n();
  const pending = model.pendingUserChange;
  return (
    <>
      <Dialog open={model.addMemberOpen} onOpenChange={model.setAddMemberOpen}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("rbac.addMemberTitle")}</DialogTitle>
            <DialogDescription>{t("rbac.addMemberDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              model.submitCreate();
            }}
          >
            <MemberField label={t("auth.username")}>
              <Input required minLength={2} value={model.newMemberName} onChange={(e) => model.setNewMemberName(e.target.value)} placeholder="alice" />
            </MemberField>
            <MemberField label={t("auth.email")}>
              <Input required type="email" value={model.newMemberEmail} onChange={(e) => model.setNewMemberEmail(e.target.value)} placeholder="alice@company.com" />
            </MemberField>
            <MemberField label={t("auth.password", { min: model.minPasswordLength })}>
              <Input required type="password" minLength={model.minPasswordLength} value={model.newMemberPassword} onChange={(e) => model.setNewMemberPassword(e.target.value)} placeholder="••••••••" />
            </MemberField>
            <MemberField label={t("rbac.defaultRole")}>
              <OptionSelect
                value={model.newMemberRole}
                onValueChange={(next) => model.setNewMemberRole(next as UserRole)}
                options={[
                  { value: "member", label: "member" },
                  { value: "viewer", label: "viewer" },
                  { value: "admin", label: "admin" },
                ]}
              />
            </MemberField>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">{t("rbac.workspaces")}</label>
              <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-lg border border-hairline bg-sidebar/30 p-2.5">
                {model.tenants.map((tn) => {
                  const checked = model.newMemberTenants.includes(tn.tenant_id);
                  return (
                    <label key={tn.tenant_id} className="flex items-center justify-between gap-2 text-xs text-fg cursor-pointer">
                      <span className="inline-flex items-center gap-2 truncate">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            model.setNewMemberTenants((prev) =>
                              e.target.checked ? [...prev, tn.tenant_id] : prev.length > 1 ? prev.filter((id) => id !== tn.tenant_id) : prev,
                            );
                          }}
                          className="h-3.5 w-3.5 rounded accent-fg"
                        />
                        <span className="truncate">{tn.name}</span>
                      </span>
                      <span className="font-mono text-[10px] text-fg-muted">{tn.slug}</span>
                    </label>
                  );
                })}
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => model.setAddMemberOpen(false)}>{t("shell.cancel")}</Button>
              <Button type="submit" variant="primary" size="sm" disabled={model.createPending}>{t("rbac.addMember")}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(model.wsAccessUser)} onOpenChange={(open) => { if (!open) model.setWsAccessUser(null); }}>
        <DialogContent className="max-w-lg rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("rbac.manageWorkspacesTitle", { name: model.wsAccessUser?.username ?? "" })}</DialogTitle>
            <DialogDescription>{t("rbac.manageWorkspacesDesc")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
            {model.tenants.map((tn) => {
              const checked = model.wsDraftIds.includes(tn.tenant_id);
              const overrideRole = model.wsDraftRoles[tn.tenant_id] ?? "";
              return (
                <div key={tn.tenant_id} className={cn("flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-lg border px-3 py-2", checked ? "border-hairline-strong bg-card" : "border-hairline bg-sidebar/20")}>
                  <label className="flex items-center gap-2 text-xs text-fg cursor-pointer min-w-0">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        model.setWsDraftIds((prev) =>
                          e.target.checked ? [...prev, tn.tenant_id] : prev.length > 1 ? prev.filter((id) => id !== tn.tenant_id) : prev,
                        );
                      }}
                      className="h-3.5 w-3.5 rounded accent-fg"
                    />
                    <span className="truncate font-medium">{tn.name}</span>
                    <span className="font-mono text-[10px] text-fg-muted">{tn.slug}</span>
                  </label>
                  <OptionSelect
                    className="w-40"
                    size="sm"
                    disabled={!checked}
                    value={overrideRole}
                    onValueChange={(next) => {
                      const val = next as UserRole | "";
                      model.setWsDraftRoles((prev) => {
                        const roles = { ...prev };
                        if (!val) delete roles[tn.tenant_id];
                        else roles[tn.tenant_id] = val;
                        return roles;
                      });
                    }}
                    options={[
                      { value: "", label: t("rbac.workspaceRoleInherit", { role: model.wsAccessUser?.role ?? "member" }) },
                      { value: "member", label: "member" },
                      { value: "viewer", label: "viewer" },
                      { value: "admin", label: t("rbac.roleWorkspaceAdmin") },
                    ]}
                  />
                </div>
              );
            })}
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => model.setWsAccessUser(null)}>{t("shell.cancel")}</Button>
            <Button type="button" variant="primary" size="sm" disabled={model.updatePending || model.wsDraftIds.length === 0} onClick={model.submitAccess}>
              {t("settings.save")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={Boolean(model.deleteUserTarget)}
        onOpenChange={(open) => { if (!open) model.setDeleteUserTarget(null); }}
        title={t("rbac.confirmDeleteMemberTitle", { name: model.deleteUserTarget?.username ?? "" })}
        description={t("rbac.confirmDeleteMemberDesc")}
        preview={model.deleteUserTarget?.email}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={model.deletePending}
        onConfirm={model.confirmDeleteUser}
      />
      <ConfirmDialog
        open={Boolean(pending)}
        onOpenChange={(open) => { if (!open) model.setPendingUserChange(null); }}
        title={t("rbac.confirmUserChangeTitle")}
        description={
          pending?.role
            ? t("rbac.confirmUserRoleDesc", { name: pending.user.username, from: pending.user.role, to: pending.role })
            : pending?.is_active === false
              ? t("rbac.confirmUserDisableDesc", { name: pending.user.username })
              : t("rbac.confirmUserEnableDesc", { name: pending?.user.username ?? "" })
        }
        preview={pending?.user.email}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("rbac.confirmApply")}
        variant={pending?.is_active === false ? "danger" : "primary"}
        pending={model.updatePending}
        onConfirm={model.submitPendingChange}
      />
    </>
  );
}

function MemberField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <label className="text-xs font-medium text-fg-secondary">{label}</label>
      {children}
    </div>
  );
}
